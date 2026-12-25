import json
import unittest
from unittest.mock import MagicMock, patch

import bridge


def event(text, final=True, name="RecognizeResult"):
    return json.dumps({"header": {"name": name, "namespace": "SpeechRecognizer", "dialog_id": "dummy"},
                       "payload": {"is_final": final, "results": [{"text": text}]}}).encode()


class VoiceTests(unittest.TestCase):
    def test_hermes(self):
        for name in ("请问赫尔墨斯", "请问Hermes", "请问 HERMES", "赫尔摩斯", "问赫尔默斯"):
            self.assertEqual(bridge.route(event(name + "，明天天气怎么样")),
                             ("dummy", "明天天气怎么样", "hermes"))
        self.assertEqual(bridge.route(event("请问赫尔墨斯。")), ("dummy","","hermes"))
        self.assertEqual(bridge.route(bridge.MARK.encode()+event("联网搜索天坛")),
                         ("dummy","联网搜索天坛","local"))
        self.assertIsNone(bridge.route(bridge.MARK.encode()+event("不要触发",False)))
        self.assertIsNone(bridge.route(event("希腊神话中的赫尔墨斯是谁")))
        self.assertIsNone(bridge.route(event("爱马仕多少钱")))
        self.assertEqual(bridge.route(event("请问大模型，什么是Hermes")),("dummy","什么是Hermes","direct"))

    def test_trigger(self):
        for q in ("大模型，太阳有多大", "请问大模型太阳有多大", "问大模型：太阳有多大"):
            self.assertEqual(bridge.parse(event(q)), ("dummy", "太阳有多大"))
        self.assertEqual(bridge.parse(event("模型测试连接")), ("dummy", bridge.TEST))

    def test_ignored(self):
        for line in (event("请打开客厅灯"), event("模型帮我开灯"), event("请问明天天气如何"),
                     event("大模型"), event("大模型，"), event("大模型说你好", False),
                     event("大模型说你好", name="SpeakStream"), b"bad", b"{}", b""):
            self.assertIsNone(bridge.parse(line))

    @patch("bridge.subprocess.run")
    def test_speech_uses_stdin(self, call):
        call.return_value.stdout = b'{"code":0}'
        text = "小爱 ' 和 $() 的测试"
        bridge.say(text)
        self.assertNotIn(text, str(call.call_args.args))
        self.assertEqual(json.loads(call.call_args.kwargs["input"])["text"], text)

    @patch.dict(bridge.os.environ, {"LX06_MODEL": ""})
    @patch("bridge.urllib.request.build_opener")
    def test_go(self, opener):
        from voice_hermes import GO_MODEL
        response = MagicMock()
        response.read.return_value = b'{"choices":[{"message":{"content":"test"}}]}'
        opener.return_value.open.return_value.__enter__.return_value = response
        self.assertEqual(bridge.ask("go", "dummy", "test"), "test")
        req = opener.return_value.open.call_args.args[0]
        self.assertIn("/inference/go/", req.full_url)
        self.assertEqual(json.loads(req.data)["model"], "deepseek-v4.1-flash-fast")
        self.assertEqual(json.loads(req.data)["model"], GO_MODEL)
        self.assertEqual(json.loads(req.data)["thinking"]["type"], "disabled")
        self.assertTrue(req.get_header("X-opencode-session").startswith("ses_"))
        self.assertEqual(json.loads(req.data)["messages"][-1]["content"], "test")
