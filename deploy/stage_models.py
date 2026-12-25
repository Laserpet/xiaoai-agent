"""Extract only allowlisted, matching files from two locally obtained archives."""
import argparse
from hashlib import sha256
from pathlib import Path
import tarfile
import tempfile


def stage(sense, kws, target):
    manifest = Path(__file__).with_name("models.sha256")
    wanted = {name: digest for digest, name in
              (line.split() for line in manifest.read_text().splitlines())}
    if target.exists():
        raise FileExistsError(target)
    target.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
        out = Path(scratch)/"audio"
        for folder, archive in [("sensevoice", sense), ("exit-kws", kws)]:
            with tarfile.open(archive, "r|*") as tar:
                for entry in tar:
                    name = folder + "/" + Path(entry.name).name
                    if not entry.isfile() or name not in wanted:
                        continue
                    if entry.size > 400 * 1024 * 1024:
                        raise ValueError("unexpected size for "+name)
                    file = out/name
                    file.parent.mkdir(parents=True, exist_ok=True)
                    digest = sha256()
                    with tar.extractfile(entry) as src, file.open("xb") as dst:
                        while block := src.read(1024*1024):
                            digest.update(block)
                            dst.write(block)
                    if digest.hexdigest() != wanted.pop(name):
                        raise ValueError("mismatched checksum for "+name)
                    print("OK", name)
        if wanted:
            raise ValueError("missing: " + ", ".join(wanted))
        out.rename(target)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sensevoice", type=Path)
    p.add_argument("kws", type=Path)
    p.add_argument("--output", type=Path, default=Path("out/models"))
    args = p.parse_args()
    stage(args.sensevoice, args.kws, args.output)
