"""Shot detection + representative frames for footage without dialogue
(landscapes, B-roll, empty shots). Lets the editor "see" every shot without
a transcript.

For each video:
  1. PySceneDetect AdaptiveDetector (robust to slow pans / camera motion,
     which are common in scenery footage) splits it into shots.
  2. For every shot, 3 frames are saved (at 15% / 50% / 85% of the shot).
  3. A contact sheet (all shots, one row each) for a one-glance overview.

Outputs (sources are only read, never written):
  <edit>/work/scenes/<stem>.json           shot list [{index, start, end, duration, frames:[...]}]
  <edit>/work/scenes/<stem>/shot_003_b.jpg   representative frames (a/b/c)
  <edit>/work/scenes/<stem>_sheet.jpg      contact sheet
  <edit>/work/scenes_packed.md             every shot of every video, one line each (reading view)

Cached per source: a video with an existing <stem>.json is skipped.

Usage:
    localcut scenes <video_or_dir> [--edit-dir DIR]
    localcut scenes <dir> --threshold 3.0 --min-shot 0.6 --frames 3
    localcut scenes <video> --detector content --threshold 27
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".mts", ".mxf"}
FRAME_POSITIONS = {"a": 0.15, "b": 0.50, "c": 0.85}
FRAME_WIDTH = 640
LONG_SHOT_S = 30.0      # shots longer than this get a frame every SAMPLE_EVERY_S
SAMPLE_EVERY_S = 8.0

# -------- HDR → SDR tone mapping (HLG / PQ sources) --------------------------
#
# iPhone defaults to HLG HDR in Rec.2020 (and many mirrorless cameras ship PQ).
# If the source is HDR and we only downconvert bit depth (yuv420p10le → yuv420p)
# without tone-mapping, the output is 8-bit but still carries HLG/PQ transfer
# metadata. Players that honor the metadata (screen recorders, most social
# upload re-encodes) interpret 8-bit values in an HDR container and the result
# looks oversaturated / blown out. QuickTime on macOS can hide this locally —
# screen recording and uploaded renders cannot.
#
# Contact-sheet frames: detect HDR via color_transfer and prepend a zscale+tonemap chain so they look right.
# (Renders don't need this: the film engine converts HDR sources to Rec.709 itself.)

HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}  # PQ (HDR10) and HLG

TONEMAP_CHAIN = (
    "zscale=t=linear:npl=100,"
    "format=gbrpf32le,"
    "zscale=p=bt709,"
    "tonemap=tonemap=hable:desat=0,"
    "zscale=t=bt709:m=bt709:r=tv,"
    "format=yuv420p"
)


def is_hdr_source(video: Path) -> bool:
    """Return True if the source uses a PQ or HLG transfer function."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=color_transfer",
             "-of", "default=noprint_wrappers=1:nokey=1", str(video)],
            capture_output=True, text=True, check=True,
        )
        return out.stdout.strip() in HDR_TRANSFERS
    except subprocess.CalledProcessError:
        return False


def probe_duration(video: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
        capture_output=True, text=True,
    )
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 0.0


def make_scan_proxy(video: Path, proxies_dir: Path, hdr: bool) -> Path:
    """640-px-wide scan copy, hardware-decoded/encoded (VideoToolbox). Same
    timeline as the source, so shot times are valid for the original.
    Written to <edit>/proxies/ — the source is only read."""
    proxies_dir.mkdir(parents=True, exist_ok=True)
    out = proxies_dir / f"{video.stem}_scan.mp4"
    if out.exists():
        return out
    vf = (TONEMAP_CHAIN + "," if hdr and TONEMAP_CHAIN else "") + f"scale={FRAME_WIDTH}:-2"
    # A cancelled encode must not become a "cached" proxy on the next run.
    with tempfile.TemporaryDirectory(dir=proxies_dir) as tmp:
        staged = Path(tmp) / out.name
        base = ["ffmpeg", "-y", "-v", "error"]
        enc = ["-vf", vf, "-an", "-pix_fmt", "yuv420p", "-c:v", "h264_videotoolbox", "-q:v", "65", str(staged)]
        r = subprocess.run(base + ["-hwaccel", "videotoolbox", "-i", str(video)] + enc)
        if r.returncode != 0:  # software fallback
            subprocess.run(base + ["-i", str(video), "-vf", vf, "-an", "-pix_fmt", "yuv420p",
                                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(staged)], check=True)
        staged.replace(out)
    return out


def detect_shots(video: Path, detector: str, threshold: float | None, min_shot: float) -> list[tuple[float, float]]:
    from scenedetect import AdaptiveDetector, ContentDetector, detect

    if detector == "content":
        det = ContentDetector(threshold=threshold or 27.0, min_scene_len=f"{min_shot}s")
    else:
        det = AdaptiveDetector(adaptive_threshold=threshold or 3.0, min_scene_len=f"{min_shot}s")
    scenes = detect(str(video), det)
    shots = [(s.seconds, e.seconds) for s, e in scenes]
    if not shots:  # one continuous shot
        shots = [(0.0, probe_duration(video))]
    return shots


def grab_frame(video: Path, t: float, out: Path, hdr: bool) -> None:
    dur = probe_duration(video)
    if dur:
        t = max(0.0, min(t, dur - 0.15))
    vf = (TONEMAP_CHAIN + "," if hdr and TONEMAP_CHAIN else "") + f"scale={FRAME_WIDTH}:-2"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video),
         "-frames:v", "1", "-vf", vf, "-q:v", "3", str(out)],
        check=True,
    )


def fmt_tc(t: float) -> str:
    m, s = divmod(t, 60)
    return f"{int(m):02d}:{s:05.2f}"


def contact_sheet(video: Path, shots: list[dict], out: Path) -> None:
    thumbs = [[Image.open(f) for f in s["frames"]] for s in shots]
    if not thumbs or not thumbs[0]:
        return
    tw, th = thumbs[0][0].size
    tw, th = tw // 2, th // 2
    label_w, pad = 170, 4
    COLS = 6
    rows_of = [max(1, -(-len(r) // COLS)) for r in thumbs]
    cols = min(COLS, max(len(r) for r in thumbs))
    W = label_w + cols * (tw + pad) + pad
    H = sum(rows_of) * (th + pad) + pad + 30
    sheet = Image.new("RGB", (W, H), (18, 18, 18))
    d = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 14, index=0)
        big = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 16, index=1)
    except Exception:
        font = big = ImageFont.load_default()
    d.text((pad, 6), f"{video.name}  —  {len(shots)} shots", fill=(255, 255, 255), font=big)
    y = 30
    for s, row in zip(shots, thumbs):
        d.text((pad, y + 4), f"#{s['index']:03d}", fill=(255, 140, 0), font=big)
        d.text((pad, y + 26), f"{fmt_tc(s['start'])}", fill=(200, 200, 200), font=font)
        d.text((pad, y + 44), f"→{fmt_tc(s['end'])}", fill=(200, 200, 200), font=font)
        d.text((pad, y + 62), f"{s['duration']:.1f}s", fill=(140, 140, 140), font=font)
        times = s.get("frame_times") or []
        for j, im in enumerate(row):
            x = label_w + (j % COLS) * (tw + pad)
            yy = y + (j // COLS) * (th + pad)
            sheet.paste(im.resize((tw, th)), (x, yy))
            if j < len(times):
                d.text((x + 4, yy + 4), fmt_tc(times[j]), fill=(255, 255, 0), font=font)
        y += rows_of[thumbs.index(row)] * (th + pad)
    sheet.save(out, quality=85)


def process_video(video: Path, edit_dir: Path, detector: str, threshold: float | None,
                  min_shot: float, n_frames: int) -> Path:
    scenes_dir = edit_dir / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)
    out_json = scenes_dir / f"{video.stem}.json"
    if out_json.exists():
        print(f"cached: {out_json.name}")
        return out_json

    hdr = is_hdr_source(video)
    print(f"  proxy + shots: {video.name}", flush=True)
    scan = make_scan_proxy(video, edit_dir / "proxies", hdr)
    raw = detect_shots(scan, detector, threshold, min_shot)
    frames_dir = scenes_dir / video.stem
    frames_dir.mkdir(exist_ok=True)
    positions = dict(list(FRAME_POSITIONS.items())[:n_frames]) if n_frames <= 3 else {
        chr(97 + i): (i + 0.5) / n_frames for i in range(n_frames)}
    if n_frames == 1:
        positions = {"b": 0.5}

    shots: list[dict] = []
    for i, (a, b) in enumerate(raw, start=1):
        frames, times = [], []
        dur = b - a
        if dur > LONG_SHOT_S:  # long take: one frame every SAMPLE_EVERY_S
            k = max(n_frames, int(dur // SAMPLE_EVERY_S))
            pts = [(chr(97 + j) if j < 26 else f"z{j}", a + dur * (j + 0.5) / k) for j in range(k)]
        else:
            pts = [(tag, a + dur * frac) for tag, frac in positions.items()]
        for tag, t in pts:
            f = frames_dir / f"shot_{i:03d}_{tag}.jpg"
            grab_frame(scan, t, f, False)
            frames.append(str(f))
            times.append(round(t, 2))
        shots.append({"index": i, "start": round(a, 3), "end": round(b, 3),
                      "duration": round(dur, 3), "frames": frames, "frame_times": times})

    contact_sheet(video, shots, scenes_dir / f"{video.stem}_sheet.jpg")
    data = json.dumps({
        "source": str(video), "detector": detector,
        "threshold": threshold, "min_shot_s": min_shot,
        "duration": probe_duration(video), "shots": shots,
    }, indent=2, ensure_ascii=False)
    with tempfile.TemporaryDirectory(dir=scenes_dir) as tmp:
        staged = Path(tmp) / out_json.name
        staged.write_text(data, encoding="utf-8")
        staged.replace(out_json)
    print(f"  saved: {out_json.name}  ({len(shots)} shots)  sheet: {video.stem}_sheet.jpg")
    return out_json


def pack_scenes(edit_dir: Path) -> Path:
    lines = ["# Packed shot lists", "",
             "One line per shot: [start-end] duration, frames. Open the frames "
             "(or <stem>_sheet.jpg) to see what was filmed.", ""]
    for j in sorted((edit_dir / "scenes").glob("*.json")):
        d = json.loads(j.read_text())
        lines.append(f"## {j.stem}  ({len(d['shots'])} shots, {d.get('duration', 0):.1f}s)  "
                     f"sheet: scenes/{j.stem}_sheet.jpg")
        for s in d["shots"]:
            ft = s.get("frame_times")
            rel = (f"{len(s['frames'])} frames @ " + ", ".join(f"{t:.0f}s" for t in ft)) if ft and len(ft) > 3 \
                else ", ".join(Path(f).name for f in s["frames"])
            lines.append(f"  #{s['index']:03d} [{s['start']:07.2f}-{s['end']:07.2f}] {s['duration']:5.1f}s  {rel}")
        lines.append("")
    out = edit_dir / "scenes_packed.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Shot detection + representative frames (PySceneDetect)")
    ap.add_argument("path", type=Path, help="A video file or a directory of videos")
    ap.add_argument("--edit-dir", type=Path, default=None,
                    help="Edit output directory (default: <videos_dir>/edit)")
    ap.add_argument("--detector", choices=["adaptive", "content"], default="adaptive")
    ap.add_argument("--threshold", type=float, default=None,
                    help="adaptive: 3.0 default (lower = more cuts); content: 27 default")
    ap.add_argument("--min-shot", type=float, default=0.6, help="Minimum shot length in seconds")
    ap.add_argument("--frames", type=int, default=3, help="Representative frames per shot")
    args = ap.parse_args(argv)

    p = args.path.resolve()
    if p.is_dir():
        videos = sorted(v for v in p.iterdir() if v.is_file() and v.suffix.lower() in VIDEO_EXTS)
        base = p
    elif p.is_file():
        videos, base = [p], p.parent
    else:
        sys.exit(f"not found: {p}")
    if not videos:
        sys.exit(f"no videos in {p}")
    from .layout import Layout
    edit_dir = Layout((args.edit_dir or (base / "edit")).resolve()).analysis_root   # base for scenes/, proxies/

    for v in videos:
        process_video(v, edit_dir, args.detector, args.threshold, args.min_shot, args.frames)
    out = pack_scenes(edit_dir)
    print(f"packed → {out}")


if __name__ == "__main__":
    main()
