"""Build the three LX06 ARM executables and generate both original chimes."""
from pathlib import Path
import subprocess
import sys

kws = Path(__file__).resolve().parents[1] / "kws"
if __name__ == "__main__":
    for name in ("lxwake", "arraywake", "lxguard"):
        cmd = [sys.executable, "-m", "ziglang", "cc", "-target", "arm-linux-gnueabihf.2.25",
               "-mcpu=cortex_a53", "-Os", "-s", "-Wall", "-Wextra", "-o", name, name+".c"]
        if name != "lxguard":
            cmd.extend(["-ldl", "-lm"])
        subprocess.run(cmd, cwd=kws, check=True)
        header = (kws/name).read_bytes()[:20]
        if header[:6] != b"\x7fELF\x01\x01" or header[18:20] != b"\x28\x00":
            raise RuntimeError("expected 32-bit ARM ELF")
        print("ARM", name)
    subprocess.run([sys.executable, str(kws/"make_chime.py")], check=True)
