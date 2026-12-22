"""Extract a short, source-timed contact sheet and optional listening copy for inspection.

localcut evidence SOURCE --start SEC --end SEC [--frames 12] [--edit-dir DIR]
The CLI activates configured ffmpeg tools. JSON times are source seconds in reading order.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import wave

from PIL import Image, ImageDraw, ImageFont

from .layout import Layout, find_edit_dir
from .scenes import HDR_TRANSFERS, TONEMAP_CHAIN, VIDEO_EXTS


def _sheet(paths: list[Path], times: list[float], dest: Path) -> None:
    cols = min(4, len(paths))
    with Image.open(paths[0]) as first:
        w, h = first.size
    cell = h + 26
    canvas = Image.new("RGB", (cols * w, math.ceil(len(paths) / cols) * cell))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=16)
    for i, (path, t) in enumerate(zip(paths, times)):
        x, y = (i % cols) * w, (i // cols) * cell
        with Image.open(path) as tile:
            canvas.paste(tile, (x, y))
        draw.text((x + 6, y + h + 3), f"{t:.3f} s", font=font, fill="white")
    canvas.save(dest, quality=90)


def extract(source: Path, start: float, end: float, frames: int, layout: Layout) -> dict:
    if not (0 <= start < end and end - start <= 30 and 1 <= frames <= 24):
        raise ValueError("require 0 <= start < end, at most 30 seconds and 1–24 frames")
    source = source.resolve()
    if not source.is_file() or source.suffix.lower() not in VIDEO_EXTS:
        raise ValueError("expected an existing local video file")
    root = layout.evidence
    if root.resolve() != root:
        raise ValueError("refusing a symlinked evidence directory")
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_entries",
         "stream=codec_type,color_transfer:format=duration", "-of", "json", str(source)],
        capture_output=True, check=True, timeout=30,
    )
    info = json.loads(probe.stdout)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    if video is None:
        raise ValueError("no video stream")
    duration = info.get("format", {}).get("duration")
    if duration:
        end = min(end, float(duration))
    if end <= start:
        raise ValueError("range is outside the source")
    span = end - start
    has_audio = any(s["codec_type"] == "audio" for s in info["streams"])
    # Select the first real frame in each bin. Use its PTS, not an assumed constant frame rate.
    slot = f"{frames}/{span:.9f}"
    filters = [f"select='isnan(prev_selected_t)+gt(floor(t*{slot}),floor(prev_selected_t*{slot}))'"]
    if video.get("color_transfer") in HDR_TRANSFERS:
        filters.append(TONEMAP_CHAIN)
    filters.append("scale=400:400:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1")
    root.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(dir=root, prefix="span-"))
    sheet = out / "sheet.jpg"
    audio = out / "audio.wav" if has_audio else None
    try:
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            cmd = ["ffmpeg", "-nostdin", "-n", "-v", "error", "-protocol_whitelist", "file",
                   "-ss", f"{start:.9f}", "-t", f"{span:.9f}", "-i", str(source),
                   "-map", "0:v:0", "-vf", ",".join(filters), "-frames:v", str(frames),
                   "-fps_mode", "passthrough", "-enc_time_base", "1:1000000", "-frame_pts", "1", "%d.png"]
            if audio:
                cmd.extend(["-map", "0:a:0", "-map_metadata", "-1", "-ac", "1", "-ar", "24000",
                            "-af", "aresample=async=1:first_pts=0", "-t", f"{span:.9f}", str(audio)])
            subprocess.run(cmd, cwd=tmp, check=True, capture_output=True, timeout=120)
            paths = sorted(Path(tmp).glob("*.png"), key=lambda p: int(p.stem))
            if not paths:
                raise ValueError("no video frames in this interval")
            times = [round(start + int(p.stem) / 1_000_000, 6) for p in paths]
            _sheet(paths, times, sheet)
        if audio:
            with wave.open(str(audio), "rb") as wav:
                if not wav.getnframes():
                    audio.unlink()
                    audio = None
        result = dict(source=str(source), start=start, end=end, frames=times,
                      sheet=str(sheet), audio=str(audio) if audio else None)
        (out / "manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return result
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="localcut evidence", description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--start", type=float, required=True)
    parser.add_argument("--end", type=float, required=True)
    parser.add_argument("--frames", type=int, default=12, help="maximum sampled frames (1–24)")
    parser.add_argument("--edit-dir", type=Path, default=find_edit_dir(Path.cwd()))
    args = parser.parse_args(argv)
    try:
        print(json.dumps(extract(args.source, args.start, args.end, args.frames, Layout(args.edit_dir))))
    except subprocess.CalledProcessError as exc:
        parser.error(exc.stderr.decode(errors="replace").strip() or "media decoding failed")
    except (ValueError, OSError, subprocess.TimeoutExpired, wave.Error) as exc:
        parser.error(str(exc))
