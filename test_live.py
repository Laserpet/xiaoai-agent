import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

import lx_live as live
import lx_live_route as router
import lx_native_trial as native


class TransportTests(unittest.TestCase):
    def test_prefill_and_bursts(self):
        buf=live.Playout()
        frames=[bytes([i])*len(live.QUIET) for i in range(40)]
        for b in frames[:buf.PRELOAD-1]:
            buf.feed(b)
            self.assertIsNone(buf.pull())
        buf.feed(frames[buf.PRELOAD-1])
        self.assertEqual(buf.pull(),frames[0])
        for i in range(1,buf.PRELOAD):
            self.assertEqual(buf.pull(),frames[i])
        buf.feed(b"".join(frames[buf.PRELOAD:]))
        self.assertEqual(buf.pull(),frames[buf.PRELOAD])
        self.assertEqual(buf.gaps,0)
        buf.clear()
        self.assertIsNone(buf.pull())
        self.assertEqual(buf.gaps,0)
        buf.feed(live.QUIET*45)
        self.assertEqual(buf.skipped,len(live.QUIET)*5)
        for _ in range(40):
            self.assertEqual(buf.pull(),live.QUIET)
        self.assertIsNone(buf.pull())
        self.assertEqual(buf.gaps,1)

    def test_only_peer_udp_media_redirected(self):
        sdp=("v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
             "a=fingerprint:sha-256 EXAMPLE\r\n"
             "a=candidate:1 1 udp 100 192.168.1.2 3478 typ host\r\n"
             "a=candidate:2 1 udp 99 1.1.1.1 3478 typ host\r\n"
             "a=candidate:3 1 tcp 97 1.1.1.1 443 typ host\r\n")
        ip=live.media_address(sdp)
        self.assertEqual(ip,"1.1.1.1")
        routed=live.routed_sdp(sdp,ip,40000)
        self.assertEqual(routed.count("a=candidate"),1)
        self.assertIn("127.0.0.1 40000 typ host",routed)
        self.assertIn("a=fingerprint:sha-256 EXAMPLE",routed)
        with self.assertRaises(ValueError):
            live.routed_sdp(sdp,ip,22)
        with self.assertRaises(ValueError):
            live.media_address(sdp.replace(ip,"::1"))

    def test_relay_limits(self):
        for ip in ("127.0.0.1","192.168.1.1","ff02::1","239.1.1.1","localhost","169.254.1.1"):
            with self.assertRaises(ValueError):
                router.tunnel_config({},ip,40000)
        cfg=router.tunnel_config({"name":"media"},"1.1.1.1",40000)
        self.assertEqual(cfg["tunnels"],[{"network":["udp"],"address":"127.0.0.1:40000",
                                        "target":"1.1.1.1:3478","proxy":"media"}])
        self.assertFalse(cfg["allow-lan"])
        self.assertNotIn("external-controller",cfg)
        self.assertEqual(cfg["rules"],["MATCH,REJECT"])

    def test_gain_and_peak_limit(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("media dependencies only installed on server")
        with patch.object(live,"np",np,create=True):
            gain=live.SpeechGain()
            for x in [0,1000,32767,-32768]:
                data=np.full(live.FRAME,x,dtype=np.float32)
                out=np.frombuffer(gain.apply(data),dtype="<i2").astype(int)
                self.assertLessEqual(max(abs(out)),29000)
                self.assertTrue(np.all(np.sign(out)==np.sign(x)))
                if x==1000:
                    self.assertGreater(min(out),3000)


class LiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.channel=Mock(readyState="open")
        self.s=live.Session(self.channel)
        self.addCleanup(self.s.cancel)

    def event(self,kind,**item):
        self.s.message(json.dumps({"type":kind,"item":item}))

    def handoff(self,key):
        self.event("delegation.created",id=key,target="client",type="delegation")

    def test_trigger(self):
        for q in ["进入实时对话。","打开 GPT Live","开始全双工语音对话模式"]:
            self.assertTrue(live.requested(q))
        for q in ["进入实时对话是什么意思？","不要进入实时对话","实时对话","开始连续对话"]:
            self.assertFalse(live.requested(q))
        for q in ["退出实时对话","结束 GPT Live","退下","没事了","挂断通话"]:
            self.assertTrue(live.stopping(q))
        for q in ["不要退出实时对话","解释实时对话","结束实时对话后会怎样"]:
            self.assertFalse(live.stopping(q))

    @patch.object(live,"rpc",new_callable=AsyncMock)
    async def test_one_delegation_per_utterance(self,rpc):
        rpc.return_value={"answer":"答"*212}
        self.event("output_transcript.added",text="不要执行音箱自己说的话")
        self.handoff("no-user")
        self.event("input_transcript.added",text="北京")
        self.event("input_transcript.added",text="天气")
        self.handoff("one")
        self.handoff("one")
        await self.s.worker
        self.handoff("two")
        await asyncio.sleep(.01)
        rpc.assert_awaited_once_with(live.VOICE,{"question":"北京天气"},65)
        frames=[json.loads(c.args[0]) for c in self.channel.send.call_args_list]
        parts=[e["content"][0]["text"] for e in frames]
        self.assertEqual("".join(parts),rpc.return_value["answer"])
        self.assertTrue(all(len(p.encode())<=500 for p in parts))
        self.assertTrue(all(e["delegation_item_id"]=="one" for e in frames))

    @patch.object(live,"rpc",new_callable=AsyncMock)
    async def test_only_missing_speech_retried_once(self,rpc):
        rpc.return_value={"answer":"任务已受理"}
        self.event("input_transcript.added",text="检查服务器")
        self.handoff("one")
        await self.s.worker
        self.assertIsNotNone(self.s.replay)
        for _ in range(2):
            self.s.retry_speech("one","任务已受理",1)
        self.assertEqual(self.channel.send.call_count,2)
        self.assertEqual(*self.channel.send.call_args_list)
        rpc.assert_awaited_once()

    @patch.object(live,"rpc",new_callable=AsyncMock)
    async def test_speech_and_new_input_cancel_retry(self,rpc):
        rpc.return_value={"answer":"好的"}
        for key in ("speech","audio","barge"):
            self.event("input_transcript.added",text="北京天气")
            self.handoff(key)
            await self.s.worker
            timer=self.s.replay
            self.assertIsNotNone(timer)
            if key=="speech":
                self.event("output_transcript.added",text="好的")
            elif key=="audio":
                self.s.heard_output(live.time.monotonic())
            else:
                self.event("input_transcript.added",text="等等")
            self.assertTrue(timer.cancelled())
        self.assertEqual(self.channel.send.call_count,3)

    @patch.object(live,"rpc",new_callable=AsyncMock)
    async def test_stop_or_late_answer(self,rpc):
        self.event("input_transcript.added",text="结束实时")
        self.event("input_transcript.added",text="对话。")
        self.handoff("bye")
        await self.s.worker
        self.assertEqual(self.s.reason,"spoken-exit")
        self.event("input_transcript.added",text="检查一下服务器")
        self.handoff("old")
        rpc.assert_not_called()
        self.channel.send.assert_not_called()

    @patch.object(native,"SIM",False,create=True)
    @patch.object(native,"event")
    @patch.object(native,"live_call")
    @patch.object(native,"end_chime")
    @patch.object(native,"listen",side_effect=["进入实时对话。"])
    def test_explicit_start_hands_back_to_wake(self,listen,chime,run,events):
        native.conversation()
        run.assert_called_once()
        listen.assert_called_once()
        chime.assert_called_once()
