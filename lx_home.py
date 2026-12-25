"""Constrained Home Assistant commands. No arbitrary tools, URLs, services or targets."""
import json
import os
from pathlib import Path
import re
import time
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

from lx_skills import HTTP, DENY

ORIGIN = os.environ.get("LX06_HA_URL","https://ha.example.invalid").rstrip("/")+"/api/"
if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?/api/", ORIGIN):
    raise ValueError("expected HTTPS Home Assistant origin")
# Examples only. Explicitly approve each real light model and spoken name locally.
APPLIANCES = ("example.ceiling", "example.lamp")
TYPES = {"light":{"light"}, "binary_sensor":{"door","window","opening","occupancy","moisture"},
         "sensor":{"temperature","humidity","illuminance","pm25"}}
# Each tuple has only spoken names of the same fixture. No switch or power domain.
ALIASES = {
    "客厅吸顶灯":"客厅灯 客厅顶灯 客厅大灯 客厅主灯 客厅吊灯",
    "书房台灯":"台灯 书桌台灯",
}
ON = "打开|开启|开一下|开亮|开|点亮"
OFF = "关掉|关闭|关一下|关上|关|熄灭"
BR = "调到|调成|设置为|设为|调整到|调至|设成"
UNITS={"temperature":"度","humidity":"%","illuminance":"勒克斯","pm25":"微克每立方米"}
# The template only accesses fixed IDs from the checked local registry. Nothing
# in the transcript is concatenated into the template.
SNAP = r"""
{% set registry = REGISTRY %}
{% for x in registry %}
{% set e=x[0] %}
{% if device_id(e)==x[1] and device_attr(e,'model')==x[2] and
    (e.startswith('light.') or state_attr(e,'device_class')==x[3]) and
    not ((state_attr(e,'friendly_name') or '')~' '~(device_attr(e,'name') or '')~' '~(device_attr(e,'name_by_user') or '')~' '~(area_name(e) or ''))|regex_search('电源|电闸|总闸|空开|断路|保护开关|继电|插座|插排|配电|电表|电力|充电|电量|电池|指示灯|breaker|power|plug|relay|outlet|socket',ignorecase=true) %}
{{ [e,states(e),state_attr(e,'brightness') if x[3]=='light' else none]|to_json }}
{% endif %}
{% endfor %}
"""


def post(route, payload, discard=False):
    if route not in ("template","services/light/turn_on","services/light/turn_off"):
        raise ValueError()
    token=(Path(os.environ["CREDENTIALS_DIRECTORY"])/"ha.key").read_text().strip()
    req=urllib.request.Request(ORIGIN+route,json.dumps(payload).encode(),
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json","User-Agent":"LX06-HomeLink/1"})
    with HTTP.open(req,timeout=5) as r:
        if not discard:
            return r.read(64000).decode()


def normalize(q):
    q=re.sub(r"[\s，,。！!？?、：:]", "", q).replace("的","").replace("百分之百","百分之一百")
    q=re.sub(r"^(?:嗯|你好|请问|麻烦你|麻烦|请你|请|帮我|给我|能不能|可以|帮忙|把|将|一下|控制|家里|现在|一下子)+","",q)
    return q.replace("主卧室","主卧").replace("客厅卫生间","客卫").replace("卫生间","客卫").replace("走廊","走道")


def percent(s):
    if s.isdecimal(): return int(s)
    if s in ("一百","百"):return 100
    if not re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九]",s):
        return -1
    digit="零一二三四五六七八九".index
    if "十" not in s:return digit(s)
    a,b=s.split("十")
    return 10*(digit(a) if a else 1)+(digit(b) if b else 0)


def climate(values,registry,month):
    # Compare only ambient readings, never appliance temperatures or the balcony.
    # GB/T 18883-2022, Table 1. Instantaneous samples are for guidance only.
    season = ("冬季",16,24,30,60) if month in (12,1,2) else ("夏季",22,28,40,80) if month in (6,7,8) else None
    samples={"temperature":[],"humidity":[]}
    missing=[]
    for key,(v,_) in values.items():
        room=registry[key]["room"]
        if room=="阳台":continue
        kind=registry[key]["kind"]
        if not re.fullmatch(r"-?\d{1,3}(?:\.\d+)?",v) or (kind=="humidity" and not 0<=float(v)<=100):
            missing.append(key)
        else:samples[kind].append((float(v),room))
    parts=[]
    tips=[]
    for kind,readings in samples.items():
        if not readings:continue
        temp=kind=="temperature"
        label,unit=("温度","度") if temp else ("湿度","%")
        a,b=min(readings)[0],max(readings)[0]
        if a==b:
            fact="、".join(room for _,room in readings)+label+f"{a:g}"+unit
        else:
            low="、".join(room for x,room in readings if x==a)
            high="、".join(room for x,room in readings if x==b)
            fact=f"{label}最低的{low}{a:g}{unit}，最高的{high}{b:g}{unit}"
        if season:
            bottom,top=season[1:3] if temp else season[3:5]
            if a<bottom:tips.append(min(readings)[1]+("偏冷，可适当升温" if temp else "偏干，可适当加湿"))
            if b>top:tips.append(max(readings)[1]+("偏热，可适当降温" if temp else "偏潮，可考虑除湿"))
        parts.append(fact)
    if not parts:return "没有可用的室内读数，暂时无法判断舒适度。"
    intro=""
    if season:
        if tips:intro="。".join(tips[:2])+"。"
        else:intro="已测的室内读数都在"+season[0]+"参考范围内。"
        if len(values)==1:
            a,b=season[1:3] if samples["temperature"] else season[3:5]
            unit="度" if samples["temperature"] else "%"
            intro=(intro if tips else "")+f"{season[0]}参考范围是{a}{unit}到{b}{unit}。"
    elif not missing:
        intro="仅凭这些读数不能确定体感。"
    return intro+"。".join(parts)+"。"+("另有%d项读数不可用。"%len(missing) if missing else "")


class Home:
    def __init__(self, registry=None):
        self.reg=registry if registry is not None else json.loads((Path(os.environ["CREDENTIALS_DIRECTORY"])/"entities.json").read_text(encoding="utf-8"))
        self.alias={}
        for key,r in self.reg.items():
            eid=r['eid']
            domain=eid.split('.')[0]
            if (not re.fullmatch(r'(?:light|sensor|binary_sensor)\.[a-z0-9_]+',eid) or
                r["kind"] not in TYPES.get(domain,()) or re.search(r'power|relay|outlet|switch|indicator|breaker|socket|battery|voltage|plug|energy',eid) or
                not re.fullmatch("[a-f0-9]{32}",r["device"]) or not re.fullmatch(r'[\w@. /+-]{1,72}',r["model"])):
                raise ValueError("prohibited entity")
            if domain=="light":
                if key not in ALIASES or r['model'] not in APPLIANCES:
                    raise ValueError("prohibited fixture")
                for a in [key]+ALIASES[key].split():
                    if a in self.alias and key!=self.alias[a]:raise ValueError("alias collision")
                    self.alias[a]=key
        self.names="|".join(map(re.escape,sorted(self.alias,key=len,reverse=True))) or r"(?!)"

    def read(self,keys):
        data=[[self.reg[k][p] for p in ("eid","device","model","kind")] for k in keys]
        body=post("template",{"template":SNAP.replace("REGISTRY",json.dumps(data))})
        status={}
        for line in body.splitlines():
            if line.strip():
                e,s,b=json.loads(line)
                status[e]=(s,b)
        return {k:status.get(self.reg[k]['eid'],("unavailable",None)) for k in keys}

    def change(self,key,on,brightness=None):
        r=self.reg[key]
        if key not in ALIASES or r["kind"]!="light" or not r["eid"].startswith("light.") or r["model"] not in APPLIANCES:
            return "这项设备不能控制。"
        if brightness is not None:
            if not 1<=brightness<=100:return "请说百分之一到百分之一百的亮度。"
            if not r["dim"]:return "这盏灯只支持开关。"
        goal="on" if on else "off"
        def ok(pair):
            v,b=pair
            return v==goal and (brightness is None or isinstance(b,(int,float)) and abs(b*100/255-brightness)<=2)
        pre=self.read([key])[key]
        if pre[0] not in ("on","off"):
            return key+"当前不可用，未操作。"
        if ok(pre):return key+("亮度已经是百分之"+str(brightness) if brightness else "已经开着" if on else "已经关着")+"。"
        payload={"entity_id":r["eid"]}
        if brightness is not None:payload["brightness_pct"]=brightness
        post("services/light/turn_"+goal,payload,True)
        for delay in (.35,1.0,1.6):
            time.sleep(delay)
            if ok(self.read([key])[key]):
                return key+("已调到百分之"+str(brightness) if brightness else "已打开" if on else "已关闭")+"。"
        return key+"指令已发出，但状态还没有确认。"

    def lights(self,q):
        # Full-match commands keep negatives, compound requests, and queries read-only.
        s=re.sub("(?:一下|吧|好吗|谢谢|好不好)$","",q)
        m=re.fullmatch(f"({ON}|{OFF})(?:一下)?(?:把)?({self.names})",s)
        if m: return self.change(self.alias[m[2]],bool(re.fullmatch(ON,m[1])))
        m=re.fullmatch(f"({self.names})({ON}|{OFF})",s)
        if m: return self.change(self.alias[m[1]],bool(re.fullmatch(ON,m[2])))
        m=re.fullmatch(f"(?:把|将)?({self.names})(?:亮度)?(?:{BR})(?:百分之)?([一二三四五六七八九十百0-9]+)[%％]?",s)
        if m: return self.change(self.alias[m[1]],True,percent(m[2]))
        if re.search("别|不要|禁止|取消|不用|不许|暂时不",s):return "没有操作灯光。"
        if re.search("灯(?:全部|都|全)(?:打开|关掉|关闭|开启|开|关)$",s):
            return "没有执行批量操作。请一次指定一盏灯，例如关掉书房吸顶灯。"
        if re.search("你能把|我说是|我说的是",s) and (hit:=re.search(self.names,s)):
            return "没有操作。请直接说打开或关掉"+self.alias[hit[0]]+"。"
        if re.search("哪些灯|哪盏灯|哪几盏灯|灯光状态|所有灯|全屋灯|还有灯|有灯|全部灯|灯.*(?:哪些|哪几|几盏|是不是都|都关|都开|全关|全开)|几盏灯",s):
            if re.match("关|打开|开|关闭|熄灭|调",s):return "请一次指定一盏灯。"
            keys=[k for k,r in self.reg.items() if r['kind']=='light']
            rooms={self.reg[k]["room"] for k in keys if self.reg[k]["room"] in s.replace("主卧","卧室").replace("玄关","门口")}
            if rooms:keys=[k for k in keys if self.reg[k]["room"] in rooms]
            if not keys:return "未登记匹配的灯光。"
            states=self.read(keys)
            lit=[k for k,(v,b) in states.items() if v=="on"]
            unknown=sum(v not in ("on","off") for v,b in states.values())
            fact="开着的有"+"、".join(lit) if lit else "没有查到开着的灯" if unknown else "查到的灯都关着"
            return fact+("，还有%d项灯光状态未知。"%unknown if unknown else "。")
        hit=re.search(self.names,s)
        if hit and not re.match("关|打开|开|关闭|熄灭|调",s) and not re.search("调到|调成|改成|然后|再把",s):
            key=self.alias[hit[0]]
            state,b=self.read([key])[key]
            tail=("，亮度百分之"+str(round(b*100/255))) if state=="on" and isinstance(b,(int,float)) else ""
            return key+{"on":"开着","off":"关着"}.get(state,"当前状态未知")+tail+"。"
        return "没能唯一匹配灯光指令。请说打开客厅灯，或者把书房台灯调到百分之五十。"

    def sensors(self,q):
        assess=False
        roomq=q.replace("主卧","卧室").replace("玄关","门口")
        rooms=set(r["room"] for r in self.reg.values() if r["room"] in roomq)
        def of(*kinds):
            return [k for k,v in self.reg.items() if v['kind'] in kinds and (not rooms or v['room'] in rooms)]
        if re.search("冰箱|衣柜|抽屉|洗衣机|门窗|门磁|窗户|窗子|哪些门",q):
            picks=of("door","window","opening")
            for word in ("冰箱","衣柜","抽屉","洗衣机","窗户","窗子"):
                if word in q:
                    picks=[k for k in picks if ("窗" if word.startswith("窗") else word) in k]
                    break
        elif re.search("水浸|浸水|漏水|积水",q):picks=of("moisture")
        elif re.search("人|占用",q) and not re.search("温湿|光照|温度|湿度",q):
            zone=re.search("区段([一二三123])",q)
            picks=[k for k in of("occupancy") if "区段"+zone[1].translate(str.maketrans("一二三","123")) in k] if zone else [k for k in of("occupancy") if "区段" not in k]
        elif re.search("光照|照度",q):picks=of("illuminance")
        elif re.search(r"pm2[点.]?5|空气质量|颗粒物",q,re.I):picks=of("pm25")
        elif re.search("温度|温湿度|湿度|室温|几度|多少度",q):
            kinds=("temperature","humidity") if re.search("温湿度|温度.*湿度|湿度.*温度",q) else ("humidity",) if "湿度" in q else ("temperature",)
            equipment=["空调","洗碗机","净水器","净化器"]
            targets=[w for w in equipment if w in q]
            picks=[k for k in of(*kinds) if (any(w in k for w in targets) if targets else not any(w in k for w in equipment))]
            if "室外" in q:picks=[k for k in picks if "室外" in k]
            assess=not targets and "阳台" not in q and re.search("怎么样|如何|舒适|舒服|正常|建议|干燥|潮湿|合适|偏干|对比|最冷|最热|最高|最低",q)
            if assess:picks=[k for k in picks if self.reg[k]["room"]!="阳台"]
        else:return None
        picks=[k for k in picks if k in self.reg]
        if not picks:return "这里没有匹配到已授权的传感器。"
        values=self.read(picks)
        if assess:
            return climate(values,self.reg,datetime.now(ZoneInfo("Asia/Shanghai")).month)
        parts=[]
        for k,(v,_) in values.items():
            t=self.reg[k]["kind"]
            if t in UNITS:
                parts.append(k+(v+UNITS[t] if re.fullmatch(r"-?\d{1,5}(?:\.\d+)?",v) else "未知"))
            elif v not in ("on","off"):parts.append(k.removesuffix("有人")+"状态未知")
            elif t in ("door","window","opening"):parts.append(k+("开着" if v=="on" else "关着"))
            elif t=="occupancy":parts.append(k.removesuffix("有人")+("有人" if v=="on" else "无人"))
            else:parts.append(k.removesuffix("水浸")+("检测到水浸" if v=="on" else "未检测到水浸"))
        return "，".join(parts)+"。"

    def answer(self,text):
        q=normalize(text)
        if DENY.search(q):return "该设备未授权。"
        if re.search("为什么|原因|原理|科普|解释一下",q) and re.search("湿度|温度|温湿度|室温",q):
            if not re.search("传感器|卧室|主卧|次卧|书房|阳台|客厅|家里|我家|现在|当前",text):
                return None
        if "灯" in q and not re.search("光照|照度|有人|温度",q):
            if re.search("灯泡原理|为什么|发明|红绿灯|灯谜|灯塔|灯笼",q):return None
            return self.lights(q)
        return self.sensors(q)
