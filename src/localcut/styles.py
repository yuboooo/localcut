"""Style management: list styles, create a user style, learn one from reference videos.

User styles live in ~/.config/localcut/styles/ (never in the repository).
Reference analyses live in ~/.config/localcut/references/<name>/.

    localcut style list
    localcut style new <name>                         blank user style from the template
    localcut style new <name> --from a.mp4 b.mp4 …    measure reference videos into a style card

"Learning" measures what can be measured (shot lengths, speech density,
loudness, aspect, frame grids, transcripts). Qualitative traits — structure,
humour, subtitle look, grade — are left as headed sections for the agent (or
the user) to fill after looking at the frame grids. Learn the style, never copy
the content.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics as st
import subprocess
from datetime import date
from pathlib import Path

from . import config as C

TEMPLATE_MD = C.BUILTIN_STYLES / "_template.md"
TEMPLATE_TOML = C.BUILTIN_STYLES / "_template.toml"


def _probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
                          "-of", "json", str(path)], capture_output=True, text=True).stdout
    return json.loads(out)


def _loudness(path: Path) -> tuple[str, str]:
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "ebur128",
                          "-f", "null", "-"], capture_output=True, text=True).stderr
    s = err[err.rfind("Summary:"):]
    i = re.search(r"I:\s+(-?[\d.]+)", s)
    lra = re.search(r"LRA:\s+([\d.]+)", s)
    return (i.group(1) if i else "?", lra.group(1) if lra else "?")


def _frames_grid(video: Path, out: Path, n: int = 12) -> None:
    from PIL import Image
    dur = float(_probe(video)["format"]["duration"])
    ims = []
    for j in range(n):
        p = out.parent / f"_f{j}.jpg"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{dur * (j + 0.5) / n:.2f}", "-i", str(video),
                        "-frames:v", "1", "-vf", "scale=480:-2", str(p)], check=True)
        ims.append(Image.open(p))
    w, h = ims[0].size
    cols = 3
    g = Image.new("RGB", (cols * w, ((n + cols - 1) // cols) * h))
    for j, im in enumerate(ims):
        g.paste(im, ((j % cols) * w, (j // cols) * h))
    g.save(out, quality=85)
    for j in range(n):
        (out.parent / f"_f{j}.jpg").unlink(missing_ok=True)


def learn(name: str, refs: list[Path]) -> Path:
    from . import scenes, transcribe
    rdir = C.USER_REFERENCES / name
    rdir.mkdir(parents=True, exist_ok=True)
    rows = []
    for k, ref in enumerate(refs, 1):
        print(f"  analysing reference #{k}: {ref.name}")
        scenes.process_video(ref, rdir, "content", None, 0.3, 3)
        cfg = C.load(None)
        transcribe.configure(cfg["asr"])
        tp = transcribe.transcribe_one(ref, rdir, verbose=False)
        words = [w for w in json.loads(tp.read_text()).get("words", []) if w["type"] == "word"]
        shots = json.loads((rdir / "scenes" / f"{ref.stem}.json").read_text())["shots"]
        L = [s["duration"] for s in shots] or [0.0]
        info = _probe(ref)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        dur = float(info["format"]["duration"])
        I, LRA = _loudness(ref)
        speech = sum(w["end"] - w["start"] for w in words)
        _frames_grid(ref, rdir / f"{ref.stem}_grid.jpg")
        rows.append((k, ref.stem, dur, len(shots), st.median(L), max(L), len(words), speech / dur if dur else 0,
                     I, LRA, f"{v['width']}x{v['height']}"))
    md = C.USER_STYLES / f"{name}.md"
    toml = C.USER_STYLES / f"{name}.toml"
    C.USER_STYLES.mkdir(parents=True, exist_ok=True)
    table = ["| # | Reference | Length | Shots | Median shot | Longest | Words | Speech share | Loudness (LUFS / LRA) | Frame |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for k, stem, dur, ns, med, mx, nw, sp, I, LRA, size in rows:
        table.append(f"| {k} | {stem} | {int(dur // 60)}:{dur % 60:04.1f} | {ns} | {med:.1f} s | {mx:.1f} s | {nw} | "
                     f"{sp:.0%} | {I} / {LRA} | {size} |")
    body = TEMPLATE_MD.read_text().replace("{name}", name).replace("{date}", date.today().isoformat())
    body = body.replace("<!-- MEASURED -->", "\n".join(table) +
                        f"\n\nAnalysis files: `{rdir}` (contact sheets in `scenes/`, transcripts, `*_grid.jpg`).")
    if not md.exists():
        md.write_text(body)
    if not toml.exists():
        toml.write_text(TEMPLATE_TOML.read_text().replace("{name}", name))
    print(f"style card → {md}\nsettings  → {toml}\nNext: look at the *_grid.jpg files and fill the qualitative sections.")
    return md


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="localcut style")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    n = sub.add_parser("new")
    n.add_argument("name")
    n.add_argument("--from", dest="refs", nargs="*", type=Path, default=[])
    args = ap.parse_args(argv)
    cfg = C.load(None)
    C.activate_tools(cfg)
    if args.cmd == "list":
        for name, where, p in C.list_styles(cfg):
            print(f"  {name:28s} {where:9s} {p}")
        return
    if args.refs:
        learn(args.name, [r.resolve() for r in args.refs])
    else:
        C.USER_STYLES.mkdir(parents=True, exist_ok=True)
        md, toml = C.USER_STYLES / f"{args.name}.md", C.USER_STYLES / f"{args.name}.toml"
        for dst, tpl in ((md, TEMPLATE_MD), (toml, TEMPLATE_TOML)):
            if not dst.exists():
                dst.write_text(tpl.read_text().replace("{name}", args.name)
                               .replace("{date}", date.today().isoformat()).replace("<!-- MEASURED -->", "(none)"))
        print(f"created {md} and {toml}")


if __name__ == "__main__":
    main()
