"""Local voice skill transport. Only direct, final transcripts are dispatched."""
import json
import re
import socket
import struct
import sys
from pathlib import Path
from urllib.request import HTTPRedirectHandler, build_opener

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

HTTP = build_opener(NoRedirect())
HOME_INTENT = re.compile(r'灯|门窗|门磁|家中|家里|窗户|窗子|有人|人在|人吗|有没有人|光照|照度|漏水|水浸|浸水|积水|温湿度|湿度|室温|空气质量|PM2[点.]?5|抽屉|衣柜|冰箱.*门|洗衣机.*门|传感器|家庭助手|home\s?assistant',re.I)
ROOM_TEMP = re.compile(r'(室内|屋里|门口|玄关|阳台|卧室|主卧|次卧|书房|厨房|餐厅|客厅|客卫|走道|空调|净水器|净化器|洗碗机|家里).*(温度|几度|多少度|湿度|有多热)')
DENY = re.compile(r'电源|电闸|总闸|配电|电箱|电压|电气|电路|供电|市电|电力|电费|电表|电量|用电|功率|跳闸|拉闸|合闸|断电|断路|保护开关|空气开关|空开|继电器|插座|插排|插线板|排插|电流|漏电|电池|电能|开关面板|充电|电控|电缆|门锁|开锁|解锁|power|outlet|breaker|relay|switch\.|socket|pdu|ups\b',re.I)
OFFICE = re.compile(r'日程|行程|日历|会议|安排|邮箱|邮件|未读信|草稿|outlook|收件箱|待办事项|确认(?:新建|创建|修改|改期|保存)|取消(?:新建|修改|保存|操作)',re.I)
ENDPOINTS = {name:f"/run/lx06-{name}/voice.sock" for name in ("home","outlook")}


def rpc(name,question):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(23)
        s.connect(ENDPOINTS[name])
        s.sendall(json.dumps({"question":question},ensure_ascii=False).encode()+b"\n")
        with s.makefile('rb') as f:
            reply=json.loads(f.readline(8192))["answer"]
        if reply is not None and not isinstance(reply,str):
            raise ValueError("reply")
        return reply


def route_skill(question):
    q = re.sub(r'[\s，。！、,.？!?]','',question)
    if DENY.search(q):
        return '音箱没有查询或控制电源、电闸和门锁的权限。'
    if q.startswith(("记住","请记住","帮我记住","查看记忆","清空记忆","你记住了什么")):
        return None
    if "空调" in q and re.search("打开|关掉|关闭|开一下|调到|调成|开空调|关空调|启动|制冷|制热",q) and not re.search("怎么|如何|为什么|原理|建议|如果|是否|能否|多少电",q):
        return "空调还没有授权给音箱，未发送控制指令。目前可以控制灯光、查询室温。"
    if re.search(r"(?:今天|明天|后天|今日|明日|我).{0,10}(?:有(?:没有)?什么|有哪些|还有哪些|有没有).{0,6}(?:待办|要处理|要办|要做的事|要完成的事)",q):
        # Only a fixed, read-only calendar lookup. The transcript can never become an action.
        when=next((word for word in ("后天","明天","明日","今天","今日") if word in q),"今天")
        try:
            appointments=rpc("outlook",when+"有什么日程")
        except (OSError,ValueError,KeyError,TypeError):
            return "日历服务暂时没连上，不能确认当天安排。"
        if not appointments or "尚未授权" in appointments:
            return "手机日历还没有接入，无法核对"+when+"的待办。你可以说出手头几件事，我帮你排先后顺序。"
        return "个人日历显示，"+appointments+"单独的待办清单没有接入。"
    if re.search(r"安排|规划|行程",q) and re.search(r"如何|怎么|怎样|建议|推荐|规划一下|设计|旅行|旅游|攻略|帮我排|先后顺序",q) and not re.search(r"会议|邮箱|邮件|日历|日程|查收|收件箱|未读|推迟|改期|删除",q):
        return None
    if OFFICE.search(q) and not q.startswith(("联网搜索","搜索一下")):
        name = "outlook"
    elif HOME_INTENT.search(q) or ROOM_TEMP.search(q):
        if re.search(r'天气|气温|天气预报|联网搜索',q) and not re.search('家里|室内|灯|传感器|门窗',q):
            return None
        name = "home"
    else:
        return None
    try:
        return rpc(name,question)
    except (OSError,ValueError,KeyError,TypeError):
        if name=="home":
            return "家庭设备服务暂时无法连接，没有确认操作结果。"
        return "请先完成个人微软账户授权，或检查日历服务。"


def serve(name, handler, summary=None):
    import pwd
    path=Path(ENDPOINTS[name])
    with socket.socket(socket.AF_UNIX) as s:
        path.unlink(missing_ok=True)
        s.bind(str(path))
        path.chmod(0o666)
        s.listen(3)
        print(name+" ready",flush=True)
        while True:
            conn,_=s.accept()
            with conn:
                try:
                    _,uid,_=struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                    caller=pwd.getpwuid(uid).pw_name if uid else "root"
                    if caller=="lx06tasks" and name=="outlook" and summary is not None:
                        action=summary
                    elif caller in ("root","lx06hermes"):
                        action=handler
                    else:continue
                    conn.settimeout(4)
                    with conn.makefile("rb") as f:
                        q=json.loads(f.readline(4096))["question"]
                    if not isinstance(q,str) or not 0<len(q)<=512:
                        continue
                    try:
                        reply=action(q)
                        print("voice",name,"handled" if reply else "skip",flush=True)
                    except Exception as e:
                        print("skill failure",name,type(e).__name__,getattr(e,'code',''),flush=True)
                        reply="服务暂时无法确认结果，请稍后检查，避免重复操作。"
                    conn.sendall(json.dumps({"answer":reply},ensure_ascii=False).encode()+b"\n")
                except (ValueError,OSError,KeyError,TypeError):
                    pass


if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    sys.modules["lx_skills"]=sys.modules[__name__]
    if sys.argv[1]=="home":
        from lx_home import Home
        serve("home",Home().answer)
    elif sys.argv[1]=="outlook":
        from lx_outlook import Outlook
        outlook=Outlook()
        serve("outlook",outlook.answer,outlook.summary)
