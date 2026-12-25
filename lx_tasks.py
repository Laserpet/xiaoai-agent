"""LX06 voice task dispatch. Only direct utterances enter this module."""
import json
import re
import socket

from lx_profile import EXCLUDE
from lx_skills import DENY, HOME_INTENT, ROOM_TEMP, rpc
from lx_status import compact, status_query


SOCKET = "/run/lx06-tasks/voice.sock"
ACK = "已下发任务给 Agent，请在手机上查看通知。"
NOW = re.compile(r"^(?:请)?(?:直接回答|当场回答|直接说|当场说|现在就告诉我)[，,。:：\s]*")
LATER = re.compile(r"^(?:(?:请|帮我|麻烦你)?(?:交给后台|下发任务|后台处理|后台任务|后台帮我|交给智能体|交给[ ]*agent))[，,。:：\s]*", re.I)
STATUS = re.compile(r"(?:查一下|看看|查询|查看|刚才的|上一个|最近的)?(?:后台)?任务(?:进度|状态|怎么样了|完成了吗|处理好了吗|发出去了吗)")
CALENDAR = re.compile(r"日程|日历|会议|待办|(?:今天|明天|后天|今天的|明天的|下周|我).{0,10}(?:什么安排|哪些安排|有安排|什么行程|哪些行程|要处理的事|要办的事|要做的事)|行程安排|查.{0,6}(?:行程|安排)")
CHANGE = re.compile(r"新建|新增|添加|创建|加个|增加|改到|改成|移到|调整到|改为|推迟|延后|提前|修改|删除|取消|改期|安排一下|设置|加到|设定|提醒我")
INSTANT = re.compile(r"天气|气温|下雨|下雪|带伞|降雨|几点|星期几|周几|几号|日期|时间是|联网|上网|搜索|搜一下|新闻|热搜|实时|查资料|查一下|搜一搜|帮我搜")
COMPOSE = re.compile(r"整理|总结|归纳|拟(?:个|一|定|写|份)|起草|撰写|写(?:一|个|份|篇|段|封)|生成|列份|列(?:一|个)|制定|制订|计划一下|规划|策划|设计|比较|对比|分析|翻译|润色|改写|做(?:个|一|份)|准备(?:一|个|份)|拆解|给我.{0,8}(?:方案|计划|清单|建议|攻略)")
PRIVATE = re.compile(r"家里|家中|我家|个人记忆|上次|之前|刚才|上述|前面|那件|那个|我的|聊天记录|私聊|日程|音箱|相册|记住|记忆|提醒我|定时|每[天周月]|服务器|容器|终端|关机|重启|安装|部署|清理|指令|共享|推送|发给|发到|发消息|发邮件|打开|控制|关掉|关闭|删掉|账号|帐号|付款|下单|订票|验证码|密[匙钥码]|令牌|口令|凭证|隐私|个人信息|微信|真实姓名|ntfy|token|key\b|password|ssh|shell|sudo|cron|[<>\x00-\x1f]|(?:\d[\s-]?){7}", re.I)
BLOCK = "这项任务没有开放给后台，未执行。可以让我检查服务状态，或整理一份清单。"
STAGES = {
    "none": "过去一天没有后台任务。",
    "queued": "最近的任务正在排队。",
    "running": "最近的任务正在处理。",
    "notify": "结果正在发送到手机。",
    "retry": "通知发送失败，正在重试。",
    "sent": "最近一条结果已交给通知服务，请在手机上查看。",
    "failed": "最近一条通知最终发送失败，请检查通知服务。",
}


def classify(question):
    """Use the same allowlist at both ends. Unrecognized input never becomes a command."""
    q = compact(question)
    if DENY.search(q):
        return None
    if STATUS.fullmatch(q):
        return "progress"
    if q.startswith(("确认", "取消", "记住", "请记住", "帮我记住", "音箱记住", "清空")):
        return None
    if re.search("联网|搜索|网上搜|上网搜", q):
        return None
    if status_query(q):
        return "status"
    if CALENDAR.search(q) and not re.search("如何|怎么做|怎么用|怎么搭|意义|原理|旅行攻略|旅游攻略", q):
        return "calendar"
    if INSTANT.search(q) or HOME_INTENT.search(q) or ROOM_TEMP.search(q):
        return None
    if not COMPOSE.search(q) or EXCLUDE.search(question) or PRIVATE.search(q):
        return None
    return "compose"


def request(question):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(2)
        sock.connect(SOCKET)
        sock.sendall(json.dumps({"question": question}, ensure_ascii=False).encode()+b"\n")
        with sock.makefile("rb") as source:
            return json.loads(source.readline(256))["status"]


def dispatch(question):
    explicit = LATER.match(question)
    q = question if STATUS.fullmatch(compact(question)) else LATER.sub("", question).strip()
    kind = classify(q)
    if not kind:
        if not explicit or INSTANT.search(compact(q)) or DENY.search(compact(q)):
            return None
        return BLOCK
    if kind == "calendar" and CHANGE.search(q):
        # Only the existing voice skill can prepare an edit, with a spoken confirmation.
        try:
            answer = rpc("outlook", q)
        except (ValueError, KeyError, OSError, TypeError):
            return "日历服务暂时无法连接，没有修改日程。"
        if not answer or "尚未授权" not in answer:
            return answer or "请说清楚要创建或修改的日程。"
        # Avoid passing a proposed event's title to the background service.
        q = "日历尚未授权，未创建或修改日程"
    try:
        code = request(q)
        if kind == "progress":
            return STAGES.get(code, "暂时无法确认任务状态。")
        return {"ok": ACK, "busy": "任务较多，请稍后再试。",
                "duplicate": "刚才已经收到相同任务，请在手机上查看通知。",
                "blocked": BLOCK}.get(code, "未确认下发成功，请先查询任务进度。")
    except (OSError, ValueError, KeyError, TypeError):
        return "暂时无法确认任务是否下发，请稍后查询任务进度。"
