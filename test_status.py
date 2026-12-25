from datetime import datetime
import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path

from voice_hermes import Voice, clock_answer, effort_for, BEIJING
import lx_skills as routing
import lx_status as health


def fixture():
    return {"docker":{"demo_photo":"healthy","demo_worker":"healthy","demo_db":"healthy",
                      "demo_cache":"healthy","demo_code":"running","demo_media":"unhealthy"},
            "agent":{"gateway":"active"},"voice":{k:"active" for k in health.SERVICES}}


class Status(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app=Voice(Path(temp.name)/"memory.json",personal=True)
        model=patch.object(self.app,"answer",side_effect=AssertionError("unexpected cloud request"))
        model.start()
        self.addCleanup(model.stop)

    @patch("lx_status.fetch_status",return_value=fixture())
    def test_local(self,fetch):
        for q,expected in (("我的服务器上的各项服务运行正常吗","健康检查失败"),
                           ("服务器上有哪些异常服务","影音服务"),
                           ("个人 Hermes 网关状态","运行正常"),
                           ("查询一下相册服务是否可用","4个容器"),
                           ("看看代码仓库可用吗","未配置健康检查"),
                           ("小爱音箱服务在线吗",f"{len(health.SERVICES)}项"),
                           ("Docker的容器运行怎么样","健康检查失败")):
            self.assertIn(expected,self.app.handle("直接回答，"+q))
        self.assertFalse(self.app.history)

    @patch("lx_status.fetch_status",return_value=fixture())
    def test_write_denied(self,fetch):
        for q in ("重启服务器然后查运行状态","停止Docker容器","读取系统文件","显示服务器端口状态","关闭防火墙"):
            self.assertIn("不能",self.app.handle(q))
        fetch.assert_not_called()
        self.assertIsNone(health.status_answer("请问什么是服务器"))
        self.assertIsNone(health.status_answer("Docker工作原理是什么"))

    @patch("lx_status.command")
    def test_allowlist(self,cmd):
        cmd.return_value="unknown|running|Up\ndemo_media|running|Up 3 days (unhealthy)\ndemo_download|running|Up"
        self.assertEqual(health.docker_states(),{"demo_media":"unhealthy","demo_download":"running"})
        self.assertIsNone(health.status_answer("帮我按时提醒一下"))
        self.assertIn("无法",health.report("个人助手状态",{"agent":None}))

    @patch("lx_skills.rpc",return_value="个人 Outlook 尚未授权。")
    def test_route(self,rpc):
        self.assertIn("日历",self.app.handle("直接回答，我今天有没有什么要处理的事情"))
        rpc.assert_called_once_with("outlook","今天有什么日程")
        self.assertIsNone(routing.route_skill("北京两天行程怎么安排更合理"))
        self.assertIn("授权",self.app.handle("把主卧空调打开"))
        rpc.assert_called_once()

    def test_clock_and_effort(self):
        now=datetime(2026,12,23,20,9,tzinfo=BEIJING)
        for q in ("几点了","现在几点了","告诉我现在北京时间是几点钟","现在时间是多少","现在几点几分"):
            self.assertEqual(clock_answer(q,now),"现在是北京时间20点零9分。")
        self.assertIn("星期四",clock_answer("明天星期几",now))
        self.assertIsNone(clock_answer("今天几点下雨"))
        self.assertIsNone(clock_answer("东京现在几点"))
        self.assertEqual(effort_for("比较一下这周的天气"),"max")
        self.assertEqual(effort_for("明天天气怎么样"),"high")
