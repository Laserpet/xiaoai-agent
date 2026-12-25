"""Render only selected services. No sudo, installation or network access."""
import argparse
import ipaddress
from pathlib import Path
import re

BASE = Path(__file__).resolve().parent
UNITS = BASE / "units"
NAMES = sorted(p.name[5:-11] for p in UNITS.glob("lx06-*.service.in"))
TOKEN = re.compile(r"@@([A-Z_]+)@@")


def valid(key, value):
    if key == "HOST":
        try:
            addr = ipaddress.IPv4Address(value)
        except ValueError:
            return False
        return any(addr in ipaddress.ip_network(net) for net in
                   ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
    if key == "OWNER":
        return value != "root" and re.fullmatch(r"[a-z_][a-z0-9_.-]{0,30}", value)
    if key == "UID":
        return re.fullmatch("[1-9][0-9]{0,8}", value)
    if key == "HA_URL":
        return re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", value)
    return re.fullmatch(r"(?:/[a-zA-Z0-9_+.-]+)+", value) and ".." not in Path(value).parts


def render(text, values):
    def replace(match):
        key = match.group(1)
        value = values.get(key, "")
        if not value or not valid(key, value):
            raise ValueError("missing or invalid setting: " + key)
        return value
    return TOKEN.sub(replace, text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="+", choices=NAMES)
    parser.add_argument("--out", type=Path, default=BASE.parent / "out")
    args = parser.parse_args()
    import os
    values = {key: os.environ.get("LX06_" + key) for key in
              ("HOST", "OWNER", "UID", "HOME", "PYTHON", "SITE", "AGENT", "LIVE_PY", "HA_URL")}
    files = {}
    for name in args.names:
        target = "lx06-" + name + ".service"
        template = (UNITS / (target + ".in")).read_text(encoding="utf-8")
        try:
            files[target] = render(template, values)
        except ValueError as exc:
            parser.error(f"{name}: {exc}")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, data in files.items():
        path = args.out/name
        if path.is_symlink():
            raise ValueError("unexpected symlink")
        path.write_bytes(data.encode())
        print(path)


if __name__ == "__main__":
    main()
