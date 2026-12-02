"""Cover image (default 3:4, 1080x1440) from one source frame + a title.

Usage:
    localcut cover <video> --at 6.7 --title "FIRST SNOW" --subtitle "3 DAYS 2 NIGHTS" [--center-x 0.5]
                   [--grade base] [--edit-dir DIR] [-o FILE]   (default: covers/<project>-cover.jpg — an option to pick in the app) [--size 1080x1440]
"""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import config as C

TITLE_FONTS = ["/System/Library/Fonts/Supplemental/Songti.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc"]


def _font(size: int, idx: int = 1):
    for f in TITLE_FONTS:
        for i in (idx, 0):
            try:
                return ImageFont.truetype(f, size, index=i)
            except Exception:
                continue
    return ImageFont.load_default()


def make(video: Path, at: float, title: str, subtitle: str, tag: str, out: Path,
         size=(1080, 1440), center_x: float = 0.5, grade: str = "") -> None:
    W, H = size
    info = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                           "stream=width,height", "-of", "csv=p=0", str(video)], capture_output=True, text=True).stdout
    sw, sh = (int(x) for x in info.strip().split(",")[:2])
    cw = min(sw, int(sh * W / H))
    cx = int(max(0, min(sw - cw, center_x * sw - cw / 2)))
    vf = f"crop={cw}:{sh}:{cx}:0,scale={W}:{H}" + (f",{grade}" if grade else "")
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / "f.png"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.3f}", "-i", str(video),
                        "-frames:v", "1", "-vf", vf, str(png)], check=True)
        im = Image.open(png).convert("RGBA")
    items = []
    d0 = ImageDraw.Draw(im)
    y = int(H * 0.083)
    for text, sz in ((title, int(W * 0.139)), (subtitle, int(W * 0.05)), (tag, int(W * 0.031))):
        if not text:
            continue
        f = _font(sz)
        w = d0.textbbox((0, 0), text, font=f)[2]
        items.append((text, f, ((W - w) // 2, y)))
        y += int(sz * 1.25)
    halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    hd = ImageDraw.Draw(halo)
    for t, f, p in items:
        hd.text(p, t, font=f, fill=(0, 0, 0, 150), stroke_width=6, stroke_fill=(0, 0, 0, 150))
    halo = halo.filter(ImageFilter.GaussianBlur(10))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    for t, f, p in items:
        ld.text(p, t, font=f, fill=(255, 255, 255, 255))
    Image.alpha_composite(Image.alpha_composite(im, halo), layer).convert("RGB").save(out, quality=95)
    print(f"cover → {out} ({W}x{H})")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="localcut cover", description="Cover image from a frame + title")
    ap.add_argument("video", type=Path)
    ap.add_argument("--at", type=float, required=True, help="source time (s)")
    ap.add_argument("--title", default="")
    ap.add_argument("--subtitle", default="")
    ap.add_argument("--tag", default="")
    ap.add_argument("--center-x", type=float, default=0.5, help="horizontal crop centre, 0..1")
    ap.add_argument("--size", default="1080x1440")
    ap.add_argument("--grade", default="base", help="grade preset name from the project style ('' = none)")
    ap.add_argument("--edit-dir", type=Path, default=Path("."))
    ap.add_argument("-o", "--output", type=Path, default=None)
    args = ap.parse_args(argv)
    edit = args.edit_dir.resolve()
    cfg = C.load(edit)
    C.activate_tools(cfg)
    grade = cfg.get("grades", {}).get(args.grade, args.grade if "=" in args.grade else "")
    grade = grade.replace(",noise=alls=4:allf=t", "")
    w, h = (int(x) for x in args.size.split("x"))
    from .layout import Layout
    L = Layout(edit)
    out = args.output or L.covers / f"{L.project_name}-cover.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    make(args.video.resolve(), args.at, args.title, args.subtitle, args.tag,
         out, (w, h), args.center_x, grade)


if __name__ == "__main__":
    main()
