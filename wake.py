"""Provision small volatile keyword spotter, then supervise over a pinned SSH session."""
import hashlib
import subprocess
import sys
import signal
import socket
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0,str(BASE))
import bridge

START = """set -eu
umask 077
test -s /data/lx06-wake/voice.bin
test ! -e /tmp/lx06-wake-disable
grep -q LX06 /usr/share/mico/version
test ! -L /tmp/lx06-kws
mkdir -p /tmp/lx06-kws
cd /tmp/lx06-kws
chmod 700 .
cat >@FILE@.new
echo '@DIGEST@  @FILE@.new' | sha256sum -c - >/dev/null
chmod @MODE@ @FILE@.new
mv @FILE@.new @FILE@
"""
STOP = """for p in $(pidof lxwake arraywake); do
 case "$(readlink /proc/$p/exe)" in /tmp/lx06-kws/lxwake|/tmp/lx06-kws/arraywake) kill "$p";; esac
done
rm -f /tmp/lx06-next
"""
RESTORE = STOP + """
if test ! -e /tmp/mipns/mute && grep -q MMAP_INTERLEAVED /proc/asound/card0/pcm3c/sub0/hw_params &&
   test "$(voip_helper -e query)" = idle; then
 /etc/init.d/pns restart >/dev/null 2>&1
fi
"""

VOICE_START = Path("/run/lx06-voice-trial/start.sock")
SINGLE = r"""
cd /tmp/lx06-kws || exit 1
test ! -e /tmp/mipns/mute && test "$(voip_helper -e query)" = idle &&
 ubus -S call microphone status | grep -Fq 'status\":0' || exit 1
timeout -t 3 aplay -q -D notify ./hermes.wav </dev/null || exit 1
ask_once
"""


def handoff():
    # If an active session owns the microphone, another keyword must not open
    # a second recording or start Xiaomi ASR. The socket only exists when idle.
    if VOICE_START.parent.is_dir():
        if not VOICE_START.exists():
            return "busy"
        try:
            with socket.socket(socket.AF_UNIX) as conn:
                conn.settimeout(2)
                conn.connect(str(VOICE_START))
                conn.sendall(b"start\n")
                return "native" if conn.recv(16)==b"ok\n" else "unconfirmed"
        except OSError:
            return "unconfirmed"
    # Preserve the previous single-turn entrance when the optional service is off.
    try:
        command = bridge.WAKE_HELPER.read_text(encoding="utf-8") + "\n" + SINGLE
        subprocess.run(bridge.ssh(command),stdin=subprocess.DEVNULL,capture_output=True,
                       timeout=14,check=True,env=bridge.safe_env())
        return "single"
    except (OSError,subprocess.SubprocessError):
        return "unavailable"


def provision(enroll=False):
    for name in ("lxguard","lxwake","arraywake","hermes.wav","hermes-end.wav"):
        data = (BASE/name).read_bytes()
        template = START
        if enroll:
            template = template.replace("test -s /data/lx06-wake/voice.bin", "grep -Fq 1.94.41 /usr/share/mico/version")
        init = template.replace("@DIGEST@",hashlib.sha256(data).hexdigest()).replace("@FILE@",name)
        init = init.replace("@MODE@", "600" if name.endswith(".wav") else "700")
        subprocess.run(bridge.ssh(init), input=data, timeout=15, check=True)


def main():
    if len(sys.argv)>1:
        if sys.argv[1:] not in (["enroll"],["far"]):
            raise SystemExit("Usage: wake.py [enroll|far]")
        provision(enroll=True)
        script = (BASE/"run-wake.sh").read_text(encoding="utf-8")
        subprocess.run(bridge.ssh("set -- "+sys.argv[1]+"\n"+script),
                       stdin=subprocess.DEVNULL, check=True, timeout=165)
        return
    provision()
    watch = (BASE/"run-wake.sh").read_text(encoding="utf-8")
    child = subprocess.Popen(bridge.ssh(watch,stream=True), stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    def end(signum, frame):
        signal.signal(signal.SIGTERM,signal.SIG_IGN)
        child.terminate()
        subprocess.run(bridge.ssh(RESTORE),stdin=subprocess.DEVNULL,timeout=15,check=True)
        raise SystemExit(0)
    signal.signal(signal.SIGTERM,end)
    try:
        for raw in child.stdout:
            if raw.strip()==b"LX06_REQUEST":
                print("LX06_HANDOFF",handoff(),flush=True)
            elif raw.strip() in (b"LX06_LISTENING",b"LX06_FALLBACK",b"LX06_ARRAY",b"LX06_MONO"):
                print(raw.strip().decode(),flush=True)
            elif raw.startswith(b"LX06_GUARD "):
                print(raw.strip().decode(errors="replace")[:95],flush=True)
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=6)
    raise SystemExit(1)


if __name__=="__main__":
    try:
        main()
    except (OSError,subprocess.SubprocessError) as error:
        print("local wake unavailable",type(error).__name__)
        sys.exit(1)
