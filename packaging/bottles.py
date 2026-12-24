"""Fetch pinned Apple Silicon bottles into the disposable build directory."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def fetch(prefix, name, version, digest):
    url = f"https://ghcr.io/v2/homebrew/core/{name.replace('@', '/')}/blobs/sha256:{digest}"
    with tempfile.TemporaryDirectory(dir=prefix) as tmp:
        archive = Path(tmp) / "bottle.tar.gz"
        # Public GHCR pulls use Homebrew's anonymous bearer value.
        subprocess.run(["curl", "--proto", "=https", "-fsSL", "--retry", "3", "-H",
                        "Authorization: Bearer QQ==", url, "-o", archive], check=True)
        with archive.open("rb") as stream:
            checksum = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(block)
            if checksum.hexdigest() != digest:
                raise ValueError(f"Checksum mismatch for {name}")
        subprocess.run(["tar", "-xzf", archive, "-C", prefix / "Cellar"], check=True)
    keg = prefix / "Cellar" / name / version
    if not (keg / ".brew" / (name + ".rb")).is_file():
        raise ValueError(f"Wrong bottle version for {name}")
    (prefix / "opt" / name).symlink_to(keg)


def prepare(prefix):
    packages = json.loads(Path(__file__).with_name("media.lock.json").read_text())
    (prefix / "Cellar").mkdir(parents=True)
    (prefix / "opt").mkdir()
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        jobs = [pool.submit(fetch, prefix, name, *values) for name, values in packages.items()]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve())
