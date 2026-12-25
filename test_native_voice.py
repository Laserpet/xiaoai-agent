import json
import subprocess
import struct
import wave
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, call, patch

import bridge
import lx_native_trial as native
import lx_tasks
import voice_hermes as hermes
import wake


class NativeVoiceTests(unittest.TestCase):
    def test_effort(self):
        for phrase in ("北京有什么著名的景点？只说一个。","它在哪个区？","月亮离地球多远？"):
            self.assertEqual(hermes.effort_for(phrase),"low")
        for phrase in ("为什么月亮会发光？","天气怎么样","查一下北京大学官网","上次聊了什么"):
            self.assertEqual(hermes.effort_for(phrase),"high")
        for phrase in ("帮我详细分析一下","比较这两种方案","计算两个水池多久能注满"):
            self.assertEqual(hermes.effort_for(phrase),"max")

    def test_activation_and_exit(self):
        for q in ("开始语音体验","开始连续对话","请打开连续对话的文档","别开始连续对话"):
            self.assertEqual(bool(hermes.trial_request(q)), q.startswith("开始"))
        for q in ("结束体验。","停止","请结束对话吧","退出连续对话","再见！","退下。","好了，你退下吧！","请你退下","你可以退下了"):
            self.assertTrue(native.is_stop(q),q)
        for q in ("什么时候结束体验","不要结束对话","怎么退出","结束体验后会怎么样","不要退下","退下是什么意思"):
            self.assertFalse(native.is_stop(q))

    def test_spoken_goodbyes(self):
        for q in ("没事了","没事儿，不用了。","没事儿就不用了","没事的不用了","没有其他问题了","我这没事了，可以退下。",
                  "现在你可以退下了","嗯，你可以先退下了，谢谢。","好了，你可以推下了。",
                  "那你可以退下了","你可以线推下了","您先休息吧","再见","拜拜","就这样吧",
                  "结束本次对话","我没事儿了","先不聊了","好，没事了，你退下吧"):
            self.assertTrue(native.is_stop(q),q)
        for q in ("不用退出","不用你退下","不需要结束对话","没事了，不过再查一下天气","麻烦你推荐一下","解释一下退下",
                  "我还没说完","你说的退出是什么意思","再见怎么用英语说","没问题，继续",
                  "不要结束本次对话","我可以退下了吗","你可以退下了这句话是什么意思",
                  "结束会议","结束后台任务","不用了，改成明天","没事儿不用开灯",
                  "你可以再说一遍吗","好的","确认保存个人记忆"):
            self.assertFalse(native.is_stop(q),q)

    @patch("wake.socket.AF_UNIX",1,create=True)
    @patch("wake.subprocess.run")
    @patch("wake.socket.socket")
    @patch("wake.VOICE_START")
    def test_direct_wake_once_and_ignore_retrigger(self,path,sock,run):
        path.parent.is_dir.return_value=True
        path.exists.return_value=True
        conn=sock.return_value.__enter__.return_value
        conn.recv.return_value=b"ok\n"
        self.assertEqual(wake.handoff(),"native")
        path.exists.return_value=False
        self.assertEqual(wake.handoff(),"busy")
        conn.sendall.assert_called_once_with(b"start\n")
        run.assert_not_called()

    @patch.object(native,"bridge",bridge,create=True)
    @patch.object(native,"SIM",False,create=True)
    @patch.object(native,"event")
    @patch.object(native.time,"sleep")
    @patch.object(native,"play")
    @patch.object(native,"listen")
    @patch.object(native,"end_chime")
    @patch.object(bridge,"hermes",return_value="答复")
    def test_conversation_limits_and_exit(self,backend,end_chime,listen,play,sleep,events):
        questions=[f"第{i}个问题" for i in range(1,34)]
        listen.side_effect=questions+["退下。"]
        native.conversation()
        self.assertEqual(backend.call_args_list,[call(q) for q in questions])
        self.assertEqual(play.call_args_list,[call("答复")]*33)
        end_chime.assert_called_once_with()
        for last,expected in (("",1),("……",1),("结束对话",1),(None,1),("没事了",1),("小爱同学，几点了？",0)):
            backend.reset_mock()
            play.reset_mock()
            end_chime.reset_mock()
            listen.side_effect=[last]
            native.conversation()
            self.assertEqual(end_chime.call_count,expected)
            play.assert_not_called()
            backend.assert_not_called()
        listen.reset_mock()
        listen.side_effect=["剩下的我自己来，你忙去吧"]
        backend.return_value=None
        native.conversation()
        backend.assert_called_once()
        end_chime.assert_called_once_with()
        listen.assert_called_once()
        play.assert_not_called()
        backend.return_value="长回答"
        listen.reset_mock()
        listen.side_effect=["长回答","不应开始第二轮"]
        play.side_effect=native.PlaybackError
        with self.assertRaises(native.PlaybackError):
            native.conversation()
        listen.assert_called_once()

    @patch("voice_hermes.credential",return_value="test")
    def test_agent_ends_only_live_dialog(self,credential):
        with tempfile.TemporaryDirectory() as folder:
            app=hermes.Voice(Path(folder)/"memory.json")
            def make_agent(**options):
                tools=set(app.tools)
                if "lx06session" in options["enabled_toolsets"]:
                    tools.add(hermes.END_TOOL)
                def run(*args,**kwargs):
                    if hermes.END_TOOL in tools:
                        app.tool(hermes.END_TOOL,{})
                    return {"completed":True,"final_response":"下次再聊。"}
                return Mock(valid_tool_names=tools,tools=[{"function":{"name":n}} for n in tools],
                            run_conversation=run)
            question="剩下的我自己来，你忙去吧。"
            with patch.dict("sys.modules",{"run_agent":Mock(AIAgent=make_agent)}):
                self.assertEqual(hermes.handle_request(app,question,"lx06trial"),{"end_conversation":True})
                self.assertFalse(app.history)
                self.assertEqual(hermes.handle_request(app,question,"lx06bridge"),{"answer":"下次再聊。"})
                self.assertEqual(len(app.history),2)
            app.used={"speaker_weather":"{}"}
            self.assertIn("continue",app.tool(hermes.END_TOOL,{}))
            self.assertNotIn(hermes.END_TOOL,app.used)

    @patch.object(native,"voice",create=True)
    @patch.object(native,"transcribe_local",return_value={"success":True,"transcript":""})
    def test_silent_vs_unrecognized(self,asr,voice):
        def finish(**callbacks):
            if spoken:
                voice.transcribe_recording("local.wav")
            callbacks["on_status"]("idle")
            return True
        voice.start_continuous.side_effect=finish
        for spoken,expected in ((False,None),(True,""),(False,None)):
            self.assertEqual(native.listen(),expected)
        asr.assert_called_once()

    @patch.object(native,"bridge",bridge,create=True)
    @patch.object(native,"SIM",False,create=True)
    @patch.object(native,"event")
    @patch("lx_native_trial.subprocess.run")
    def test_chime_never_records_or_retries(self,run,events):
        native.end_chime()
        cmd=run.call_args.args[0][-1]
        self.assertIn("hermes-end.wav",cmd)
        self.assertIn("/tmp/mipns/mute",cmd)
        self.assertNotIn("arecord",cmd)
        self.assertNotIn("text_to_speech",cmd)
        events.assert_called_once_with("end-chime-complete")
        run.side_effect=subprocess.CalledProcessError(1,["ssh"])
        native.end_chime()
        events.assert_called_with("end-chime-unavailable")
        self.assertEqual(run.call_count,2)

    def test_chime_pitches(self):
        from kws.make_chime import write
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for file,pitches in (("hermes.wav",(659,880)),("hermes-end.wav",(880,659))):
            path=Path(folder.name)/file
            write(path,*pitches)
            with wave.open(str(path),"rb") as wav:
                self.assertEqual(wav.getparams()[:4],(1,2,16000,6400))
                samples=struct.unpack("<6400h",wav.readframes(6400))
            for start,pitch in zip((160,2320),pitches):
                rising=[i for i in range(start,start+1440) if samples[i-1]<=0<samples[i]]
                measured=16000*(len(rising)-1)/(rising[-1]-rising[0])
                self.assertAlmostEqual(measured,pitch,delta=6)

    @patch("lx_tasks.request",return_value="ok")
    @patch("lx_profile.profile_request",return_value={"status":"ok"})
    @patch("lx_skills.rpc",return_value="传感器返回值")
    def test_shared_worker_permissions(self,rpc,profile,submit):
        with tempfile.TemporaryDirectory() as folder:
            app=hermes.Voice(Path(folder)/"memory.json",personal=True)
            def ask(q):
                return hermes.handle_request(app,q,"lx06trial")["answer"]
            self.assertIn("已经在连续对话",ask("开始连续对话。"))
            self.assertIn("听到双音后",ask("记住我喜欢喝红茶。"))
            profile.assert_not_called()
            self.assertIn("已添加",ask("确认保存个人记忆。"))
            profile.assert_called_once_with({"op":"add","note":"我喜欢喝红茶"})
            self.assertEqual(ask("客厅温湿度是多少？"),"传感器返回值")
            self.assertIn("没有查询或控制",ask("打开家里的电闸。"))
            rpc.assert_called_once()
            self.assertEqual(ask("检查一下服务器状态。"),lx_tasks.ACK)
            submit.assert_called_once()
            self.assertIn("不能",ask("重启服务器"))
            self.assertFalse(app.history)

    @patch("bridge.socket.AF_UNIX",1,create=True)
    @patch("bridge.socket.socket")
    def test_only_handoff_suppresses_xiaomi(self, sock):
        f=sock.return_value.__enter__.return_value.makefile.return_value.__enter__.return_value
        for started in (True,False):
            f.readline.return_value=json.dumps({"native_started":started,"answer":"听到双音后请讲。"})
            self.assertEqual(bridge.hermes("开始语音体验"),None if started else "听到双音后请讲。")
        f.readline.return_value=json.dumps({"end_conversation":True})
        self.assertIsNone(bridge.hermes("您忙去吧"))

    @patch.object(native,"bridge",bridge,create=True)
    @patch.object(native,"SIM",False,create=True)
    @patch.object(native,"event")
    @patch("lx_native_trial.subprocess.run")
    def test_native_tts(self,run,events):
        run.return_value.returncode=0
        run.return_value.stdout=b"accepted\nfinished\n"
        text="你好。这里是北京。"
        native.play(text)
        run.assert_called_once()
        self.assertEqual(json.loads(run.call_args.kwargs["input"]),{"text":text,"play":1})
        cmd=run.call_args.args[0][-1]
        self.assertIn(bridge.SPEAK,cmd)
        self.assertNotIn(text,cmd)
        self.assertNotIn("player_set_volume",cmd)
        run.return_value.stdout=b"accepted\n"+b"playing\n"*18+b"finished\n"
        native.play(text)
        for output in (b"accepted\n",b"accepted\nplaying\n",b"playing\nfinished\n",
                       b"accepted\nfinished\nplaying\n",b"accepted\nbad\nfinished\n"):
            run.return_value.stdout=output
            with self.assertRaises(native.PlaybackError):
                native.play(text)

    @patch.object(native,"detector",create=True)
    def test_short_audio_exit(self,detector):
        detector.is_ready.return_value=True
        detector.get_result.return_value="end"
        self.assertTrue(native.exit_match([0],"接触体验"))
        self.assertFalse(native.exit_match([0],"不要结束体验"))
        self.assertFalse(native.exit_match([0],"如何结束体验"))
        self.assertTrue(native.is_stop("结束体检"))
        detector.get_result.return_value="dismiss"
        self.assertTrue(native.exit_match([0],"退夏"))
        self.assertTrue(native.exit_match([0],"安妮可以退下了"))
        self.assertFalse(native.exit_match([0],"不要退下"))
        self.assertFalse(native.exit_match([0],"推荐一下"))
        detector.get_result.return_value="bye"
        self.assertTrue(native.exit_match([0],"八瓣。"))
        self.assertFalse(native.exit_match([0],"八百。"))
