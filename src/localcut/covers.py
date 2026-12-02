"""Covers: pick the image people see before they press play.

Cover images live in `edit/covers/` (made by the agent, or yours). The chosen one is `[output] cover` in
project.toml. On delivery it is
  - embedded in the exported video as its cover picture (Finder / Quick Look / AirDrop / Apple apps show it),
  - copied next to it (`exports/<name>-cover.<ext>`) for platforms that ask for a cover upload,
  - optionally (`cover_intro`) also the opening of the film: held 0.5 s, then a 0.3 s dissolve into the first shot —
    for apps that thumbnail the first frame (chat apps) instead of reading the embedded cover.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .layout import Layout

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".heic", ".webp"}
INTRO_HOLD, INTRO_FADE = 0.5, 0.3


def listing(L: Layout) -> list[dict]:
    if not L.covers.is_dir():
        return []
    files = [p for p in L.covers.iterdir() if p.suffix.lower() in IMAGE_EXT and not p.name.startswith(".")]
    return [{"path": str(p.resolve()), "name": p.name, "mtime": p.stat().st_mtime}
            for p in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)]


def chosen(L: Layout, cfg: dict) -> Path | None:
    c = (cfg.get("output") or {}).get("cover") or ""
    if not c:
        return None
    p = Path(c) if Path(c).is_absolute() else L.edit / c
    return p if p.exists() else None


def _probe(video: Path) -> tuple[int, int, str, bool]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate", "-of", "csv=p=0", str(video)],
                         capture_output=True, text=True, check=True).stdout.strip().split(",")
    has_audio = bool(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                                     "stream=index", "-of", "csv=p=0", str(video)],
                                    capture_output=True, text=True).stdout.strip())
    return int(out[0]), int(out[1]), out[2], has_audio


def _with_intro(video: Path, cover: Path, out: Path) -> None:
    """The cover, fitted to the frame (black bars if it has another shape), dissolving into the film."""
    w, h, rate, has_audio = _probe(video)
    # (an earlier delivery may already carry an attached cover picture: always take the film's first video stream)
    fc = (f"[1:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,"
          f"setsar=1,fps={rate},format=yuv420p,trim=duration={INTRO_HOLD + INTRO_FADE}[c];"
          f"[0:v:0]fps={rate},format=yuv420p,setsar=1[f];"
          f"[c][f]xfade=transition=fade:duration={INTRO_FADE}:offset={INTRO_HOLD}[v]")
    args = ["ffmpeg", "-v", "error", "-y", "-i", str(video), "-loop", "1", "-i", str(cover), "-filter_complex"]
    if has_audio:
        fc += f";[0:a:0]adelay={int(INTRO_HOLD * 1000)}:all=1[a]"
        args += [fc, "-map", "[v]", "-map", "[a]", "-c:a", "aac", "-b:a", "256k"]
    else:
        args += [fc, "-map", "[v]"]
    codec = "hevc_videotoolbox" if "hevc" in subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name", "-of", "csv=p=0",
         str(video)], capture_output=True, text=True).stdout else "h264_videotoolbox"
    subprocess.run(args + ["-c:v", codec, "-q:v", "72", "-tag:v", "hvc1" if codec.startswith("hevc") else "avc1",
                           "-movflags", "+faststart", str(out)], check=True)


def _embed(video: Path, cover: Path, out: Path) -> None:
    """Attach the cover picture (JPEG/PNG) to the file without touching the picture or sound."""
    pic = cover
    if cover.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        pic = out.with_suffix(".cover.jpg")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(cover), str(pic)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-i", str(pic), "-map", "0", "-map", "1",
                    "-c", "copy", "-disposition:v:1", "attached_pic", "-movflags", "+faststart", str(out)], check=True)
    if pic != cover:
        pic.unlink(missing_ok=True)


def apply(L: Layout, cfg: dict, exported: Path) -> Path | None:
    """Give an exported video its cover (in place). Returns the cover copy in exports/, or None."""
    cover = chosen(L, cfg)
    if cover is None:
        return None
    tmp = exported.with_name(exported.stem + ".tmp" + exported.suffix)
    src = exported
    if (cfg.get("output") or {}).get("cover_intro"):
        _with_intro(exported, cover, tmp)
        src = tmp
    final_tmp = exported.with_name(exported.stem + ".cover" + exported.suffix)
    _embed(src, cover, final_tmp)
    final_tmp.replace(exported)
    tmp.unlink(missing_ok=True)
    copy = exported.with_name(f"{exported.stem}-cover{cover.suffix.lower()}")
    shutil.copy2(cover, copy)
    return copy
