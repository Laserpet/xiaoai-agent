"""LX06 SSH text bridge for Windows or Linux. No audio capture or inbound ports."""
import argparse
import collections
import getpass
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = Path(__file__).resolve().parent
CREDENTIALS = os.environ.get("CREDENTIALS_DIRECTORY")
KEY = Path(CREDENTIALS) / "speaker.key" if CREDENTIALS else Path(os.environ.get("LX06_SSH_KEY", Path.home() / ".ssh" / "lx06"))
HOSTS = Path(os.environ.get("LX06_KNOWN_HOSTS", "/etc/lx06-bridge/known_hosts"))
HOST = os.environ.get("LX06_HOST", "speaker.invalid")
PROVIDERS = {
    "go": ("https://opencode.ai/inference/go/openai/v1/chat/completions", "deepseek-v4.1-flash-fast", "OPENCODE_GO_API_KEY"),
    "openai": ("https://api.openai.com/v1/chat/completions", "gpt-5.4-mini", "OPENAI_API_KEY"),
    "deepseek": ("https://api.deepseek.com/chat/completions", "deepseek-flash", "DEEPSEEK_API_KEY"),
}
SYSTEM = ("你是家用音箱的中文问答助手。请像说话一样，用一到三句简短中文直接回答，"
          "最多一百二十个汉字，不要使用Markdown、网址、表格或表情。你不能操作设备，"
          "不能实时查资料，不知道就直说。")
TEST = "测试连接"
VOICE_SOCKET = "/run/lx06-hermes/voice.sock"
MARK = "LX06_WAKE "
WAKE_HELPER = BASE / "wake-one.sh"
if not WAKE_HELPER.exists():
    WAKE_HELPER = BASE / "kws" / "wake-one.sh"
# A pseudo-terminal gives the on-device tail process a hangup when ssh disconnects.
# Only new final recognition events containing the explicit trigger leave the speaker.
WATCH = r"""f=/tmp/mico_aivs_lab/instruction.log
if test -f "$f"; then first=0; else first=+1; fi
echo LX06_READY
(while sleep 8; do echo LX06_PING || exit; done) &
heartbeat=$!
trap 'kill "$heartbeat" 2>/dev/null' EXIT
tail -n "$first" -F "$f" 2>/dev/null | while IFS= read -r line; do
    case "$line" in
      *RecognizeResult*'"is_final":true'*)
        if [ -s /tmp/lx06-next ]; then
            read -r then_s expected </tmp/lx06-next
            rm -f /tmp/lx06-next
            case "$then_s" in ''|*[!0-9]*) then_s=0;; esac
            age=$(( $(date +%s) - then_s ))
            if [ "$age" -ge 0 ] && [ "$age" -le 12 ] && [ ! -e /tmp/mipns/mute ]; then
                case "$line" in
                  *'"dialog_id":"'"$expected"'"'*) printf 'LX06_WAKE %s\n' "$line"; continue;;
                esac
            fi
        fi
        case "$line" in
          *大模型*|*模型测试连接*|*赫尔墨斯*|*赫尔莫斯*|*赫尔摩斯*|*赫尔默斯*|*海尔墨斯*|*[Hh][Ee][Rr][Mm][Ee][Ss]*|*请问爱马仕*) printf '%s\n' "$line";;
        esac;;
    esac
done"""
SPEAK = 'ubus -t 15 -S call mibrain text_to_speech "$(cat)"'
PAUSE = """ubus -t 2 -S call mediaplayer player_play_operation '{"action":"pause","media":"common"}'"""


def ssh(command, stream=False):
    return ["ssh", "-tt" if stream else "-T", "-F", os.devnull, "-i", str(KEY),
            "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "LogLevel=ERROR",
            "-o", "StrictHostKeyChecking=yes", "-o", f'UserKnownHostsFile="{HOSTS.as_posix()}"',
            "-o", "PubkeyAcceptedAlgorithms=+ssh-rsa", "-o", "HostKeyAlgorithms=+ssh-rsa",
            "-o", "ConnectTimeout=6", "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=2",
            f"root@{HOST}", command]


def safe_env():
    return {k: v for k, v in os.environ.items() if k not in {p[2] for p in PROVIDERS.values()}}


def say(text, interrupt=False):
    clean = re.sub(r"[\x00-\x1f\x7f]+", " ", text).strip()[:240]
    if not clean:
        raise ValueError("空回复")
    content = json.dumps({"text": clean, "play": 1}, ensure_ascii=False).encode()
    # No model output or ASR content is ever parsed as a shell command.
    command = (PAUSE + " </dev/null >/dev/null; sleep 0.18; " if interrupt else "") + SPEAK
    r = subprocess.run(ssh(command), input=content, capture_output=True, timeout=24, check=True, env=safe_env())
    if json.loads(r.stdout).get("code") != 0:
        raise RuntimeError("小爱播报接口未确认")


def route(line):
    try:
        if isinstance(line, bytes):
            line = line.decode()
        woken = line.startswith(MARK)
        line = line.removeprefix(MARK)
        obj = json.loads(line)
        h, p = obj["header"], obj["payload"]
        if (h["namespace"], h["name"]) != ("SpeechRecognizer", "RecognizeResult") or p["is_final"] is not True:
            return
        value = p["results"][0]["text"].strip()
        ident = h.get("dialog_id") or h["id"]
        if not ident or not isinstance(ident, str) or not value or len(value) > 512:
            return
        prefix = re.match(r"^(?:(?:请问|问|请教)?[\s，,]*(?:赫尔[墨莫摩默]斯|海尔墨斯|hermes)|请问爱马仕)[\s，。,.、？！!?：:]*",value,re.I)
        if prefix:
            return ident, value[prefix.end():].strip(), "hermes"
        if woken:
            return ident, value, "local"
        compact = re.sub(r"[\s，。,.、？！!?：:]", "", value)
        if compact in ("模型测试连接", "大模型测试连接", "请问大模型测试连接", "问大模型测试连接"):
            return ident, TEST, "direct"
        match = re.fullmatch(r"(?:请问|问|请教)?大模型[\s，。,.、？！!?：:]*(.+)", value)
        if match and (q := match[1].strip()) and re.search(r"\w", q):
            return ident, q, "direct"
    except (TypeError, KeyError, IndexError, AttributeError, ValueError):
        return


def parse(line):
    item = route(line)
    return item[:2] if item else None


def hermes(question):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(72)
        client.connect(VOICE_SOCKET)
        client.sendall(json.dumps({"question":question}, ensure_ascii=False).encode()+b"\n")
        with client.makefile("rb") as f:
            data = json.loads(f.readline(8192))
        if data.get("native_started") is True or data.get("end_conversation") is True:
            return None
        answer = data["answer"]
        if not isinstance(answer,str) or not answer.strip():
            raise ValueError("empty")
        return answer


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def ask(provider, key, question):
    url, default, _ = PROVIDERS[provider]
    model = os.environ.get("LX06_MODEL") or default
    body = {"model": model, "messages": [
        {"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]}
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
               "User-Agent": "XiaoAi-LX06-Voice/1.0"}
    if provider == "go":
        # Single-turn voice questions are independent conversations.
        headers["x-opencode-session"] = "ses_" + uuid.uuid4().hex
        body.update(max_tokens=360, thinking={"type": "disabled"})
    elif provider == "openai":
        body.update(max_completion_tokens=360, store=False, reasoning_effort="none")
    else:
        body.update(max_tokens=360, thinking={"type": "disabled"})
    request = urllib.request.Request(url, json.dumps(body, ensure_ascii=False).encode(), headers=headers)
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=25) as response:
        reply = json.load(response)["choices"][0]["message"]["content"]
    if not isinstance(reply, str) or not reply.strip():
        raise ValueError("模型没有返回文本")
    return reply.strip()


def events():
    # Keep stdin open. With a PTY, /dev/null immediately ends a Linux OpenSSH session.
    child = subprocess.Popen(ssh(WATCH, stream=True), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             env=safe_env())
    try:
        for raw in child.stdout:
            if raw.strip() == b"LX06_READY":
                print("已连接。试说「小爱同学，请问大模型，测试连接」。", flush=True)
                continue
            if raw.strip() != b"LX06_PING" and (item := route(raw)):
                yield item
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)
        child.stdin.close()
        child.stdout.close()


def serve(provider, key):
    recent = collections.deque(maxlen=64)
    calls = collections.deque()
    while True:
        for ident, question, target in events():
            if ident in recent:
                continue
            recent.append(ident)
            now = time.monotonic()
            while calls and calls[0] < now - 60:
                calls.popleft()
            if len(calls) >= 6:
                continue
            calls.append(now)
            # For a dedicated wake, lxguard waits for the matching native FIFO.
            # A blind pause here could race the opening of that FIFO.
            if target != "local":
                try:
                    subprocess.run(ssh(PAUSE), stdin=subprocess.DEVNULL, capture_output=True,
                                   timeout=4, env=safe_env(), check=True)
                except (OSError, subprocess.SubprocessError):
                    print("未确认原生播报暂停", flush=True)
            kind = "test" if question == TEST else provider
            if target in ("hermes", "local") and provider != "test":
                kind = "hermes"
                if not question:
                    try:
                        say("请讲。",interrupt=True)
                        time.sleep(0.35)
                        request = WAKE_HELPER.read_text(encoding="utf-8") + "\nask_once"
                        subprocess.run(ssh(request),stdin=subprocess.DEVNULL,capture_output=True,
                                       timeout=12,env=safe_env(),check=True)
                        print("Hermes waiting for one question", flush=True)
                        continue
                    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
                        print("Second wake not confirmed",flush=True)
                        pass
                    answer = "请把问题和助手名字连在一起说。"
                else:
                    try:
                        answer = hermes(question)
                        if answer is None:
                            print("native voice handoff",flush=True)
                            continue
                        print(f"model=hermes trigger={target} ok elapsed={time.monotonic()-now:.2f}s", flush=True)
                    except (OSError,KeyError,ValueError,TypeError,AttributeError) as err:
                        kind = "error"
                        print("Hermes unavailable",type(err).__name__,flush=True)
                        answer = "暂时联系不上音箱助手，请稍后再试。"
            elif question == TEST:
                answer = "语音连接正常。" + ("当前是本地测试模式。" if provider == "test" else "可以向大模型提问了。")
            elif provider == "test":
                answer = "已收到问题。当前是本地测试模式，还没有接入大模型。"
            else:
                try:
                    answer = ask(provider, key, question)
                    print(f"model={provider} ok elapsed={time.monotonic()-now:.2f}s", flush=True)
                except (OSError, KeyError, ValueError, IndexError, TypeError) as err:
                    kind = "error"
                    print("模型请求未成功", getattr(err, "code", type(err).__name__), flush=True)
                    answer = "暂时没能联系上大模型，请检查网络和接口设置。"
            try:
                say(answer, interrupt=True)
                print(f"tts={kind} ok", flush=True)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                print("未确认播报，请检查音箱。", flush=True)
        print("连接中断，5 秒后重试。", flush=True)
        time.sleep(5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("provider", choices=("test", *PROVIDERS))
    parser.add_argument("--check", action="store_true", help="只验证连接和模型请求，不出声")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", HOST) or HOST=="speaker.invalid":
        raise SystemExit("请将 LX06_HOST 设置为音箱的 IPv4 地址或主机名。")
    if not KEY.is_file() or not HOSTS.is_file():
        raise SystemExit("找不到音箱专用 SSH 密钥或已验证的主机记录。")
    status = subprocess.run(ssh("grep -q LX06 /usr/share/mico/version && ubus list mibrain"),
                            capture_output=True, timeout=12, env=safe_env())
    if status.returncode or status.stdout.strip() != b"mibrain":
        raise SystemExit("未确认 LX06 连接和语音服务。")
    key = ""
    if args.provider in PROVIDERS:
        var = PROVIDERS[args.provider][2]
        key = os.environ.get(var, "").strip()
        if not key and args.provider == "go" and CREDENTIALS:
            key = (Path(CREDENTIALS) / "go.key").read_text(encoding="utf-8").strip()
        if not key and args.provider == "go" and not CREDENTIALS:
            auth = Path.home() / ".local/share/opencode/auth.json"
            if auth.is_file():
                key = json.loads(auth.read_text(encoding="utf-8")).get("opencode-go", {}).get("key", "").strip()
        if not key and sys.stdin.isatty():
            key = getpass.getpass(f"输入 {var}（隐藏输入，仅本次进程使用）：").strip()
        if not key:
            raise SystemExit(f"缺少 {var}")
        if args.check:
            try:
                ask(args.provider, key, "请只回答两个字：正常")
            except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                raise SystemExit(f"模型测试失败 {getattr(exc, 'code', type(exc).__name__)}，请检查密钥、额度和网络。") from None
            print("模型请求成功。", flush=True)
    print("音箱密钥登录与语音服务正常。", flush=True)
    if not args.check:
        serve(args.provider, key)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
