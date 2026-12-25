import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet

from lx_task_queue import TaskQueue
import lx_tasks as task
import lx_task_worker as worker
from voice_hermes import Voice
from lx_outlook import Outlook, SignInRequired


class TaskPolicy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.voice = Voice(Path(temp.name)/"memory.json", personal=True)

    @patch("lx_tasks.request",return_value="ok")
    def test_default(self,submit):
        for q in ("我的服务器上的服务正常吗","检查一下相册服务","个人 Hermes 运行正常吗",
                  "查询一下 Docker 状态","音箱服务怎么样","帮我检查一下服务器",
                  "明天有什么日程","我今天有没有什么要处理的事情","我明天有什么安排",
                  "帮我写一份读书计划","整理一下露营清单","下发任务，制定一周跑步计划"):
            self.assertEqual(self.voice.handle(q), task.ACK, q)
            submit.assert_called_once()
            submit.reset_mock()
        self.assertFalse(self.voice.history)

    def test_instant_and_restricted(self):
        for q in ("现在几点了","查一下北京天气","联网搜索北京大学官网","明天要带伞吗",
                  "打开书房灯","查一下客厅温度","确认创建日程","查看个人记忆",
                  "重启服务器","看看电源状态","帮我整理聊天记录","总结我的日记",
                  "分析一下我的密码","帮我删除服务器上的文件","编写脚本并执行",
                  "每天定时检查服务器","查看服务器日志","请问光为什么会折射"):
            self.assertIsNone(task.classify(q),q)
        with patch("lx_tasks.request") as submit:
            self.assertIn("没有开放",self.voice.handle("交给后台，重启服务器"))
            submit.assert_not_called()

    @patch("lx_tasks.request")
    def test_ack_and_latest(self,submit):
        for state,phrase in (("busy","稍后"),("duplicate","相同"),("sent","已交给"),("retry","重试")):
            submit.return_value=state
            q="检查服务器" if state in ("busy","duplicate") else "后台任务进度"
            self.assertIn(phrase,self.voice.handle(q))
        submit.side_effect=TimeoutError()
        self.assertNotEqual(self.voice.handle("检查服务器"),task.ACK)

    @patch("lx_tasks.request",return_value="ok")
    @patch("lx_tasks.rpc")
    def test_calendar_confirmation(self,rpc,submit):
        rpc.return_value="请确认新建日程。"
        self.assertIn("确认新建",self.voice.handle("添加日程明天下午三点上课"))
        submit.assert_not_called()
        rpc.return_value="个人 Outlook 尚未授权。"
        self.assertEqual(self.voice.handle("添加日程明天下午三点上课"),task.ACK)
        self.assertNotIn("上课",submit.call_args.args[0])
        self.assertIn("没有创建",worker.execute(submit.call_args.args[0]))

    def test_calendar_reader(self):
        graph=Mock()
        graph.calendar.return_value=[{"subject":"private event"}]
        outlook=Outlook(lambda:graph)
        outlook.pending={"sample":1}
        self.assertIn("1项日程",outlook.summary("明天有什么日程"))
        self.assertNotIn("private",outlook.summary("明天的安排"))
        self.assertIn("不能",outlook.summary("确认创建日程"))
        self.assertEqual(outlook.pending,{"sample":1})
        graph.create.assert_not_called()
        graph.move.assert_not_called()
        self.assertIn("尚未授权",Outlook(Mock(side_effect=SignInRequired())).summary("日程"))
        with patch("lx_task_worker.rpc",return_value="private event"):
            self.assertNotIn("private",worker.execute("明天有什么日程"))

    @patch("lx_task_worker.compose")
    @patch("lx_task_worker.status_answer",return_value="服务正常")
    def test_status_is_local(self,look,write):
        self.assertIn("服务正常",worker.execute("检查一下相册服务"))
        look.assert_called_once()
        write.assert_not_called()
        for q in ("重启服务","请删除日记","恢复供电","查询密码"):
            self.assertEqual(worker.accept_request(None,{"question":q}),"blocked")

    @patch("lx_task_worker.urllib.request.build_opener")
    def test_fixed_outbound(self,opener):
        topic="mocktopic"+"0"*24
        send=worker.publisher(topic)
        response=opener.return_value.open.return_value.__enter__.return_value
        response.status=200
        response.read.return_value=json.dumps({"topic":topic,"event":"message","id":"a"}).encode()
        send("aa0101","单向测试")
        req=opener.return_value.open.call_args.args[0]
        self.assertEqual(req.full_url,"https://ntfy.sh/")
        self.assertEqual(json.loads(req.data)["message"],"单向测试")
        response.read.return_value=b"{}"
        with self.assertRaises(ValueError):send("aa0202","test")


class QueueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "queue.sqlite"
        self.key = Fernet.generate_key()
        self.queue = TaskQueue(self.db, self.key)
        clock = patch("lx_task_queue.time.time", return_value=100000)
        self.now = clock.start()
        self.addCleanup(clock.stop)

    def test_accepted_before_execution(self):
        run = Mock(return_value="result should remain encrypted")
        publish = Mock(side_effect=[TimeoutError(), None])
        self.assertEqual(self.queue.latest(), "none")
        self.assertEqual(self.queue.add("private question"), "ok")
        self.assertEqual(self.queue.add("private question"), "duplicate")
        self.assertEqual(self.queue.latest(), "queued")
        self.assertNotIn(b"private question", self.db.read_bytes())
        self.queue.step(run, publish)
        self.assertNotIn(b"result should remain encrypted", self.db.read_bytes())
        self.queue.step(run, publish)
        self.assertEqual(self.queue.latest(), "retry")
        self.assertFalse(self.queue.step(run, publish))
        self.now.return_value += 6
        reopened = TaskQueue(self.db, self.key)
        reopened.step(run, publish)
        run.assert_called_once_with("private question")
        self.assertEqual(publish.call_count, 2)
        self.assertEqual(publish.call_args_list[0], publish.call_args_list[1])
        self.assertEqual(reopened.latest(), "sent")
        self.assertFalse(reopened.step(run, publish))

    def test_crash_and_stale(self):
        run = Mock(side_effect=KeyboardInterrupt())
        send = Mock()
        self.queue.add("first")
        with self.assertRaises(KeyboardInterrupt):
            self.queue.step(run, send)
        after = TaskQueue(self.db, self.key)
        after.step(run, send)
        self.assertIn("未确认", send.call_args.args[1])
        after.add("second")
        self.now.return_value += 700
        after.step(run, send)
        after.step(run, send)
        self.assertIn("过期", send.call_args.args[1])
        run.assert_called_once_with("first")

    def test_queue_limit_and_failure(self):
        for n in range(6):
            self.assertEqual(self.queue.add(str(n)), "ok")
        self.assertEqual(self.queue.add("full"), "busy")
        self.assertEqual(self.queue.latest(), "queued")
        run = Mock(return_value="ok")
        send = Mock(side_effect=TimeoutError())
        with patch.object(self.queue, "RETRY", ()):
            for _ in range(12):
                self.queue.step(run, send)
        self.assertEqual(self.queue.latest(), "failed")
        self.assertEqual(self.queue.add("full"), "ok")
