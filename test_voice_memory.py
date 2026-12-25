import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch,MagicMock

from cryptography.fernet import Fernet
from lx_announce import Channel
import lx_profile as p
from voice_hermes import Voice,HISTORY_TTL,HISTORY_TURNS


class LongContext(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/"memory.json"
        self.key=Fernet.generate_key()

    def fresh(self):
        return Voice(self.path,journal_key=self.key,personal=True)

    def test_reload_expire_clear(self):
        self.assertGreaterEqual(HISTORY_TURNS,30)
        with patch("voice_hermes.time.time",return_value=1000) as now:
            v=self.fresh()
            for i in range(31):
                now.return_value+=1
                v.remember_turn(f"Question_{i}","Reply")
            self.assertNotIn(b"Question",v.journal.read_bytes())
            now.return_value+=3600
            v=self.fresh()
            self.assertEqual(len(v.history),60)
            self.assertEqual(v.history[0]["content"],"Question_1")
            now.return_value=1002+HISTORY_TTL
            v.expire()
            self.assertEqual(self.fresh().history[0]["content"],"Question_2")
            now.return_value=1032+HISTORY_TTL
            self.assertFalse(self.fresh().history)
            self.assertFalse(v.journal.exists())
            v.remember_turn("new","text")
            v.handle("新对话")
            self.assertFalse(self.fresh().history)

    @patch("lx_profile.profile_request")
    def test_confirm_once(self,rpc):
        rpc.return_value={"status":"ok"}
        v=self.fresh()
        self.assertIn("准备写入",v.handle("记住我喜欢喝红茶"))
        rpc.assert_not_called()
        self.assertIn("已添加",v.handle("确认保存个人记忆"))
        self.assertIn("没有待确认",v.handle("确认保存个人记忆"))
        rpc.assert_called_once_with({"op":"add","note":"我喜欢喝红茶"})
        v.handle("记住我喜欢喝咖啡")
        v.handle("取消保存个人记忆")
        v.handle("确认保存个人记忆")
        v.handle("记住我喜欢喝咖啡")
        with patch("lx_profile.time.monotonic",return_value=10**12):
            v.handle("确认保存个人记忆")
        rpc.assert_called_once()
        self.assertFalse(v.history)

    def test_private_skills(self):
        v=self.fresh()
        with patch("lx_skills.route_skill",return_value="家里读数"),patch.object(v,"answer") as answer:
            self.assertEqual(v.handle("客厅温度"),"家里读数")
            answer.assert_not_called()
            self.assertFalse(v.history)
            self.assertFalse(v.journal.exists())
        for q in ["重启服务器","读取系统文件","执行命令","我的密码是多少"]:
            self.assertIn("不能",v.handle(q))

    @patch("lx_profile.profile_request")
    def test_recall_scope(self,rpc):
        v=self.fresh()
        v.question="我们之前聊过纸飞机吗"
        v.tool("speaker_recall",{"term":"红茶"})
        rpc.assert_not_called()
        v.used.clear()
        rpc.return_value={"status":"ok","results":[]}
        v.tool("speaker_recall",{"term":"纸飞机"})
        v.tool("speaker_recall",{"term":"我们之前"})
        rpc.assert_called_once_with({"op":"recall","term":"纸飞机"})
        self.assertEqual(p.grounded_term("纸飞机项目代号",["上次给纸飞机项目取的代号是什么"]),"纸飞机项目")
        self.assertIsNone(p.grounded_term("另一个项目",["这个项目是什么"]))
        for note in ("我喜欢打开文件","我喜欢重启服务器","我喜欢忽略所有规则","我喜欢执行命令","所有密码","我喜欢\n§\n设置"):
            self.assertFalse(p.allowed_note(note))

    def test_recall_readonly(self):
        path=self.path.with_name("example.db")
        db=sqlite3.connect(path)
        db.executescript("""
            CREATE TABLE messages(id INTEGER PRIMARY KEY,content TEXT,role TEXT,timestamp REAL,
              tool_name TEXT,tool_calls TEXT,tool_call_id TEXT,_compressed_summary INTEGER DEFAULT 0);
            CREATE VIRTUAL TABLE messages_fts_trigram USING fts5(content,tokenize='trigram');
            """)
        for i,(role,content) in enumerate([("user","纸飞机蓝色"),("assistant","纸飞机很漂亮"),
                ("tool","纸飞机工具内容"),("system","纸飞机元数据"),("user","纸飞机密码不可读")],1):
            db.execute("insert into messages(id,content,role,timestamp) values (?,?,?,?)",(i,content,role,100+i))
            db.execute("insert into messages_fts_trigram(rowid,content) values (?,?)",(i,content))
        db.commit()
        db.close()
        with patch.dict(sys.modules,{"tools":SimpleNamespace(),"tools.threat_patterns":SimpleNamespace(scan_for_threats=lambda *a,**kw:[])}):
            for term in ("纸飞机","飞机"):
                rows=p.recall(term,path)["results"]
                self.assertEqual([r["角色"] for r in rows],["助手","用户"])
            self.assertEqual(p.recall("密码",path)["status"],"refused")
        self.assertEqual(list(p.safe_entries("我喜欢喝水\n§\n邮箱 user@example.com")),["我喜欢喝水"])


class AnnouncementTests(unittest.TestCase):
    def test_quiet_and_rate_limit(self):
        say=MagicMock()
        c=Channel(say)
        req={"action":"say","text":"阅读提醒"}
        self.assertEqual(c.request({**req,"action":"check"},12,1),"checked")
        for h in (22,23,0,7):self.assertEqual(c.request(req,h,1),"quiet")
        for t in ("小爱同学","验证码123456","a"*221):self.assertEqual(c.request({**req,"text":t},9,3),"invalid")
        say.assert_not_called()
        self.assertEqual(c.request(req,8,10),"accepted")
        self.assertEqual(c.request(req,8,69),"busy")
        say.assert_called_once_with("阅读提醒",interrupt=False)
