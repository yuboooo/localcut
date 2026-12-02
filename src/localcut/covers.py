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


def _probe(video: Path) -> dict:
    """Picture size, rate, codec, pixel format and bit rate of the film's first video stream; whether it has sound."""
    import json
    info = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=index,codec_type,codec_name,width,height,r_frame_rate,pix_fmt,bit_rate:format=bit_rate",
         "-of", "json", str(video)], capture_output=True, text=True, check=True).stdout)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    bps = int(v.get("bit_rate") or info.get("format", {}).get("bit_rate") or 20_000_000)
    return {"w": int(v["width"]), "h": int(v["height"]), "rate": v["r_frame_rate"], "codec": v["codec_name"],
            "ten_bit": "10" in (v.get("pix_fmt") or ""), "bps": bps,
            "audio": any(s["codec_type"] == "audio" for s in info["streams"])}


# Every picture is put into the film's own colour before mixing: limited-range BT.709 YUV. (A JPEG cover is
# full-range; mixed with the film, VideoToolbox's HEVC encoder refuses to start.)
_VIDEO_COLOUR = "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"


def _with_intro(video: Path, cover: Path, out: Path) -> None:
    """The cover, fitted to the frame (black bars if it has another shape), dissolving into the film. The film is
    re-encoded once, in its own codec, bit depth and bit rate."""
    p = _probe(video)
    w, h, rate = p["w"], p["h"], p["rate"]
    pix = "p010le" if p["ten_bit"] else "yuv420p"
    # (an earlier delivery may already carry an attached cover picture: always take the film's first video stream)
    fc = (f"[1:v]scale={w}:{h}:force_original_aspect_ratio=decrease:out_range=tv:out_color_matrix=bt709,"
          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={rate},format={pix},{_VIDEO_COLOUR},"
          f"trim=duration={INTRO_HOLD + INTRO_FADE}[c];"
          f"[0:v:0]fps={rate},format={pix},setsar=1,{_VIDEO_COLOUR}[f];"
          f"[c][f]xfade=transition=fade:duration={INTRO_FADE}:offset={INTRO_HOLD}[v]")
    args = ["ffmpeg", "-v", "error", "-y", "-i", str(video), "-loop", "1", "-i", str(cover), "-filter_complex"]
    if p["audio"]:
        fc += f";[0:a:0]adelay={int(INTRO_HOLD * 1000)}:all=1[a]"
        args += [fc, "-map", "[v]", "-map", "[a]", "-c:a", "aac", "-b:a", "256k"]
    else:
        args += [fc, "-map", "[v]"]
    hevc = p["codec"] == "hevc"
    enc = (["-c:v", "hevc_videotoolbox", "-profile:v", "main10" if p["ten_bit"] else "main", "-tag:v", "hvc1"] if hevc
           else ["-c:v", "h264_videotoolbox", "-profile:v", "high", "-tag:v", "avc1"])
    mbps = max(4, round(p["bps"] / 1_000_000))
    subprocess.run(args + enc + ["-b:v", f"{mbps}M", "-maxrate", f"{int(mbps * 1.4)}M", "-bufsize", f"{mbps * 2}M",
                                 "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                                 "-movflags", "+faststart", str(out)], check=True, capture_output=True)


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


def apply(L: Layout, cfg: dict, exported: Path, baked: dict | None = None) -> Path | None:
    """Give an exported video its cover (in place). Returns the cover copy in exports/, or None.

    baked: the opening the film engine already drew into the render (render.py records it in the snapshot). Then
    only the cover picture is attached; the slow re-encode (_with_intro) is only for renders made without it."""
    cover = chosen(L, cfg)
    if cover is None:
        return None
    tmp = exported.with_name(exported.stem + ".tmp" + exported.suffix)
    final_tmp = exported.with_name(exported.stem + ".cover" + exported.suffix)
    try:
        src = exported
        has_opening = bool(baked) and Path(baked.get("cover", "")).resolve() == cover.resolve()
        if (cfg.get("output") or {}).get("cover_intro") and not has_opening:
            _with_intro(exported, cover, tmp)
            src = tmp
        _embed(src, cover, final_tmp)
        final_tmp.replace(exported)
    finally:                                              # never leave half-made files in exports/
        tmp.unlink(missing_ok=True)
        final_tmp.unlink(missing_ok=True)
    copy = exported.with_name(f"{exported.stem}-cover{cover.suffix.lower()}")
    shutil.copy2(cover, copy)
    return copy
