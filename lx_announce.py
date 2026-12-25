"""One-way local speech channel for the personal Hermes account."""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import os
import json
import re
import socket
import struct
import sys
import time

SOCKET="/run/lx06-announce/say.sock"
UNSAFE=re.compile(r"小爱同学|小爱同鞋|赫尔[默墨摩莫]斯|hermes|密码|口令|验证码|密钥|token|令牌|私钥|身份证|https?://|[\x00-\x1f\x7f]|[A-Za-z0-9_+/=-]{24}|\d{7,}",re.I)


class Channel:
    def __init__(self,say):
        self.say=say
        self.last=None

    def request(self,req,hour,now):
        if not isinstance(req,dict) or set(req)!={"action","text"}:return "invalid"
        text=req["text"]
        if not isinstance(text,str) or not 0<len(text.strip())<=220 or UNSAFE.search(text):return "invalid"
        quiet=hour>=22 or hour<8
        if req["action"]=="check":return "checked_quiet" if quiet else "checked"
        if req["action"]!="say":return "invalid"
        if quiet:return "quiet"
        if self.last is not None and now-self.last<60:return "busy"
        self.last=now
        self.say(text.strip(),interrupt=False)
        return "accepted"


def main():
    import pwd
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from bridge import say
    user=pwd.getpwnam(os.environ["LX06_OWNER"]).pw_uid
    channel=Channel(say)
    zone=ZoneInfo("Asia/Shanghai")
    with socket.socket(socket.AF_UNIX) as s:
        path=Path(SOCKET)
        path.unlink(missing_ok=True)
        s.bind(SOCKET)
        path.chmod(0o666)
        s.listen(2)
        while True:
            conn,_=s.accept()
            with conn:
                try:
                    _,uid,_=struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                    if uid!=user:continue
                    conn.settimeout(3)
                    with conn.makefile("rb") as f:
                        req=json.loads(f.readline(2048))
                    result=channel.request(req,datetime.now(zone).hour,time.monotonic())
                    conn.sendall((result+"\n").encode())
                    print("announce",result,flush=True)
                except Exception as e:
                    print("announce failure",type(e).__name__,flush=True)


if __name__=="__main__":
    main()
