"""Per-call loopback UDP forwarding for LX06. No controller or global route changes."""
import contextlib
import errno
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import tempfile
import time

ROOT = Path("/run/lx06-live-route")
ADDRESS = ROOT/"media.sock"


def node(config, label):
    for item in config["proxies"]:
        name = re.sub("[^a-z0-9]", "", item["name"].lower())
        if name == label and item.get("type") == "anytls" and item.get("udp") is True:
            # Only reuse the existing transport settings, never the controller or its key.
            params = {key: item[key] for key in (
                "type", "server", "port", "password", "sni", "client-fingerprint",
                "udp", "skip-cert-verify") if key in item}
            return dict(params, name="media")
    raise ValueError("route missing")


def tunnel_config(proxy, address, port):
    ip = ipaddress.IPv4Address(address)
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise ValueError("invalid media endpoint")
    return {
        "mode": "rule", "log-level": "silent", "allow-lan": False, "ipv6": False,
        "proxies": [proxy], "rules": ["MATCH,REJECT"],
        "tunnels": [{"network": ["udp"], "address": f"127.0.0.1:{port}",
                     "target": f"{ip}:3478", "proxy": "media"}],
    }


@contextlib.contextmanager
def forward(proxy, address):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as local:
        local.bind(("127.0.0.1", 0))
        port = local.getsockname()[1]
    cfg = tunnel_config(proxy, address, port)
    with tempfile.TemporaryDirectory(dir=ROOT) as work:
        path = Path(work)/"config.yaml"
        path.write_text(json.dumps(cfg))
        proc = subprocess.Popen(["/opt/mihomo/mihomo", "-d", work],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        try:
            for _ in range(60):
                time.sleep(.025)
                if proc.poll() is not None:
                    raise RuntimeError("route exited")
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                    try:
                        probe.bind(("127.0.0.1", port))
                    except OSError as exc:
                        if exc.errno != errno.EADDRINUSE:
                            raise
                        break
            else:
                raise TimeoutError("route start")
            path.unlink()
            yield port
        finally:
            proc.terminate()
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def handle(conn):
    import pwd
    import yaml
    _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if pwd.getpwuid(uid).pw_name != "lx06trial":
        return
    config = yaml.safe_load(Path("/var/lib/mihomo/config.yaml").read_text())
    label = os.environ["LX06_ROUTE"]
    proxy = node(config, label)
    conn.sendall(b"ready\n")
    conn.settimeout(38)
    with conn.makefile("rb") as stream:
        request = json.loads(stream.readline(256))
    with forward(proxy, request["address"]) as port:
        conn.sendall(json.dumps({"port": port}).encode()+b"\n")
        print("media-route-open", label, flush=True)
        conn.settimeout(225)
        conn.recv(1)
    print("media-route-closed", flush=True)


if __name__ == "__main__":
    with socket.socket(socket.AF_UNIX) as listener:
        ADDRESS.unlink(missing_ok=True)
        listener.bind(str(ADDRESS))
        ADDRESS.chmod(0o666)
        listener.listen(2)
        while True:
            conn, _ = listener.accept()
            with conn:
                try:
                    handle(conn)
                except Exception as exc:
                    print("media-route-failed", type(exc).__name__, flush=True)
