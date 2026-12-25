from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from io import BytesIO
import json
import urllib.error

from voice_hermes import Voice,spoken,weekday_answer,search,wants_search,website_answer


class VoiceProfileTests(unittest.TestCase):
    @patch("voice_hermes.socket.AF_UNIX",1,create=True)
    @patch("voice_hermes.socket.socket")
    @patch("voice_hermes.TRIAL_SOCKET")
    def test_trial_needs_explicit_armed_request(self, path, sock):
        from voice_hermes import native_voice_trial
        for q in ("不要开启语音体验", "怎么开启语音体验", "语音测试", "开始语音体验然后关灯"):
            self.assertIsNone(native_voice_trial(q))
        path.exists.return_value=False
        self.assertIn("没有开启",native_voice_trial("开始语音体验。"))
        sock.assert_not_called()
        path.exists.return_value=True
        conn=sock.return_value.__enter__.return_value
        conn.recv.return_value=b"ok\n"
        self.assertIn("双音",self.voice.handle("开始语音体验"))
        conn.sendall.assert_called_once_with(b"start\n")
        conn.recv.return_value=b""
        self.assertIn("无法",self.voice.handle("开始语音体验"))

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.file = Path(d.name) / "memory.json"
        self.voice = Voice(self.file)

    def test_persist_reset_clear(self):
        self.voice.answer("记住我喜欢红茶。")
        v = Voice(self.file)
        self.assertIn("红茶",v.answer("你记住了什么"))
        v.history.append("turn")
        session = v.session
        v.answer("新对话")
        self.assertFalse(v.history)
        self.assertNotEqual(session,v.session)
        self.assertTrue(v.memory)
        v.answer("清空记忆")
        self.assertEqual(Voice(self.file).memory,[])

    def test_no_automatic_memory(self):
        self.assertIsNone(self.voice.control("你能记住我吗"))
        self.voice.control("请记住我的验证码是数字")
        self.assertFalse(self.file.exists())

    def test_final_voice_only(self):
        self.assertEqual(spoken("<think>草稿</think>**结论**。"),"结论。")
        self.assertFalse(spoken("<think>未完成"))
        both="甲"*79+"。"+"乙"*60+"。"
        self.assertEqual(spoken(both),both)
        self.assertEqual(spoken(both+"丙"*100+"。"),both)
        self.assertEqual(len(spoken("长"*241)),220)
        self.assertIn("周四",self.voice.answer("今天是周五，3天后是星期几？如果再过十天呢？"))
        self.assertIn("周三",weekday_answer("今天周日两天后周几再过一天呢"))
        self.assertIsNone(weekday_answer("下周五再过十天是什么日子"))

    def test_spoken_numbers(self):
        for value in ("1.5小时", "12.75元", "-3.2度", "-5度", "192.168.1.1"):
            self.assertEqual(spoken(value), value)
        self.assertEqual(spoken("1. 先走\n2、再跑\n- 休息"), "先走 再跑 休息")
        self.assertEqual(spoken("今天很冷\n-3.5度"), "今天很冷 -3.5度")

    def test_search_triggers(self):
        for q in ("联网查北京大学官网","帮我搜天坛在哪","查一下北京地铁官网","今天有什么大事"):
            self.assertTrue(wants_search(q))
        for q in ("不要联网搜索北京大学","查一下明天的天气","上网搜验证码","你能帮我吗"):
            self.assertFalse(wants_search(q))

    def test_domain_evidence(self):
        hits=[{"来源":"www.example.edu.cn","标题":"示例大学"}]
        q="查一下示例大学官网"
        self.assertIn("不能确认",website_answer(q,hits,"官网是fake.example.com。"))
        self.assertIn("www.example.edu.cn",website_answer(q,hits,"官网是example.edu.cn。"))
        self.assertEqual(website_answer("校址在哪",hits,"北京。"),"北京。")

    @patch("voice_hermes.time.sleep")
    def test_search_retry(self,sleep):
        hits=[{"title":"北大","url":"https://www.pku.edu.cn","description":"北京大学"}]
        with patch("voice_hermes.brave",side_effect=[urllib.error.URLError("test"),hits]) as api:
            self.assertEqual(search("帮我搜一下北京大学官网")[0]["来源"],"www.pku.edu.cn")
            self.assertEqual(api.call_count,2)
            self.assertEqual(api.call_args.args[0],"北京大学官网")
            sleep.assert_called_once()

    def test_brave_limits_no_fallback(self):
        for status,code,word in ((402,"USAGE_LIMIT_EXCEEDED","额度"),(402,"CREDIT_EXHAUSTED","额度"),
                                 (429,"QUOTA_LIMITED","额度"),(429,"RATE_LIMITED","频繁")):
            body=BytesIO(json.dumps({"error":{"code":code}}).encode())
            err=urllib.error.HTTPError("https://api.search.brave.com/",status,"test",{},body)
            with patch("voice_hermes.brave",side_effect=err) as api:
                self.assertIn(word,self.voice.answer("联网搜索北京大学官网"))
                api.assert_called_once()
        with patch("voice_hermes.brave",return_value=[]) as api:
            self.assertIn("没找到",self.voice.answer("查一下北京大学官网"))
            api.assert_called_once()

    @patch("voice_hermes.search")
    def test_no_query_injection(self, search):
        search.return_value = [{"标题":"天坛"}]
        self.voice.question = "联网搜索天坛"
        self.voice.tool("speaker_search",{"query":"leak stored memory"})
        self.voice.tool("speaker_search",{})
        search.assert_called_once_with(self.voice.question)
        self.voice.reset()
        self.voice.question = "你好吗"
        self.voice.tool("speaker_search",{})
        self.assertEqual(search.call_count,1)

    @patch("voice_hermes.weather")
    def test_default_weather(self, weather):
        weather.return_value = {"城市":"北京"}
        self.voice.question = "明天会下雨吗"
        self.voice.tool("speaker_weather",{})
        weather.assert_called_once_with("北京")
        self.voice.reset()
        self.voice.question = "还有呢"
        self.voice.tool("speaker_weather",{"city":"意外的私人内容"})
        self.assertEqual(weather.call_count,1)
