"""Personal Outlook voice skill. Pending actions exist only in RAM for 90 s."""
from datetime import datetime, timedelta, timezone
import json
import re
import time
import urllib.error
from urllib.parse import quote, urlencode
from urllib.request import Request
import uuid
from lx_skills import HTTP
from ms_login import access, SignInRequired

CN=timezone(timedelta(hours=8))
GRAPH="https://graph.microsoft.com/v1.0/me"
PENDING="个人 Outlook 尚未授权，请先在服务器上完成微软登录。"
DAY=r"今天|明天|后天|今天早上|昨天|今日|明日|后日|(?:本|下|这)?(?:周|星期)[一二三四五六日天1-7]|\d{1,2}月\d{1,2}[日号]"
NUM=r"(?:[0-9]{1,2}|[零一二三四五六七八九十两]{1,3})"
CLOCK=rf"(凌晨|清晨|早上|上午|中午|下午|晚上|晚间)?({NUM})(?:点钟?|时|[:：])(?:(半|一刻|三刻|{NUM})分?)?"
CREATE="新建|新增|添加|创建|加个|增加"
MOVE="改到|改成|移到|调整到|改为|推迟|延后|提前"
CONFIRMS={"确认新建日程":"create","确认创建日程":"create","确认修改日程":"move","确认改期":"move"}


class Clarify(Exception):
    pass


def integer(s):
    if s.isdigit():return int(s)
    s=s.replace("两","二")
    d="零一二三四五六七八九".index
    if re.fullmatch("[一二三四五]?十[一二三四五六七八九]?",s):
        a,b=s.split("十")
        return 10*(d(a) if a else 1)+(d(b) if b else 0)
    if len(s)==1 and s!="十":return d(s)
    if len(s)==2 and s[0]=="零":return d(s[1])
    raise Clarify("请说清时间。")


def day(s,now,required=False):
    base=now.replace(hour=0,minute=0,second=0,microsecond=0)
    m=re.search(DAY,s)
    if not m:
        if required:raise Clarify("请明确说出日期，例如明天。")
        return base
    val=m[0]
    if "月" in val:
        month,n=map(int,re.findall(r'\d+',val))
        try:return base.replace(month=month,day=n)
        except ValueError:raise Clarify("日期不正确，请重说。")
    if "周" in val or "星期" in val:
        target=int(val[-1])-1 if val[-1].isdigit() else "一二三四五六日".index(val[-1].replace("天","日"))
        offset=target-base.weekday()
        if val.startswith("下"):offset+=7
        elif offset<0 and not val.startswith(("这","本")):offset+=7
        return base+timedelta(days=offset)
    return base+timedelta(days={"明":1,"后":2,"昨":-1}.get(val[0],0))


def clock(s,date):
    m=re.fullmatch(CLOCK,s)
    if not m:raise Clarify("请明确说几点，例如下午三点。")
    period,hour,minute=m.groups()
    h=integer(hour)
    mins={None:0,"半":30,"一刻":15,"三刻":45}
    mm=mins[minute] if minute in mins else integer(minute)
    if not period and 0<h<12:
        raise Clarify("请说明上午或下午。")
    if period and h>12:raise Clarify("请重新确认时间。")
    if period in ("下午","晚上","晚间") and 1<=h<12:h+=12
    if period=="中午" and h<5:h+=12
    if period in ("凌晨","早上","上午") and h==12:h=0
    if h>=24 or mm>=60:raise Clarify("时间无效。")
    return date.replace(hour=h,minute=mm)


def stamp(t):
    return t.strftime("%m月%d日%H点%M分").replace("点00分","点")


def encode(t):
    return {"dateTime":t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),"timeZone":"UTC"}


def dt(t):
    if t["timeZone"]!="UTC":raise Clarify("时区无法核实，请在 Outlook 中查看。")
    return datetime.fromisoformat(t["dateTime"]).replace(tzinfo=timezone.utc).astimezone(CN)


def title(event):
    if event.get("sensitivity")!="normal":return "私人安排"
    return re.sub(r"[\x00-\x1f]|https?://\S+"," ",event.get("subject") or "无标题").strip()[:40]


def editable(e):
    return (e.get("sensitivity")=="normal" and e.get("type")=="singleInstance" and
        e.get("isOrganizer") is True and e.get("isAllDay") is False and
        e.get("isOnlineMeeting") is False and e.get("isCancelled") is False and
        e.get("attendees")==[] and not e.get("recurrence") and e.get("changeKey"))


class Graph:
    def __init__(self):
        self.token=access()

    def request(self,path,method="GET",body=None,etag=None):
        headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json",
                 "Prefer":'outlook.timezone="UTC"', "User-Agent":"LX06-Outlook/1"}
        if etag:headers["If-Match"]=etag
        req=Request(GRAPH+path,method=method,headers=headers,
                    data=json.dumps(body).encode() if body is not None else None)
        with HTTP.open(req,timeout=7) as resp:
            return json.loads(resp.read(1024*1024))

    def unread(self):
        return int(self.request("/mailFolders/inbox?$select=unreadItemCount")["unreadItemCount"])

    def calendar(self,date):
        params={"startDateTime":date.isoformat(),"endDateTime":(date+timedelta(days=1)).isoformat(),
                "$top":60,"$select":"id,subject,start,end,isAllDay,sensitivity,isCancelled","$orderby":"start/dateTime"}
        result=self.request("/calendarView?"+urlencode(params))
        if "@odata.nextLink" in result:raise Clarify("这一天日程过多，请在 Outlook 里查看。")
        return [e for e in result["value"] if e.get("isCancelled") is False]

    def event(self,ident):
        return self.request("/events/"+quote(ident,safe="")+"?$select=id,subject,start,end,type,isAllDay,sensitivity,isOrganizer,isOnlineMeeting,isCancelled,attendees,recurrence,changeKey")

    def create(self,plan):
        data={"subject":plan["subject"],"transactionId":plan["tx"],
              "start":encode(plan["start"]),"end":encode(plan["end"]),"attendees":[],"isOnlineMeeting":False}
        return self.request("/events","POST",data)

    def move(self,plan):
        event=self.event(plan["id"])
        if not editable(event) or event["changeKey"]!=plan["version"] or not event.get("@odata.etag"):
            raise Clarify("日程发生变动或不可编辑，已取消。")
        patch={"start":encode(plan["start"]),"end":encode(plan["end"])}
        return self.request("/events/"+quote(event["id"],safe=""),"PATCH",patch,event["@odata.etag"])


class Outlook:
    def __init__(self,factory=Graph):
        self.factory=factory
        self.pending=None

    def summary(self,text):
        """Restricted background reader. Never touch the interactive confirmation slot."""
        try:
            api=self.factory()
            q=re.sub(r"[\s，。,.！!？?、]","",text)
            if re.search(CREATE+"|"+MOVE+"|确认|修改|删除|取消|设定|提醒我|改期|加到|安排一下|设置",q):
                return "后台不能更改日程，请通过音箱复述确认。"
            if re.search("周末|本周$|整周|一周|最近|未来|礼拜|大后天|本月|下个月|明年|下周(?![一二三四五六日天1-7])",q) or len(re.findall(DAY,q))>1:
                return "暂时只支持按天查询，请说出具体哪一天。"
            date=day(q,datetime.now(CN))
            events=api.calendar(date)
            return date.strftime("%m月%d日")+f"共{len(events)}项日程，详情请在日历中查看。"
        except SignInRequired:
            return "Outlook 尚未授权，无法查询或更改日程。"
        except (Clarify,ValueError,OSError):
            return "日历查询未成功，请在手机上核对。"

    def answer(self,text):
        try:return self.handle(text)
        except SignInRequired:return PENDING
        except Clarify as exc:return str(exc)
        except urllib.error.HTTPError as exc:
            if exc.code in (401,403):return "微软授权失效或权限不足，请重新授权。"
            if exc.code in (409,412):return "日程已变化，请重新查询。"
            return "微软服务未能确认操作，请在 Outlook 中核对。"

    def handle(self,text):
        q=re.sub(r"[\s，。,.！!？?、]","",text)
        q=re.sub(r"^(?:请问|帮我|请|麻烦|给我|帮忙|请你|outlook)+","",q,flags=re.I)
        plan,self.pending=self.pending,None
        if q in ("取消操作","取消新建日程","取消修改日程","取消保存"):
            return "已取消待确认操作。"
        if q in CONFIRMS:
            if not plan or plan["kind"]!=CONFIRMS[q] or time.monotonic()>plan["deadline"]:
                return "没有匹配的待确认日程，请重新发起。"
            if plan["start"]<=datetime.now(CN):return "日程已经过时，未操作。"
            api=self.factory()
            result=api.create(plan) if plan["kind"]=="create" else api.move(plan)
            if result.get("id") and dt(result["start"])==plan["start"] and dt(result["end"])==plan["end"]:
                return "已"+("创建" if plan["kind"]=="create" else "修改")+"个人日程。"
            return "收到微软回复，但时间尚未确认，请在日历中核对。"
        if re.search("不要|不用|不能|别|取消|移除|删|邀请|转发|回复|发送|发邮件|写邮件|草稿|发信|共享|参会|每周|每天|重复|周期",q):
            return "没有执行。音箱只支持日程查询、单次个人日程增改和未读邮件计数。"
        if re.search("邮箱|邮件|收件箱|未读信",q):
            if not re.search("多少|几封|未读|数量|几条",q):
                return "音箱仅能查询收件箱的未读邮件数量。"
            return f"收件箱有{self.factory().unread()}封未读邮件。"
        now=datetime.now(CN)
        if not re.search(r"日历|日程|会议|行程|安排",q):return None
        if re.search(r"下周末|周末|上周|大后天|下个月|明年|本月|今天和|下礼拜|礼拜|星期几|最近|这周$|下周$|本周$|未来|一周|周一到",q):
            return "请一次指定一天，例如明天的日程。"
        if re.search(CREATE,q):
            m=re.fullmatch(rf"(?:{CREATE})(?:一条|一个|个)?(?:日程|安排|行程)(?:叫|为)?({DAY})({CLOCK_NC})(?:到({CLOCK_NC}))?(?:提醒我|去|叫做|叫|是|为|[:：])?(.+)",q)
            if not m:
                m=re.fullmatch(rf"({DAY})({CLOCK_NC})(?:到({CLOCK_NC}))?(?:{CREATE})(?:一个|个|一条)?(?:日程|安排|行程)(.+)",q)
            if not m:raise Clarify("请说，新建日程，明天下午三点看牙。默认半小时。")
            d,start,end,subject=m.groups()
            if not 1<=len(subject)<=35 or re.search(r"确认|https?|@|密码|验证码|电源|[<>]|\d{7,}|^(到|点|分|半)",subject):
                raise Clarify("请用简短的个人日程名称。")
            start=clock(start,day(d,now,True))
            if end:
                if not re.search("午|晚|早|凌晨|清晨",end) and start.hour>=12 and integer(re.match(NUM,end)[0])<12:
                    end="下午"+end
                end=clock(end,start)
            else:end=start+timedelta(minutes=30)
            self.factory()  # verify authorization before asking for confirmation
            plan=dict(kind="create",subject=subject,start=start,end=end,tx=str(uuid.uuid4()))
            action="新建"
        elif re.search(MOVE,q):
            m=re.fullmatch(rf"(?:把|将)?({DAY})(?:的)?(?:日程|行程|安排)?(.+?)(?:的)?(?:日程|行程|安排)?({MOVE})(.+)",q)
            if not m:raise Clarify("请说，把明天的看牙日程推迟一小时。")
            d,subject,action,delta=m.groups()
            date=day(d,now,True)
            api=self.factory()
            same=[e for e in api.calendar(date) if e.get("sensitivity")=="normal" and (e.get("subject") or "").replace(" ","")==subject]
            if len(same)!=1:raise Clarify("没有唯一匹配的个人日程，未修改。")
            item=api.event(same[0]["id"])
            if not editable(item):raise Clarify("仅能修改本人创建、无参会人的单次普通日程。")
            now_start,now_end=dt(item["start"]),dt(item["end"])
            if action in ("提前","推迟","延后"):
                offset=re.fullmatch(rf"({NUM}|半)(小时|分钟|个小时)",delta)
                if not offset:raise Clarify("请明确说提前或推迟多少分钟。")
                minutes=(.5 if offset[1]=="半" else integer(offset[1]))*(1 if offset[2]=="分钟" else 60)
                if not 1<=minutes<=1440:raise Clarify("请指定一分钟至一天内的改动。")
                start=now_start+timedelta(minutes=minutes*(-1 if action=="提前" else 1))
            else:
                dest=day(delta,now) if re.search(DAY,delta) else date
                start=clock(re.sub(DAY,"",delta,count=1),dest)
            plan=dict(kind="move",subject=subject,start=start,end=start+(now_end-now_start),
                      id=item["id"],version=item["changeKey"])
            action="修改"
        else:
            date=day(q,now)
            events=self.factory().calendar(date)
            if not events:return date.strftime("%m月%d日")+"没有日程。"
            detail="，".join(("全天" if e["isAllDay"] else dt(e["start"]).strftime("%H点%M分"))+title(e) for e in events[:4])
            return date.strftime("%m月%d日")+f"有{len(events)}项安排，"+detail+"。"
        if not now<plan["start"]<plan["end"]<=plan["start"]+timedelta(hours=24):
            raise Clarify("请设置未来的有效起止时间。")
        plan["deadline"]=time.monotonic()+90
        self.pending=plan
        return (f"要{action}个人日程，{plan['subject']}，从{stamp(plan['start'])}到{stamp(plan['end'])}。"
                f"请在九十秒内重新唤醒，说确认{action}日程，或说取消操作。")


CLOCK_NC=CLOCK.replace("(","(?:").replace("(?:?:","(?:")
