"""Read a fixed inventory. The status worker accepts no parameters or speech."""
import json
from pathlib import Path
import re
import socket
import struct
import subprocess

SOCKET="/run/lx06-status/status.sock"
SERVICES={"bridge":"语音桥接","wake":"唤醒","hermes":"音箱助手","home":"家庭设备","outlook":"日历接口",
          "profile":"记忆接口","announce":"播报","status":"状态查询","tasks":"后台任务",
          "voice-trial":"连续对话"}
# Fictional example names. Replace these, the groups and aliases together.
CONTAINERS={"demo_photo":"相册服务","demo_worker":"相册任务","demo_db":"相册数据库",
            "demo_cache":"相册缓存","demo_code":"代码仓库","demo_download":"下载服务","demo_media":"影音服务"}
GROUPS={"相册":("demo_photo","demo_worker","demo_db","demo_cache")}
ALIASES={"相册":"照片服务|相册|相片服务|照片库|相册服务|照片管理",
         "demo_code":"git仓库|git服务|代码仓库|代码托管",
         "demo_download":"下载器|下载服务","demo_media":"影音|媒体库|电影库|影视"}
WRITE=re.compile(r"重启|启动一下|停掉|停止|关掉|关闭|打开|升级|安装|删除|卸载|清理|挂起|暂停|重建|重置|重载|修复|修改|部署|恢复|更新一下|运行命令|查看日志|执行|配置|凭据|密码|密钥|令牌|端口|shell|sudo|restart|reboot|systemctl",re.I)
READ=re.compile(r"状态|正不正常|正常|运行|在跑|还在吗|开着|可用|能用|故障|在线|离线|异常|挂了|挂没|宕机|健康|能访问|连得上|可以访问|出问题|有问题|怎么了|怎么样|情况|还好吗|好着|查一查|查一下|检查|巡检|体检|看看|查查|活着|没起来|哪些服务|多少个?服务|有哪些容器|几个容器|列出|哪些容器|有哪些应用|哪些在|运转|掉线|报错")
SERVICE=re.compile("服务器|homelab|家庭服务|服务状态|docker|多克|容器|个人助手|个人智能体|hermes|赫尔墨斯|小爱音箱|音箱服务|哪些服务|服务.*(?:故障|异常|问题|正常|挂了)")
BAD={"unhealthy","restarting","paused","dead","exited","removing","failed","inactive"}
LABEL={"running":"运行中，未配置健康检查","healthy":"健康检查通过","unhealthy":"健康检查失败",
       "starting":"还在启动","exited":"已退出","paused":"已暂停","created":"未启动","dead":"已停止",
       "removing":"正在移除","restarting":"正在重启","active":"运行正常","inactive":"已停止",
       "failed":"运行失败","activating":"启动中","deactivating":"停止中","unknown":"暂时无法核实"}


def command(*args):
    return subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          encoding="utf-8",timeout=2,check=True).stdout


def unit_states(names,personal=False):
    args=["/usr/bin/systemctl"]+(["--user"] if personal else [])
    output=command(*args,"show","--no-pager","--property=Id,ActiveState,SubState",*names)
    states={}
    for block in output.strip().split("\n\n"):
        fields=dict(s.split("=",1) for s in block.splitlines() if "=" in s)
        key=fields.get("Id")
        status=fields.get("ActiveState")
        if key in names:
            if status=="active" and fields.get("SubState")!="running":status="unknown"
            states[key]=status if status in LABEL else "unknown"
    return {v:states.get(k,"unknown") for k,v in names.items()}


def docker_states():
    rows=command("/usr/bin/docker","ps","-a","--format","{{.Names}}|{{.State}}|{{.Status}}")
    result={}
    for row in rows.splitlines():
        name,state,status=row.split("|",2)
        if name not in CONTAINERS:continue
        check=re.search(r"\((?:health:\s*)?(healthy|unhealthy|starting)\)",status)
        if state=="running" and check:state=check[1]
        result[name]=state if state in LABEL else "unknown"
    return result


def snapshot():
    out={}
    for name,fn in (("docker",docker_states),("voice",lambda:unit_states({"lx06-"+k+".service":k for k in SERVICES})),
                    ("agent",lambda:unit_states({"hermes-gateway.service":"gateway"},True))):
        try:out[name]=fn()
        except (OSError,ValueError,subprocess.SubprocessError):out[name]=None
    return out


def fetch_status():
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(8)
        s.connect(SOCKET)
        with s.makefile("rb") as f:return json.loads(f.readline(8192))


def compact(q):
    return re.sub(r"[\s，,。、.？！!?_\-]","",q.lower())


def target(q):
    if re.search("音箱|小爱|唤醒|语音桥接",q):
        if re.search("唤醒",q):return "wake"
        return "voice"
    if re.search("个人助手|个人智能体|赫尔墨斯|hermes",q):return "agent"
    for name in sorted(CONTAINERS,key=len,reverse=True):
        if name not in GROUPS.get("相册",()) and (compact(name) in q or CONTAINERS[name] in q):return name
    for name,regex in ALIASES.items():
        if re.search(regex,q):return name
    return "docker" if re.search("docker|多克|容器",q) else "all"


def report(q,s):
    what=target(q)
    d,v,a=s.get("docker"),s.get("voice"),s.get("agent")
    def describe(k):
        if d is None:return "Docker 状态读取失败。"
        if k not in d:return CONTAINERS[k]+"没有出现在已登记的容器中。"
        return CONTAINERS[k]+LABEL[d[k]]+"。"
    if what in CONTAINERS:return describe(what)
    if what in GROUPS:
        keys=GROUPS[what]
        if d is None:return "无法读取 Docker 状态。"
        if all(d.get(k)=="healthy" for k in keys):return what+f"的{len(keys)}个容器健康检查都通过了。"
        return "".join(describe(k) for k in keys)
    if what=="wake":return "唤醒进程"+LABEL[(v or {}).get("wake","unknown")]+"。"
    agent="个人助手网关"+LABEL[(a or {}).get("gateway","unknown")]+"。"
    if what=="agent":return agent
    if v is None:voice="无法确认音箱服务状态。"
    else:
        issues=[SERVICES[k]+LABEL[v.get(k,"unknown")] for k in SERVICES if v.get(k)!="active"]
        voice=("音箱服务中，"+"，".join(issues)+"。" if issues else f"音箱的{len(SERVICES)}项服务进程都在运行。")
    if what=="voice":return voice
    if d is None:docker="未能读取容器状态。"
    elif not d:docker="没查到已登记的容器。"
    elif re.search("列出|有哪些|都有什么",q) and not re.search("故障|异常|不正常|问题|挂了",q):
        docker="当前已登记的容器有"+"、".join(CONTAINERS[k] for k in d)+"。"
    else:
        bad=[CONTAINERS[k]+LABEL[x] for k,x in d.items() if x not in ("healthy","running")]
        healthy=sum(x=="healthy" for x in d.values())
        plain=sum(x=="running" for x in d.values())
        docker=f"已查到{len(d)}个容器，{healthy}个健康检查通过。"
        if plain:docker+=f"{plain}个在运行但没有健康检查。"
        if bad:docker+="，".join(bad[:5])+"。"
        missing=len(CONTAINERS)-len(d)
        if missing:docker+=f"另有{missing}个登记项未找到。"
    if what=="docker":return docker
    return docker+agent+voice


def status_query(question):
    q=compact(question)
    what=target(q)
    if not SERVICE.search(q) and what=="all":return False
    if not READ.search(q) or WRITE.search(q):return False
    return not re.search("原理|怎么搭|如何搭|部署教程|以前|之前聊|记得|提醒我|定时|每天|帮我记",q)


def status_answer(question):
    if not status_query(question):return None
    q=compact(question)
    what=target(q)
    if what=="all" and not re.search("服务器|homelab|家庭服务|哪些服务|服务.*(?:故障|异常|问题|正常|挂了)",q):
        return "没有识别到具体的服务名。可以问服务器上哪些服务异常。"
    try:return report(q,fetch_status())
    except (KeyError,TypeError,ValueError,OSError):return "暂时读不到本机服务状态，不能断定服务已停止。"


def serve():
    import pwd
    with socket.socket(socket.AF_UNIX) as s:
        path=Path(SOCKET)
        path.unlink(missing_ok=True)
        s.bind(SOCKET)
        path.chmod(0o666)
        s.listen(3)
        while True:
            conn,_=s.accept()
            with conn:
                try:
                    _,uid,_=struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                    if uid and pwd.getpwuid(uid).pw_name not in ("lx06hermes","lx06tasks"):continue
                    conn.settimeout(2)
                    # The caller supplies no text, argument or target.
                    conn.sendall(json.dumps(snapshot()).encode()+b"\n")
                except (KeyError,OSError,ValueError):pass


if __name__=="__main__":
    serve()
