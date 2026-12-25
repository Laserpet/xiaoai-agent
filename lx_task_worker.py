"""Accept tasks only from the voice service. Never listen for commands on ntfy."""
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import threading
import urllib.request

ROOT = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from lx_profile import EXCLUDE
from lx_skills import NoRedirect, rpc
from lx_status import status_answer
from lx_task_queue import TaskQueue
from lx_tasks import SOCKET, classify

STATE = Path("/var/lib/lx06-tasks")
PYTHON = "/opt/lx06-runtime/python/bin/python3"


def publisher(topic):
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", topic):
        raise ValueError("unexpected ntfy topic format")
    opener = urllib.request.build_opener(NoRedirect())

    def publish(ident, message):
        body = json.dumps({"topic": topic, "title": "Hermes · 音箱任务 " + ident[:6],
                           "message": message[:900], "priority": 3}, ensure_ascii=False).encode()
        req = urllib.request.Request("https://ntfy.sh/", data=body,
                headers={"Content-Type": "application/json", "User-Agent": "LX06-Tasks/1"})
        with opener.open(req, timeout=10) as response:
            data = json.loads(response.read(16384))
            if (response.status != 200 or data.get("event") != "message" or not data.get("id")
                    or data.get("topic") != topic):
                raise ValueError("unconfirmed delivery")
    return publish


def compose(question):
    # Fixed executable, fixed script. No task text on the command line or in logs.
    result = subprocess.run([PYTHON, "-I", "-B", str(ROOT/"lx_task_writer.py")],
            input=question, capture_output=True, encoding="utf-8", timeout=80, check=True)
    answer = " ".join(json.loads(result.stdout).split())
    if not answer:
        raise ValueError("empty response")
    if EXCLUDE.search(answer) or re.search(r"已(?:经)?(?:创建日程|发送|提交|修改|重启|下单|安排|预订|删除|执行)", answer):
        return "结果可能包含敏感信息或未经确认的操作，未推送正文。"
    return "Hermes 草稿\n" + answer[:800]


def execute(q):
    kind = classify(q)
    if kind == "status":
        # Only the fixed, local report may go to ntfy. No model sees the snapshot.
        return "服务检查\n" + (status_answer(q) or "本次无法确认状态。")
    if kind == "calendar":
        # SO_PEERCRED restricts this user to Outlook.summary, even for a forged request.
        if q == "日历尚未授权，未创建或修改日程":
            return "Outlook 尚未授权，没有创建或修改日程。"
        result = rpc("outlook", q)
        if not result or len(result)>100 or not re.fullmatch(
            r"(?:\d{2}月\d{2}日共\d+项日程，详情请在日历中查看。|Outlook 尚未授权，无法查询或更改日程。"
            r"|暂时只支持按天查询，请说出具体哪一天。|日历查询未成功，请在手机上核对。"
            r"|后台不能更改日程，请通过音箱复述确认。)", result):
            return "未获得可发送的日历摘要，请在手机上核对。"
        return result
    if kind == "compose":
        return compose(q)
    raise ValueError("blocked")


def accept_request(queue, request):
    q = request.get("question")
    if not isinstance(q, str) or not 0 < len(q) <= 512:
        return "blocked"
    kind = classify(q)
    if kind == "progress":
        return queue.latest()
    if kind in ("status", "calendar", "compose"):
        return queue.add(q)
    return "blocked"


def work(queue, publish, event):
    try:
        while True:
            if not queue.step(execute, publish):
                event.wait(2)
                event.clear()
    except Exception as err:
        print("task queue unavailable", type(err).__name__, flush=True)
        os._exit(1)  # systemd reopens the durable queue


def main():
    import pwd
    cred = Path(os.environ["CREDENTIALS_DIRECTORY"])
    publish = publisher((cred/"ntfy.topic").read_text().strip())
    queue = TaskQueue(STATE/"queue.sqlite", (cred/"tasks.key").read_bytes().strip())
    event = threading.Event()
    with socket.socket(socket.AF_UNIX) as sock:
        path = Path(SOCKET)
        path.unlink(missing_ok=True)
        sock.bind(SOCKET)
        path.chmod(0o666)
        sock.listen(4)
        threading.Thread(target=work, args=(queue, publish, event), daemon=True).start()
        print("task service ready", flush=True)
        while True:
            conn, _ = sock.accept()
            with conn:
                try:
                    _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    if uid and pwd.getpwuid(uid).pw_name != "lx06hermes":
                        continue
                    conn.settimeout(2)
                    with conn.makefile("rb") as source:
                        request = json.loads(source.readline(4096))
                    status = accept_request(queue, request)
                    if status == "ok":
                        event.set()
                    conn.sendall(json.dumps({"status": status}).encode()+b"\n")
                except Exception as err:
                    print("task request failed", type(err).__name__, flush=True)


if __name__ == "__main__":
    main()
