"""Pass plain text on stdin. No output is played unless --say is explicit."""
import argparse
import json
import socket
import sys

parser=argparse.ArgumentParser()
action=parser.add_mutually_exclusive_group(required=True)
action.add_argument("--check",action="store_true")
action.add_argument("--say",action="store_true")
args=parser.parse_args()
text=sys.stdin.read(1024).strip()
req={"action":"say" if args.say else "check","text":text}
try:
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(30)
        s.connect("/run/lx06-announce/say.sock")
        s.sendall(json.dumps(req,ensure_ascii=False).encode()+b"\n")
        result=s.recv(64).decode().strip()
except OSError:
    result=""
print({"accepted":"音箱已接受播报请求。","checked_quiet":"检查通过。当前为静音时段，未播报。",
       "checked":"检查通过，未播报。","invalid":"文本无效或包含敏感信息，未播报。",
       "busy":"距离上次请求未满一分钟，已跳过。","quiet":"当前为静音时段，已跳过。"
       }.get(result,"未确认播报，请勿自动重复。"))
if result not in ("accepted","checked_quiet","checked"):sys.exit(1)
