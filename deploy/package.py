"""Package the verified source allowlist and the three locally built ARM programs."""
import gzip
import hashlib
import io
from pathlib import Path
import re
import tarfile

BASE = Path(__file__).resolve().parent.parent
VERSION = "0.1.0"
ROOT = "xiaoai-agent-" + VERSION
APP = """bridge.py voice_hermes.py wake.py lx_announce.py lx_home.py lx_live.py
lx_live_auth.py lx_live_route.py lx_native_trial.py lx_outlook.py lx_profile.py
lx_skills.py lx_status.py lx_task_queue.py lx_task_worker.py lx_task_writer.py
lx_tasks.py ms_login.py outlook-setup""".split()
AUDIO = "arraywake lxwake lxguard hermes.wav hermes-end.wav run-wake.sh wake-one.sh live-audio.sh".split()
SUPPORT = """README.md LICENSE SECURITY.md requirements-live.txt requirements-voice.txt
deploy/render.py deploy/enroll.sh deploy/credential.sh deploy/stage_models.py
deploy/entities.example.json deploy/models.sha256 lx06-announce/SKILL.md
lx06-announce/scripts/announce.py""".split()
UNITS = "bridge wake hermes announce profile home tasks outlook voice-trial status live live-route".split()


def files():
    for name in APP:
        yield "app/"+name, name
    for name in AUDIO:
        yield "app/"+name, "kws/"+name
    for name in SUPPORT:
        yield name, name
    for unit in UNITS:
        name = f"deploy/units/lx06-{unit}.service.in"
        yield name, name
    for doc in ("01-device","02-bridge","03-agent","04-voice","05-skills","06-live","07-operations"):
        name = f"docs/{doc}.md"
        yield name, name


def sha(data):
    return hashlib.sha256(data).hexdigest()


def package():
    items = {}
    for name, source in files():
        path=BASE/source
        if path.is_symlink() or not path.resolve().is_relative_to(BASE):
            raise ValueError(source)
        data = path.read_bytes()
        if path.name in ("arraywake","lxwake","lxguard"):
            if data[:6]!=b"\x7fELF\x01\x01" or data[18:20]!=b"\x28\x00":
                raise ValueError("not ARM ELF: "+source)
        elif path.suffix==".wav":
            if data[:4]!=b"RIFF" or data[8:12]!=b"WAVE":
                raise ValueError("invalid chime")
        else:
            data=data.decode("utf-8").replace("\r\n","\n").encode()
            if name == "README.md":
                # The bundle flattens the application into app/ and omits developer sources.
                repo = "https://github.com/Laserpet/xiaoai-agent"
                def source_link(match):
                    link = match.group(1)
                    kind = "tree" if link.endswith("/") else "blob"
                    return f"]({repo}/{kind}/v{VERSION}/{link})"
                data = re.sub(r"\]\(([\w./-]+(?:\.py|/))\)", source_link, data.decode()).encode()
        items[name]=data
    items["SHA256SUMS"]="".join(f"{sha(d)}  {n}\n" for n,d in sorted(items.items())).encode()
    folder = BASE/"dist"
    folder.mkdir(exist_ok=True)
    dest = folder/f"{ROOT}-lx06-armhf.tar.gz"
    with dest.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", mtime=0, fileobj=raw) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for name,data in sorted(items.items()):
                header=tarfile.TarInfo(ROOT+"/"+name)
                header.size=len(data)
                header.mode=0o755 if Path(name).name in ("outlook-setup","arraywake","lxwake","lxguard") or name.endswith(".sh") else 0o644
                tar.addfile(header,io.BytesIO(data))
    digest=sha(dest.read_bytes())
    (folder/"SHA256SUMS").write_bytes(f"{digest}  {dest.name}\n".encode())
    print(dest.name, digest, len(items), "files")


if __name__ == "__main__":
    package()
