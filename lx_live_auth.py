"""Exchange WebRTC offers in the existing Hermes profile. No tokens leave this process."""
import json
import logging
from pathlib import Path
import pwd
import socket
import struct
import sys

ADDRESS = Path("/run/lx06-live/offer.sock")
LIMIT = 65536
INSTRUCTIONS = (
    "这是家庭音箱的实时通话。始终使用自然、简短的普通话，等用户开口，不必主动问候。"
    "你只能将用户当下提出的问题委托给受限的音箱助手，不能直接执行任何动作。"
    "每个请求只委托一次，收到结果后直接按原意播报，不要复述内部提示。"
    "不得声称有命令行、文件、邮件发送、门锁、电源或服务器修改权限。"
    "用户插话时立即停下。说结束实时对话、退出实时对话或退下时保持安静，让音箱播放结束音。"
)


def exchange(offer, live):
    if not isinstance(offer, str) or len(offer) > 48000 or not offer.startswith("v=0"):
        raise ValueError("offer")
    media = [line.split()[0] for line in offer.splitlines() if line.startswith("m=")]
    if sorted(media) != ["m=application", "m=audio"]:
        raise ValueError("media")
    voice = live.voice_section()
    config = voice.get("gpt_live") or {}
    if voice.get("voice_chat_mode") != "gpt-live" or config.get("auth") != "subscription":
        raise PermissionError("subscription required")
    # Pin this call to the selected subscription, even if the config changes
    # mid-offer. This process is single-threaded and contains no other sessions.
    original = live.voice_section
    section = {"voice_chat_mode": "gpt-live", "gpt_live": {
        "auth": "subscription", "voice": config.get("voice", ""), "instructions": INSTRUCTIONS}}
    try:
        live.voice_section = lambda: section
        answer = live.create_webrtc_session(offer, history=None)
    finally:
        live.voice_section = original
    if answer.get("protocol") != "frameless_bidi" or answer.get("auth_fallback"):
        raise ValueError("unexpected protocol")
    return {"sdp": answer["transport"]["sdp"]}


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(Path.home()/".hermes/hermes-agent"))
    from speech.voice import live
    with socket.socket(socket.AF_UNIX) as server:
        ADDRESS.unlink(missing_ok=True)
        server.bind(str(ADDRESS))
        ADDRESS.chmod(0o666)
        server.listen(2)
        print("live-broker-ready", flush=True)
        while True:
            conn, _ = server.accept()
            with conn:
                try:
                    _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    if pwd.getpwuid(uid).pw_name != "lx06trial":
                        continue
                    conn.settimeout(4)
                    with conn.makefile("rb") as stream:
                        request = json.loads(stream.readline(LIMIT))
                    data = exchange(request["sdp"], live)
                    conn.sendall(json.dumps(data).encode()+b"\n")
                    print("live-offer-ok",flush=True)
                except Exception as exc:
                    print("live-offer-failed", type(exc).__name__,flush=True)


if __name__=="__main__":
    main()
