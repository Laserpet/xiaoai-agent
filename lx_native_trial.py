"""Warm LX06 voice worker. A local wake or an explicit request starts each conversation."""
import contextlib
from itertools import count
import json
import logging
import os
from pathlib import Path
import re
import select
import socket
import struct
import subprocess
import sys
import threading
import time
import wave

ROOT = Path("/opt/lx06-voice-trial")
RUNTIME = Path("/run/lx06-voice-trial")
STOP = ("结束体验", "结束语音体验", "结束连续对话", "退出连续对话", "停止体验", "退出对话", "停止对话",
        "结束对话", "退出体验", "停止", "结束", "再见", "退出", "退下", "stop")
SV = ROOT / "sensevoice"
CHECK = r"""set -e
cd /tmp/lx06-kws
test ! -e /tmp/mipns/mute
test "$(voip_helper -e query)" = idle
ubus -S call microphone status | grep -Fq 'status\":0'
"""
END_CHIME = CHECK + r"""
export ALSA_CONFIG_PATH=/tmp/lx06-kws/shared.conf
timeout -t 2 aplay -q -D notify ./hermes-end.wav </dev/null
"""
CAPTURE = CHECK + r"""
export ALSA_CONFIG_PATH=/tmp/lx06-kws/shared.conf
timeout -t 2 aplay -q -D notify ./hermes.wav </dev/null
test ! -e /tmp/mipns/mute
arecord -q -D lxkws -f S16_LE -r 16000 -c 1 -t raw -d 13 </dev/null &
mic=$!
(while kill -0 "$mic" 2>/dev/null; do
    if test -e /tmp/mipns/mute; then kill "$mic" 2>/dev/null || :; exit; fi
    sleep 0.08
done) </dev/null >/dev/null 2>&1 &
guard=$!
trap 'kill "$mic" "$guard" 2>/dev/null || :' EXIT HUP TERM
read -r done || :
"""
# Same native speech call as bridge.say(). Only completion markers are observed,
# on-device, after submitting the request. The transport never returns log text.
SPEAK = CHECK + r"""
log=/tmp/log/messages
test -r "$log"
offset=$(wc -c < "$log")
reply=$(ubus -t 15 -S call mibrain text_to_speech "$(cat)")
case "$reply" in *'"code":0'*) echo accepted;; *) exit 4;; esac
for tick in $(seq 1 800); do
    sleep 0.10
    test ! -e /tmp/mipns/mute
    # Long replies can outlast the SSH idle timeout on this speaker.
    # A heartbeat keeps the channel open but never indicates end of speech.
    if [ $((tick % 32)) -eq 0 ]; then echo playing; fi
    test -r "$log" || continue
    size=$(wc -c < "$log")
    if test "$size" -lt "$offset"; then offset=0; fi
    if test "$size" -gt "$offset"; then
        if tail -c "+$((offset+1))" "$log" | grep -Eq 'mipns_speech_local_tts_finish|handle_play_complete_event,tts_point'; then
            echo finished
            exit 0
        fi
    fi
done
exit 5
"""
EXIT_KEYWORDS = """j ié sh ù t ǐ y àn @end
j ié sh ù d uì h uà @talk
t uì ch ū t ǐ y àn @exit
t íng zh ǐ t ǐ y àn @stop
t uì x ià @dismiss
b ài b ài @bye
b ái b ái @bye
"""


def event(*parts):
    print(*parts, file=LOG, flush=True)


# Consume whole closing clauses only. A follow-up after "没事了" must still
# reach the assistant, and a question mentioning "退下" is not a dismissal.
LEAD = re.compile(r"(?:[嗯恩哦啊]|那就?|好[的了啦]?|行了?|现在|赫尔墨斯|hermes|谢谢[你您]?|多谢)+")
CLOSING = re.compile(
    r"(?:"
    r"(?:我(?:这边?|也|已经|都|暂时)?|这边|已经)?没(?:有)?(?:什么|别的|其他)?(?:事[儿的]?|问题)(?:要问你?)?"
    r"|就?不(?:用|需要)(?:再)?(?:管|谢|说|回答|回复|帮忙|你|您)?(?=$|[了啦啊吧呀])"
    r"|(?:先|暂时)?不聊了?|(?:先|就|先就|就先)?(?:这样|到这[里儿]?|聊到这[里儿]?)"
    r"|可以了|够了|拜拜|掰掰|再见|下次再聊|回头再聊"
    r"|(?:请|帮我|麻烦|你|您|可以|先|就|现在)*(?:"
    r"(?:退|推)下|线推下|休息(?:一下)?|stop"
    r"|(?:结束|停止|退出|关闭)(?:这次|本次|当前|这段)?(?:连续|语音)?(?:体[验检研]|试用|对[话画]|聊天|会话)"
    r"|结束|退出|停止)"
    r")(?:[吧了啦啊呀哈哦]|谢谢[你您]?|多谢)*")


def is_stop(q):
    text = re.sub(r"[\W_]+","",q).lower()
    if text in STOP:
        return True
    if not text or len(text)>40:
        return False
    if re.fullmatch(r"(?:好[的了]?|行了?)(?:谢谢|多谢)[你您]?",text):
        return True
    # Allow a short, imperfectly transcribed lead-in only with both closing clauses.
    if re.fullmatch(r"我[\u3400-\u9fff]{1,2}没事儿?了[你您]?可以先?[退推]下[了吧]?",text):
        return True
    pos=0
    while pos<len(text):
        intro=LEAD.match(text,pos)
        clause=CLOSING.match(text,intro.end() if intro else pos)
        if not clause:
            return False
        pos=clause.end()
    return True


def exit_match(audio,text):
    """An isolated, short acoustic command can end the session, never authorize an action."""
    words=re.sub(r"\W","",text)
    if len(audio)>16000*4.0 or len(words)>7:
        return False
    if re.search("不|别|怎么|如何|能否|什么时候|有没有|为什么|什么意思|推荐|一下|吗|什么|继续",words):
        return False
    s=detector.create_stream()
    s.accept_waveform(16000,audio)
    s.input_finished()
    while detector.is_ready(s):
        detector.decode_stream(s)
        hit=detector.get_result(s)
        if hit=="bye":
            return words in ("八瓣","拜白","拜摆","白白","拜拜","掰掰")
        if hit=="dismiss":
            return not re.search("没|谁|哪",words) and (len(words)<=4 or
                    bool(re.fullmatch(r".{1,2}可以[推退]下[吧了]?",words)))
        if hit:
            return True
    return False


def transcribe_local(path):
    """Hermes owns the take's lifetime and unlinks the private tmpfs WAV."""
    start = time.monotonic()
    with wave.open(path,"rb") as src:
        if (src.getframerate(),src.getsampwidth(),src.getnchannels()) != (16000,2,1):
            raise ValueError("audio format")
        audio = np.frombuffer(src.readframes(16000*13), dtype="<i2").astype(np.float32)/32768.0
    stream = reader.create_stream()
    stream.accept_waveform(16000,audio)
    reader.decode_stream(stream)
    text = cc.convert(re.sub(r"<\|[^|]*\|>", "", stream.result.text)).strip()
    if is_stop(text) or exit_match(audio,text):
        text="结束体验"
    elif not re.search(r"[^\W_]",text):
        text=""
    event("asr-ms",round((time.monotonic()-start)*1000))
    return {"success":True, "transcript":text, "provider":"local-sensevoice"}


def init():
    global bridge, vm, voice, np, tts, cc, reader, detector
    sys.path[:0] = ["/opt/lx06-bridge", "/opt/lx06-runtime/agent", "/opt/lx06-runtime/site",
                    str(SV), str(ROOT/"site"), str(ROOT/"tts")]
    logging.disable(logging.CRITICAL)
    from voice_hermes import CONF
    from opencc import OpenCC
    import numpy as np, bridge, sherpa_onnx
    home = Path(os.environ["HERMES_HOME"])
    home.mkdir(exist_ok=True)
    config = dict(CONF, voice={"beep_enabled": False, "stop_phrases": list(STOP)},
                  stt={"enabled":False, "streaming":False})
    (home/"config.yaml").write_text(json.dumps(config))
    try:
        from speech.voice import mode as vm
    except ModuleNotFoundError as exc:
        if exc.name not in ("speech","speech.voice","speech.voice.mode"):
            raise
        from tools import voice_mode as vm
    from hermes_cli import voice
    reader = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(SV/"model.int8.onnx"), tokens=str(SV/"tokens.txt"),
        num_threads=8, language="zh", use_itn=True, provider="cpu")
    cc = OpenCC("t2s")
    kw=ROOT/"exit-kws"
    (home/"exit.txt").write_text(EXIT_KEYWORDS)
    detector=sherpa_onnx.KeywordSpotter(tokens=str(kw/"tokens.txt"), encoder=str(kw/"encoder.onnx"),
        decoder=str(kw/"decoder.onnx"), joiner=str(kw/"joiner.onnx"),keywords_file=str(home/"exit.txt"),
        keywords_score=1.8,keywords_threshold=.16,num_threads=2)
    if SIM:
        from piper_tts import PiperVoice
        tts = PiperVoice.load(str(ROOT/"tts/zh_CN-huayan-medium.onnx"))
    voice.create_audio_recorder = recorder_class()


def synthesize(text):
    raw = b"".join(chunk.audio_int16_bytes for chunk in tts.synthesize(text))
    if not raw:
        raise ValueError("no synthesis")
    return np.frombuffer(raw, dtype="<i2")


class PlaybackError(Exception):
    pass


def end_chime():
    """A failed cue must never reopen the microphone or trigger cloud TTS."""
    if SIM:
        return
    try:
        subprocess.run(bridge.ssh(END_CHIME),stdin=subprocess.DEVNULL,capture_output=True,
                       timeout=6,check=True,env=bridge.safe_env())
    except (OSError,subprocess.SubprocessError):
        event("end-chime-unavailable")
    else:
        event("end-chime-complete")


def play(text):
    text = re.sub(r"[\x00-\x1f\x7f]+"," ",text).strip()[:240]
    if not text:
        raise PlaybackError()
    if SIM:
        return
    event("native-tts")
    payload=json.dumps({"text":text,"play":1},ensure_ascii=False).encode()
    try:
        r=subprocess.run(bridge.ssh(SPEAK),input=payload,capture_output=True,
                         timeout=112,env=bridge.safe_env())
    except (OSError,subprocess.SubprocessError) as err:
        raise PlaybackError() from err
    markers=r.stdout.splitlines()
    if (r.returncode or markers[:1]!=[b"accepted"] or markers[-1:]!=[b"finished"]
            or any(marker!=b"playing" for marker in markers[1:-1])):
        event("playback-unconfirmed",r.returncode,b"accepted" in r.stdout)
        raise PlaybackError()
    event("playback-complete")


def recorder_class():
    class SpeakerRecorder(vm.AudioRecorder):
        """Replace the PortAudio input device with one bounded, mute-aware SSH stream."""
        def start(self, on_silence_stop=None):
            self._reset_detection_state()
            self._frames = []
            self._peak_rms = 0
            self._max_wait = 5.5
            self._min_speech_duration = .17
            self._on_silence_stop = on_silence_stop
            self._recording = True
            self._start_time = time.monotonic()
            self.error = False
            threading.Thread(target=self.feed, daemon=True).start()

        def feed(self):
            try:
                if SIM:
                    phrase = next(SAMPLES)
                    data = synthesize(phrase)
                    audio = np.interp(np.arange(0,len(data),22050/16000), np.arange(len(data)), data)
                    audio = np.pad(audio.astype("<i2"),(4000,25000))
                    for i in range(0,len(audio),640):
                        if not self._recording or not self._on_silence_stop:
                            break
                        self._on_audio_block(np,audio[i:i+640])
                        time.sleep(.04)
                else:
                    self.capture()
            except Exception as err:
                event("input-failure",type(err).__name__)
                self.error = True
            if self._recording and self._on_silence_stop:
                self._fire_silence_callback()

        def capture(self):
            with subprocess.Popen(bridge.ssh(CAPTURE), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL,bufsize=0) as proc:
                try:
                    buf = bytearray()
                    levels = []
                    while self._recording and self._on_silence_stop:
                        if not select.select([proc.stdout], [], [], 3)[0]:
                            raise TimeoutError()
                        part = proc.stdout.read(1280-len(buf))
                        if not part:
                            raise EOFError()
                        buf.extend(part)
                        if len(buf)<1280:
                            continue
                        block = np.frombuffer(bytes(buf), dtype="<i2").astype(np.float32)
                        buf.clear()
                        block -= block.mean()
                        if not levels:
                            self._start_time = time.monotonic()
                            event("stream-open")
                        levels.append(float(np.sqrt(np.mean(block**2))))
                        floor = np.percentile(levels,15)
                        self._silence_threshold = max(5, min(190, 2.3*floor+2))
                        self._on_audio_block(np, block.astype("<i2"))
                finally:
                    with contextlib.suppress(OSError):
                        proc.stdin.write(b"done\n")
                        proc.stdin.close()
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        proc.kill()

        def stop(self):
            with self._lock:
                self._recording = False
                frames, self._frames = self._frames, []
                if self.error or not frames or not self._has_spoken:
                    event("no-speech")
                    return None
                audio = np.concatenate(frames).astype(np.float32)
                # Normalize the quiet raw array channel before local STT.
                audio *= min(100.0, 23000 / max(float(abs(audio).max()),1))
                event("speech-ended", round(len(audio)/16000,1))
                return self._write_wav(audio.astype("<i2"),sample_rate=16000)
    return SpeakerRecorder


def listen():
    done = threading.Event()
    heard = threading.Event()
    words = []

    def decode(path):
        # Hermes can discard an empty transcript. Distinguish a spoken but
        # unrecognized last turn from an idle microphone timeout.
        heard.set()
        return transcribe_local(path)

    voice.transcribe_recording = decode
    if not voice.start_continuous(on_transcript=words.append, auto_restart=False,
            silence_threshold=30, silence_duration=.56, max_recording_seconds=11,
            on_status=lambda state: done.set() if state=="idle" else None,
            on_stop_phrase=lambda _:words.append("结束体验")):
        raise RuntimeError("busy")
    if not done.wait(32):
        voice.stop_continuous()
        raise TimeoutError()
    if words:
        return cc.convert(words[0]).strip()
    return "" if heard.is_set() else None


def warm():
    """Warm local speech recognition. The shared service warms the language model."""
    # Exercise both local models without audio capture or a spoken warm-up.
    stream=reader.create_stream()
    sample=np.zeros(16000,dtype=np.float32)
    stream.accept_waveform(16000,sample)
    reader.decode_stream(stream)
    exit_match(sample,"")
    event("asr-warm")


def arm():
    import pwd
    with socket.socket(socket.AF_UNIX) as sock:
        path = RUNTIME/"start.sock"
        path.unlink(missing_ok=True)
        sock.bind(str(path))
        path.chmod(0o666)
        sock.listen(1)
        event("armed")
        while True:
            conn,_=sock.accept()
            with conn, contextlib.suppress(OSError,KeyError):
                _,uid,_=struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                if pwd.getpwuid(uid).pw_name not in ("lx06hermes","lx06wake"):
                    continue
                conn.settimeout(2)
                if conn.recv(24)!=b"start\n":
                    continue
                conn.sendall(b"ok\n")
                path.unlink(missing_ok=True)
                break
    event("activated")


def live_call():
    play("连接中，听到双音后请讲。")
    script=Path(__file__).resolve().with_name("lx_live.py")
    try:
        result=subprocess.run(["/usr/bin/python3","-I","-B","-u",str(script)],
                stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=236,env=bridge.safe_env())
        if result.returncode==0:
            return
    except (OSError,subprocess.SubprocessError):
        pass
    with contextlib.suppress(PlaybackError):
        play("实时对话未能连接，请稍后再试。")


def conversation():
    from lx_live import requested
    for turn in count(1):
        event("listening",turn)
        q=listen()
        if not q or not re.search(r"[^\W_]",q):
            event("silent-exit" if q is None else "unrecognized-exit")
            end_chime()
            break
        if is_stop(q):
            event("stop-phrase")
            end_chime()
            break
        if re.match(r"^小[爱艾][，,、。 ]*同学",q):
            event("xiaomi-wake")
            break
        if not SIM and requested(q):
            event("live-request")
            live_call()
            end_chime()
            break
        event("transcribed",turn)
        # Live turns use exactly the same personal profile, skills and policy as the
        # single-turn entry. Never replay or route synthetic input to live skills.
        reply="测试回答。" if SIM else bridge.hermes(q)
        if reply is None:
            event("agent-exit")
            end_chime()
            break
        event("answered",turn)
        play(reply)
        if SIM:
            event("synthetic",q,reply)
        time.sleep(.16)
    event("finished")


def clear_session():
    # Only capture state is local. Conversation history belongs to the shared worker.
    for item in (Path(os.environ["HERMES_HOME"])/"sessions").glob("request_dump_*.json"):
        item.unlink(missing_ok=True)
    voice._continuous_recorder=None
    voice._continuous_callbacks=voice._NO_CALLBACKS
    voice._continuous_no_speech_count=0


def main():
    init()
    warm()
    if SIM:
        conversation()
        return
    clear_session()
    while True:
        arm()
        try:
            conversation()
        except PlaybackError:
            event("session-ended-no-playback-confirmation")
        except Exception as err:
            event("conversation-failed",type(err).__name__)
            with contextlib.suppress(Exception):
                play("没有确认处理结果，已退出连续对话。")
        finally:
            voice.stop_continuous()
            clear_session()


if __name__=="__main__":
    SIM = sys.argv[1:]==["--self-test"]
    SAMPLES=iter(["北京有什么著名的景点？只说一个。","它在哪个区？","现在几点了？",
                  "客厅温湿度是多少？","检查服务器状态。","退下。"])
    LOG=sys.stdout
    with open(os.devnull,"w") as null, contextlib.redirect_stdout(null),contextlib.redirect_stderr(null):
        sys.__stdout__=null
        try:
            main()
        except Exception as err:
            event("trial-ended",type(err).__name__)
            if SIM:
                import traceback
                traceback.print_exc(file=LOG,limit=5)
            sys.exit(1)
