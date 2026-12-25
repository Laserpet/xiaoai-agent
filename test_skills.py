import unittest
from unittest.mock import patch,MagicMock
from datetime import datetime, timedelta
import lx_skills as transport
from lx_home import Home,climate
from lx_outlook import CN,Outlook,encode,day,Graph,Clarify

def fixture():
    return {"客厅吸顶灯":dict(kind="light",room="客厅",model="example.ceiling",eid="light.test",
            device="a"*32,dim=True),"冰箱门":dict(kind="door",room="厨房",model="example.contact",
            eid="binary_sensor.fridge",device="b"*32,dim=False)}

class Policy(unittest.TestCase):
    def test_climate(self):
        reg={k:{"room":k[:2],"kind":"temperature" if "温度" in k else "humidity"}
             for k in ("卧室温度","客厅温度","阳台温度","书房湿度","客厅湿度")}
        vals={"卧室温度":("15",None),"客厅温度":("21",None),"阳台温度":("4",None),
              "书房湿度":("67",None),"客厅湿度":("unavailable",None)}
        s=climate(vals,reg,1)
        for phrase in ("卧室偏冷","书房偏潮","1项读数不可用"):self.assertIn(phrase,s)
        self.assertNotIn("阳台",s)
        self.assertIn("冬季参考",climate({"客厅温度":("20",None)},reg,12))
        self.assertIn("无法判断",climate({"书房湿度":("102",None)},reg,12))

    def test_light_questions(self):
        h=Home(fixture())
        h.change=MagicMock()
        h.read=MagicMock(return_value={"客厅吸顶灯":("on",128)})
        for q in ("嗯家里现在的灯有哪些开了","家里的灯是不是都关上了","家里哪些灯开着"):
            self.assertIn("客厅吸顶灯",h.answer(q))
        h.read.return_value={"客厅吸顶灯":("unavailable",None)}
        self.assertIn("未知",h.answer("家里的灯是不是都关上了"))
        h.change.assert_not_called()

    def test_block(self):
        with patch.object(transport,"rpc") as rpc:
            for q in ("厨房电源","关闭电闸","插座","空气开关","继电器","查电压","插排","打开总闸","门锁"):
                self.assertIn("没有",transport.route_skill(q))
            rpc.assert_not_called()
        for eid in ("switch.test","light.breaker","light.power","sensor.outlet"):
            data=fixture()
            data["客厅吸顶灯"]["eid"]=eid
            with self.assertRaises(ValueError):Home(data)

    def test_allow_light_only(self):
        h=Home(fixture())
        with patch("lx_home.post") as call,patch("lx_home.time.sleep"):
            call.side_effect=['["light.test","off",null]','', '["light.test","on",128]']
            self.assertIn("50",h.answer("请帮我把客厅的灯调到百分之五十"))
            self.assertEqual(call.call_args_list[1].args,
                ("services/light/turn_on",{"entity_id":"light.test","brightness_pct":50},True))
            self.assertNotIn("台灯",call.call_args_list[0].args[1]["template"])

    def test_no_spurious_writes(self):
        h=Home(fixture())
        h.read=MagicMock(return_value={"冰箱门":("off",None),"客厅吸顶灯":("off",None)})
        h.change=MagicMock()
        for q in ("不要打开客厅灯","把所有灯关掉","客厅灯开了吗","打开冰箱门","关掉客厅灯然后开门","关闭客厅灯和插座"):
            h.answer(q)
        h.change.assert_not_called()
        h.answer("把客厅灯打开")
        h.change.assert_called_once_with("客厅吸顶灯",True)
        self.assertIn("关着",h.answer("冰箱门关了吗"))

class Calendar(unittest.TestCase):
    def setUp(self):
        self.graph=MagicMock()
        tomorrow=day("明天",datetime.now(CN)).replace(hour=15)
        self.event={"subject":"看牙","id":"lesson1","type":"singleInstance","sensitivity":"normal",
            "isCancelled":False,"isOrganizer":True,"isOnlineMeeting":False,"isAllDay":False,"attendees":[],
            "start":encode(tomorrow),"end":encode(tomorrow+timedelta(minutes=30)),"changeKey":"one","@odata.etag":"one"}
        self.graph.calendar.return_value=[self.event]
        self.graph.event.return_value=self.event
        self.graph.create.return_value=self.event
        self.voice=Outlook(lambda:self.graph)

    def test_repeat_and_confirm(self):
        self.assertIn("确认新建日程",self.voice.answer("新建日程明天下午三点看牙"))
        self.graph.create.assert_not_called()
        self.assertIn("已创建",self.voice.answer("确认新建日程"))
        self.voice.answer("确认新建日程")
        self.graph.create.assert_called_once()

    def test_move(self):
        r=self.voice.answer("把明天的看牙日程推迟一小时")
        self.assertIn("16点",r)
        self.graph.move.assert_not_called()
        self.voice.answer("取消操作")
        self.voice.answer("确认修改日程")
        self.graph.move.assert_not_called()
        self.voice.answer("把明天的看牙日程改到下午四点")
        self.assertEqual(self.voice.pending["start"].hour,16)
        self.voice.answer("确认修改日程")
        self.graph.move.assert_called_once()

    def test_expire_or_reject(self):
        self.voice.answer("新建日程明天下午三点看牙")
        self.voice.pending["deadline"]=0
        self.voice.answer("确认新建日程")
        self.graph.create.assert_not_called()
        for update in ({"attendees":[{}]},{"isOrganizer":False},{"type":"occurrence"},{"isOnlineMeeting":True}):
            self.graph.event.return_value={**self.event,**update}
            self.voice.answer("把明天的看牙日程推迟一小时")
            self.voice.answer("确认修改日程")
        self.graph.move.assert_not_called()
        self.assertIn("没有执行",self.voice.answer("删除日程"))
        self.assertIn("没有执行",self.voice.answer("给客户发送邮件"))

    def test_graph_guards(self):
        g=Graph.__new__(Graph)
        g.request=MagicMock(return_value=self.event)
        with self.assertRaises(Clarify):g.move({"id":"a","version":"stale"})
        g.request.assert_called_once()
        self.assertIn("$select",g.request.call_args.args[0])
        g.request.return_value={"unreadItemCount":3}
        self.assertEqual(g.unread(),3)
        self.assertEqual(g.request.call_args.args,("/mailFolders/inbox?$select=unreadItemCount",))
        self.graph.unread.return_value=3
        self.assertIn("3封",self.voice.answer("有几封未读邮件"))
