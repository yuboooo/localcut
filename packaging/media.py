"""Bundle the Homebrew ffmpeg-full programs and their native dependencies."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

BREW = Path("/opt/homebrew")
TOOLS = ("ffmpeg", "ffprobe", "ffplay")


def output(*args):
    return subprocess.check_output(args, text=True)


def links(path):
    # A dylib lists its own install name before its dependencies.
    start = 2 if path.suffix == ".dylib" else 1
    for line in output("otool", "-L", path).splitlines()[start:]:
        name = line.strip().split(" (compatibility version")[0]
        if not name.startswith(("/System/Library/", "/usr/lib/")):
            yield name


def collect():
    pending = [BREW / "opt/ffmpeg-full/bin" / tool for tool in TOOLS]
    # SDL2 compatibility loads SDL3 at runtime beside itself.
    pending.append(BREW / "opt/sdl3/lib/libSDL3.dylib")
    files = {}
    while pending:
        entry = pending.pop()
        path = entry.resolve(strict=True)
        if not path.is_relative_to(BREW / "Cellar"):
            raise ValueError(path)
        if entry.name in files:
            if files[entry.name] != path:
                raise ValueError(f"Conflicting libraries for {entry.name}")
            continue
        files[entry.name] = path
        for name in links(path):
            dep = Path(name)
            if name.startswith("@rpath/"):
                dep = path.parent / dep.name
            pending.append(dep)
    return files


def notices(keg, root):
    dest = root / keg.parent.name
    dest.mkdir()
    meta = keg / "sbom.spdx.json"
    shutil.copyfile(meta, dest / meta.name)
    formula = keg / ".brew" / (keg.parent.name + ".rb")
    shutil.copyfile(formula, dest / formula.name)
    for f in keg.iterdir():
        if f.is_file() and (f.name.lower().startswith(("license", "licence", "copying", "copyright", "lgpl"))
                            or (keg.parent.name == "leptonica" and f.name == "README.html")):
            shutil.copyfile(f, dest / f.name)
    package = json.loads(meta.read_text())["packages"][0]
    return {key: package.get(key) for key in ("name", "versionInfo", "licenseConcluded", "downloadLocation")}


def embed(contents):
    files = collect()
    root = contents / "Resources/FFmpeg"
    root.mkdir(parents=True)
    packages = [notices(keg, root) for keg in sorted({p.parents[1] for p in files.values()})]
    (root / "packages.json").write_text(json.dumps(packages, indent=2) + "\n")
    for name, src in sorted(files.items()):
        dest = contents / ("MacOS" if name in TOOLS else "Frameworks") / name
        dest.parent.mkdir(exist_ok=True)
        if dest.exists():
            raise ValueError(f"Duplicate bundle path {dest}")
        shutil.copyfile(src, dest)
        dest.chmod(0o755)
        args = [] if name in TOOLS else ["-id", "@rpath/" + name]
        for line in output("otool", "-l", src).splitlines():
            if line.strip().startswith("path /opt/homebrew/"):
                args.extend(["-delete_rpath", line.strip().split(" ")[1]])
        for old in links(src):
            base = Path(old).name
            if base != name:
                args.extend(["-change", old, "@loader_path/../Frameworks/" + base])
        subprocess.run(["install_name_tool", *args, dest], check=True)
        for link in links(dest):
            if link != "@loader_path/../Frameworks/" + Path(link).name:
                raise ValueError(f"Unresolved {link} in {dest}")
        subprocess.run(["codesign", "--force", "--sign", "-", dest], check=True)
    print(f"Bundled {len(files)} binaries from {len(packages)} packages")


if __name__ == "__main__":
    embed(Path(sys.argv[1]))
