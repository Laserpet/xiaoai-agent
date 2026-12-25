"""One explicitly requested GPT Live call. No permanent microphone, logs or audio files."""
import asyncio
import contextlib
import ctypes
from fractions import Fraction
import ipaddress
import json
import logging
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
BROKER = "/run/lx06-live/offer.sock"
ROUTE = "/run/lx06-live-route/media.sock"
VOICE = "/run/lx06-hermes/voice.sock"
FRAME = 320
QUIET = bytes(FRAME*2)
IDLE = 15
LIMIT = 180


def log(*args):
    print("gpt-live",*args,flush=True)


def normalized(q):
    return re.sub(r"[\W_]+","",q).lower()


def requested(q):
    return bool(re.fullmatch(
        r"(?:请|帮我)?(?:开始|开启|打开|进入|切换到|切到|启动)(?:gptlive|gpt实时对话|实时(?:语音)?对话|全双工(?:语音)?对话)(?:模式)?",
        normalized(q)))


def stopping(q):
    from lx_native_trial import is_stop
    return is_stop(q) or bool(re.fullmatch(
        r"(?:好的?|好了|请|帮我|可以)?(?:退出|停止|关闭|结束|挂断)(?:本次|这次)?(?:gptlive|实时(?:语音)?(?:对话|通话|聊天)?|全双工(?:对话)?|通话|语音通话|电话|连线)?(?:模式)?[吧了]?",
        normalized(q)))


def chunks(text, limit=480):
    buf=""
    for char in text:
        if len((buf+char).encode())>limit:
            yield buf
            buf=""
        buf+=char
    if buf:
        yield buf


async def rpc(path, data, timeout):
    async with asyncio.timeout(timeout):
        reader,writer=await asyncio.open_unix_connection(path,limit=65536)
        try:
            writer.write(json.dumps(data,ensure_ascii=False).encode()+b"\n")
            await writer.drain()
            return json.loads(await reader.readline())
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()


def media_address(sdp):
    for line in sdp.splitlines():
        if not line.startswith("a=candidate:"):
            continue
        f=line.split()
        if len(f)<8 or f[1]!="1" or f[2].lower()!="udp" or f[5:8]!=["3478","typ","host"]:
            continue
        try:
            ip=ipaddress.IPv4Address(f[4])
        except ValueError:
            continue
        if ip.is_global and not ip.is_multicast and not ip.is_reserved:
            return str(ip)
    raise ValueError("no supported media address")


def routed_sdp(sdp, address, port):
    """Only change ICE destinations. Keep peer fingerprints and session credentials."""
    if type(port) is not int or not 1024<=port<=65535:
        raise ValueError("route port")
    lines=[]
    seen=False
    for line in sdp.splitlines():
        if line.startswith("m="):
            seen=False
        if line.startswith("a=candidate:"):
            f=line.split()
            if (seen or len(f)<8 or f[1]!="1" or f[2].lower()!="udp"
                    or f[4:8]!=[address,"3478","typ","host"]):
                continue
            f[4:6]=["127.0.0.1",str(port)]
            line=" ".join(f)
            seen=True
        lines.append(line)
    return "\r\n".join(lines)+"\r\n"


@contextlib.asynccontextmanager
async def media_route():
    writer=None
    try:
        try:
            async with asyncio.timeout(1.2):
                reader,writer=await asyncio.open_unix_connection(ROUTE,limit=512)
                if await reader.readline()!=b"ready\n":
                    raise ConnectionError("no media route")
        except (OSError,ValueError,TimeoutError):
            log("normal-route")
            yield None
            return
        yield reader,writer
    finally:
        if writer:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()


async def negotiate(pc,route):
    import aioice.ice as ice
    # One child handles exactly one call. Keep the local ICE path on loopback
    # when the media tunnel is available, including on multi-NIC hosts.
    addresses=ice.get_host_addresses
    try:
        if route:
            ice.get_host_addresses=lambda **kwargs:["127.0.0.1"]
        await pc.setLocalDescription(await pc.createOffer())
    finally:
        ice.get_host_addresses=addresses
    r=await rpc(BROKER,{"sdp":pc.localDescription.sdp},30)
    sdp=r["sdp"]
    if route:
        reader,writer=route
        address=media_address(sdp)
        writer.write(json.dumps({"address":address}).encode()+b"\n")
        await writer.drain()
        reply=json.loads(await asyncio.wait_for(reader.readline(),3))
        sdp=routed_sdp(sdp,address,reply["port"])
        log("dedicated-route")
    return sdp


async def network_stats(pc):
    for stat in (await pc.getStats()).values():
        if stat.type in ("inbound-rtp","remote-inbound-rtp"):
            log("rx" if stat.type=="inbound-rtp" else "tx-report",
                "received",stat.packetsReceived,"lost",stat.packetsLost,
                "jitter-ms",round(1000*(stat.jitter or 0),1),
                "rtt-ms",round(1000*(getattr(stat,"roundTripTime",0) or 0)))


class Session:
    """Only input transcript fragments, never model output, may reach the speaker worker."""
    def __init__(self, channel):
        self.channel=channel
        self.closed=asyncio.Event()
        self.started=asyncio.Event()
        self.reason="disconnect"
        self.text=""
        self.last_input=0
        self.last_end=0
        self.activity=time.monotonic()
        self.ids=set()
        self.pending=None
        self.worker=None
        self.words=0
        self.consumed=0
        self.audio=None
        self.last_output=0
        self.replay=None

    def drop_replay(self):
        if self.replay:
            self.replay.cancel()
            self.replay=None

    def heard_output(self,now):
        self.last_output=self.activity=now
        self.drop_replay()

    def finish(self, reason):
        if not self.closed.is_set():
            self.reason=reason
            self.closed.set()

    def send(self, data):
        if self.channel.readyState=="open":
            self.channel.send(json.dumps(data,ensure_ascii=False))

    def message(self, raw):
        if self.closed.is_set():
            return
        try:
            event=json.loads(raw)
            kind=event.get("type")
            item=event.get("item") or {}
            now=time.monotonic()
            if kind=="session.started":
                self.started.set()
            elif kind in ("session.closed","error","session.error"):
                self.finish("remote-close" if kind=="session.closed" else "protocol-error")
            elif kind=="input_transcript.added":
                text=item.get("text")
                if not isinstance(text,str) or not text.strip():
                    return
                self.drop_replay()
                start=event.get("start_ms") or 0
                if (now-self.last_input>3 or (self.last_end and start-self.last_end>1500)
                        or self.consumed==self.words):
                    self.text=""
                self.last_end=event.get("end_ms") or 0
                self.words+=1
                self.activity=self.last_input=now
                self.text=(self.text+text)[-1024:]
                if self.audio:
                    self.audio.interrupt()
                if self.pending:
                    self.pending.cancel()
                self.pending=asyncio.get_running_loop().call_later(.65,self.check_stop)
            elif kind=="output_transcript.added":
                if str(item.get("text") or "").strip():
                    self.heard_output(now)
            elif kind=="delegation.created":
                key=item.get("id")
                if (item.get("type")!="delegation" or item.get("target")!="client" or
                        not isinstance(key,str) or not key or key in self.ids):
                    return
                self.ids.add(key)
                if self.words==self.consumed:
                    return
                if self.worker and not self.worker.done():
                    self.worker.cancel()
                self.worker=asyncio.create_task(self.delegate(key))
        except (KeyError,TypeError,ValueError,AttributeError):
            log("ignored-event")

    def check_stop(self):
        if self.text and stopping(self.text):
            self.finish("spoken-exit")

    async def delegate(self,key):
        # Some calls deliver one utterance as several fragments in the same burst.
        await asyncio.sleep(.32)
        if self.closed.is_set() or self.words==self.consumed:
            return
        q=self.text.strip()
        self.consumed=self.words
        self.text=""
        if stopping(q):
            self.finish("spoken-exit")
            return
        if not normalized(q) or len(q)>512:
            return
        stamp=self.words
        try:
            log("delegating")
            result=await rpc(VOICE,{"question":q},65)
            if self.closed.is_set() or self.words!=stamp:
                return
            if result.get("end_conversation") is True:
                self.finish("agent-exit")
                return
            text=result["answer"].strip()
            if not text:
                raise ValueError("empty")
        except Exception:
            log("delegation-failed")
            text="暂时没有收到处理结果，请不要重复提交操作。"
        # As in Hermes Desktop, do not submit a result over an ongoing reading.
        while time.monotonic()-self.last_output<.7:
            if self.closed.is_set() or self.words!=stamp:
                return
            await asyncio.sleep(.1)
        if self.closed.is_set() or self.words!=stamp:
            return
        self.speak(key,text[:240])
        self.activity=time.monotonic()
        self.drop_replay()
        self.replay=asyncio.get_running_loop().call_later(3.5,self.retry_speech,key,text[:240],stamp)
        log("delegated")

    def speak(self,key,text):
        for chunk in chunks(text):
            self.send({"type":"delegation.context.append","channel":"speakable",
                       "delegation_item_id":key,"content":[{"type":"input_text","text":chunk}]})

    def retry_speech(self,key,text,stamp):
        # Only repeat the existing speech payload. Never run a tool a second time.
        if not self.replay or self.closed.is_set() or self.words!=stamp:
            return
        self.drop_replay()
        if self.channel.readyState=="open":
            log("retry-speech")
            self.speak(key,text)

    def cancel(self):
        self.drop_replay()
        if self.pending:
            self.pending.cancel()
        if self.worker:
            self.worker.cancel()


class Echo:
    """SpeexDSP uses the LX06's own synchronous playback reference."""
    def __init__(self):
        lib=self.lib=ctypes.CDLL("libspeexdsp.so.1")
        ptr=ctypes.c_void_p
        lib.speex_echo_state_init.argtypes=[ctypes.c_int,ctypes.c_int]
        lib.speex_echo_state_init.restype=ptr
        lib.speex_echo_ctl.argtypes=[ptr,ctypes.c_int,ptr]
        lib.speex_echo_cancellation.argtypes=[ptr,ptr,ptr,ptr]
        lib.speex_echo_cancellation.restype=None
        lib.speex_echo_state_destroy.argtypes=[ptr]
        lib.speex_echo_state_destroy.restype=None
        self.state=lib.speex_echo_state_init(FRAME,3200)
        if not self.state:
            raise RuntimeError("echo init")
        rate=ctypes.c_int(16000)
        if lib.speex_echo_ctl(self.state,24,ctypes.byref(rate)):
            raise RuntimeError("echo sampling")
        self.gain=3.0
        self.ref_level=0.

    def process(self,raw):
        data=np.frombuffer(raw,dtype="<i2").reshape(FRAME,2).astype(np.float32)
        data-=data.mean(axis=0)
        # The microphone is a low-level raw channel. Amplify before integer AEC.
        mic=np.clip(data[:,0]*24,-32000,32000).astype("<i2")
        ref=np.clip(data[:,1]*4,-32000,32000).astype("<i2")
        out=np.empty(FRAME,dtype="<i2")
        self.lib.speex_echo_cancellation(self.state,mic.ctypes.data,ref.ctypes.data,out.ctypes.data)
        residual=out.astype(np.float32)
        rms=float(np.sqrt(np.mean(residual**2)))
        self.ref_level=max(float(np.sqrt(np.mean(data[:,1]**2))),self.ref_level*.84)
        gain=min(4.0,2600/max(1,rms))
        self.gain=min(gain,self.gain+.04)
        # Attenuate room noise without turning off input during playback.
        level=min(1.,max(.08,rms/max(155.,self.ref_level*1.1)))
        return np.clip(residual*self.gain*level,-32000,32000).astype("<i2").tobytes()

    def close(self):
        self.lib.speex_echo_state_destroy(self.state)


class Playout:
    """Buffer decoded speech across WebRTC bursts, but clear it on barge-in."""
    PRELOAD=13        # 260 ms, roughly one aiortc audio loss recovery window
    MAX_FRAMES=40

    def __init__(self):
        self.data=bytearray()
        self.primed=False
        self.gaps=self.skipped=0

    def clear(self):
        self.data.clear()
        self.primed=False

    def feed(self,block):
        self.data.extend(block)
        extra=len(self.data)-self.MAX_FRAMES*len(QUIET)
        if extra>0:
            self.skipped+=extra
            del self.data[:extra]

    def pull(self):
        if not self.primed and len(self.data)<self.PRELOAD*len(QUIET):
            return None
        if len(self.data)<len(QUIET):
            self.gaps+=1
            self.primed=False
            return None
        self.primed=True
        block=bytes(self.data[:len(QUIET)])
        del self.data[:len(QUIET)]
        return block


class SpeechGain:
    """Local Live gain only. Smooth gain changes and soften high peaks."""
    def __init__(self):
        self.gain=4.0
        self.ramp=np.linspace(0,1,FRAME,dtype=np.float32)

    def apply(self,samples):
        rms=float(np.sqrt(np.mean(samples**2)))
        target=min(4.5,7100/max(1.,rms))
        change=(target-self.gain)*(.75 if target<self.gain else .035)
        x=samples*(self.gain+self.ramp*change)
        self.gain+=change
        peak=np.abs(x)
        soft=19500+9500*np.tanh((peak-19500)/9500)
        return np.where(peak>19500,np.sign(x)*soft,x).astype("<i2").tobytes()


class Audio:
    def __init__(self, session):
        self.session=session
        self.mic=asyncio.Queue(maxsize=6)
        self.speaker=Playout()
        self.ready=asyncio.Event()
        self.gain=SpeechGain()
        self.echo=Echo()
        self.frames=0
        self.played=0
        self.barge=0
        self.last_sound=0
        self.duck_until=0
        self.proc=None
        self.tasks=[]

    def interrupt(self):
        now=time.monotonic()
        if now-self.last_sound<.32:
            self.barge+=1
            self.speaker.clear()
            self.duck_until=now+.18

    async def receive(self,track):
        resampler=av.AudioResampler(format="s16",layout="mono",rate=16000)
        while True:
            frame=await track.recv()
            for pcm in resampler.resample(frame):
                if self.ready.is_set() and time.monotonic()>self.duck_until:
                    self.speaker.feed(pcm.to_ndarray().tobytes())

    async def capture(self):
        while True:
            raw=await asyncio.wait_for(self.proc.stdout.readexactly(FRAME*4),2.8)
            self.frames+=1
            if self.frames==1:
                self.ready.set()
                log("duplex-open")
            if self.mic.full():
                self.mic.get_nowait()
            self.mic.put_nowait(self.echo.process(raw))

    async def playback(self):
        # SSH setup and the chime must not queue a second of silence in aplay.
        await self.ready.wait()
        clock=time.monotonic()
        while True:
            block=self.speaker.pull()
            if block is not None:
                samples=np.frombuffer(block,dtype="<i2").astype(np.float32)
                if np.max(np.abs(samples))>260:
                    self.last_sound=time.monotonic()
                    self.session.heard_output(self.last_sound)
                    self.played+=1
                block=self.gain.apply(samples)
            else:
                block=QUIET
            self.proc.stdin.write(block)
            await asyncio.wait_for(self.proc.stdin.drain(),2)
            clock=max(clock+.02,time.monotonic()-.04)
            await asyncio.sleep(max(0,clock-time.monotonic()))

    def launch(self,coroutine):
        task=asyncio.create_task(coroutine)
        self.tasks.append(task)
        def finished(t):
            if not t.cancelled() and t.exception() is not None and not self.session.closed.is_set():
                log("audio-stopped",type(t.exception()).__name__)
                self.session.finish("audio-lost")
        task.add_done_callback(finished)

    async def run(self):
        import bridge
        script=HERE/"live-audio.sh"
        if not script.exists():
            script=HERE/"kws/live-audio.sh"
        self.proc=await asyncio.create_subprocess_exec(*bridge.ssh(script.read_text(encoding="utf8")),
                    stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,env=bridge.safe_env())
        self.launch(self.capture())
        self.launch(self.playback())
        session=self.session
        session.activity=begin=time.monotonic()
        while not session.closed.is_set():
            await asyncio.sleep(.12)
            now=time.monotonic()
            if now-begin>=LIMIT:
                session.finish("time-limit")
            elif now-session.activity>IDLE and (not session.worker or session.worker.done()):
                session.finish("silence")

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks,return_exceptions=True)
        self.echo.close()
        if self.proc:
            self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(),1.2)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    self.proc.kill()
                await self.proc.wait()
        log("frames",self.frames,"voiced",self.played,"overlap",self.barge,
            "refills",self.speaker.gaps,"trim-ms",self.speaker.skipped//32)


async def run():
    global np,av
    sys.path[:0]=[str(HERE),"/opt/lx06-live/site"]
    import numpy as np,av
    from aiortc import (RTCPeerConnection,RTCSessionDescription,RTCConfiguration,
                        RTCBundlePolicy,AudioStreamTrack)
    pc=RTCPeerConnection(RTCConfiguration(iceServers=[],bundlePolicy=RTCBundlePolicy.MAX_BUNDLE))
    channel=pc.createDataChannel("oai-events")
    session=Session(channel)
    media=session.audio=Audio(session)

    class Microphone(AudioStreamTrack):
        ts=0
        clock=0

        async def recv(self):
            self.clock=max(self.clock+.02,time.monotonic()-.02)
            await asyncio.sleep(max(0,self.clock-time.monotonic()))
            block=media.mic.get_nowait() if not media.mic.empty() else QUIET
            frame=av.AudioFrame.from_ndarray(np.frombuffer(block,dtype="<i2").reshape(1,-1),
                                            format="s16",layout="mono")
            frame.sample_rate=16000
            frame.time_base=Fraction(1,16000)
            frame.pts=self.ts
            self.ts+=FRAME
            return frame

    pc.addTrack(Microphone())
    channel.on("message",session.message)
    channel.on("close",lambda:session.finish("connection-lost"))
    pc.on("track",lambda track:media.launch(media.receive(track)) if track.kind=="audio" else None)

    @pc.on("connectionstatechange")
    def changed():
        if pc.connectionState in ("failed","disconnected","closed"):
            session.finish("connection-lost")

    async with media_route() as route:
        try:
            async with asyncio.timeout(40):
                sdp=await negotiate(pc,route)
                await pc.setRemoteDescription(RTCSessionDescription(sdp,"answer"))
                await asyncio.wait_for(session.started.wait(),14)
            if session.closed.is_set() or channel.readyState!="open":
                return 1
            log("connected")
            await media.run()
            log("end",session.reason)
            return 0 if media.frames else 1
        finally:
            session.cancel()
            session.finish("closing")
            with contextlib.suppress(Exception):
                session.send({"type":"session.close"})
            await media.close()
            with contextlib.suppress(Exception):
                await network_stats(pc)
            await pc.close()


if __name__=="__main__":
    logging.disable(logging.CRITICAL)
    try:
        sys.exit(asyncio.run(run()))
    except Exception as exc:
        log("failed",type(exc).__name__)
        sys.exit(1)
