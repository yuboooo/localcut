"""Render a video from an EDL with the film engine.

`localcut-engine` (Swift: AVFoundation + Core Image + VideoToolbox, built from app/) draws the film plan from
`film.film_plan` — the exact plan and code the Mac app previews, so the export matches the preview frame for frame:
picture with video-only cutaways over continuous source sound, colour (a 3D LUT baked from the grade) and grain / denoise / sharpening, zoom / window shots, graphics,
subtitles, gain and fades, the music bed with ducking. The plan is kept next to the EDL as `film.json`. ffmpeg then
only normalizes loudness (two-pass loudnorm, the video stream is copied).

Usage:
    localcut render --draft [--cut main]     → renders/<cut>/<cut>-v<NNN>-draft.mp4 (1280×720, numbered automatically)
    localcut render --final [--cut main]     → renders/<cut>/<cut>-v<NNN>-final.mp4 ([output] in project.toml)
    localcut render --final --no-subtitles / --no-music / --no-loudnorm / -o <path>
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

from .layout import DEFAULT_CUT, Layout, find_edit_dir

# Output settings for final renders (set from the CLI: --res / --codec / --bitrate).
OUTPUT = {"long": 1920, "short": 1080, "codec": "h264", "bitrate_mbps": 0}


def parse_fps(value: str) -> str:
    """Validate and canonicalize an ffmpeg frame rate."""
    text = value.strip()
    if len(text) > 32 or not re.fullmatch(
        r"(?:[0-9]+(?:\.[0-9]+)?|[0-9]+/[0-9]+)", text
    ):
        raise argparse.ArgumentTypeError(
            "FPS must be a positive number or rational, e.g. 30 or 30000/1001"
        )
    try:
        rate = Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise argparse.ArgumentTypeError(
            "FPS must be a positive number or rational, e.g. 30 or 30000/1001"
        ) from exc
    if rate <= 0:
        raise argparse.ArgumentTypeError("FPS must be greater than zero")
    # FFmpeg stores video rates as AVRational (signed 32-bit components).
    # Bounding the reduced fraction keeps every accepted canonical value safe
    # for ffmpeg and makes parse_fps(parse_fps(value)) idempotent.
    max_component = 2_147_483_647
    if rate.numerator > max_component or rate.denominator > max_component:
        raise argparse.ArgumentTypeError("FPS precision or magnitude is too large")
    return f"{rate.numerator}/{rate.denominator}"



# Social-media standard: -14 LUFS integrated, -1 dBTP peak, LRA 11 LU.
# Matches YouTube / Instagram / TikTok / X / LinkedIn normalization targets.
LOUDNORM_I = -14.0
LOUDNORM_TP = -1.0
LOUDNORM_LRA = 11.0


def measure_loudness(video_path: Path) -> dict[str, str] | None:
    """Run ffmpeg loudnorm first pass and parse the JSON measurement.

    Returns a dict with measured_i, measured_tp, measured_lra, measured_thresh,
    target_offset, or None if measurement failed.
    """
    filter_str = (
        f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}:print_format=json"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-nostats",
        "-i", str(video_path),
        "-af", filter_str,
        "-vn", "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    # loudnorm prints the JSON to stderr at the end of the run
    stderr = proc.stderr

    # Find the JSON block — loudnorm output contains a `{ ... }` block
    start = stderr.rfind("{")
    end = stderr.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        data = json.loads(stderr[start : end + 1])
    except json.JSONDecodeError:
        return None
    needed = {"input_i", "input_tp", "input_lra", "input_thresh", "target_offset"}
    if not needed.issubset(data.keys()):
        return None
    return data


def _loudnorm(
    input_path: Path,
    output_path: Path,
    preview: bool = False,
    trim_db: float = 0.0,
) -> bool:
    """Run two-pass loudnorm on input_path, write normalized copy to output_path.

    Returns True on success, False if measurement failed (caller should fall
    back to copying the input unchanged).

    In preview mode, skips the measurement pass and uses a one-pass approximation
    for speed. Final mode always does the proper two-pass.
    """
    if preview:
        # One-pass approximation — faster, slightly less accurate.
        filter_str = (f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA},"
                      "alimiter=limit=0.85:attack=1:release=50:level=disabled" + _trim(trim_db))
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-nostats",
            "-i", str(input_path),
            "-c:v", "copy",
            "-af", filter_str,
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart",
            str(output_path),
        ]
        print(f"  loudnorm (1-pass preview) → {output_path.name}")
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return True

    # Full two-pass
    print(f"  loudnorm pass 1: measuring {input_path.name}")
    measurement = measure_loudness(input_path)
    if measurement is None:
        print("  loudnorm measurement failed — falling back to 1-pass")
        return _loudnorm(input_path, output_path, preview=True, trim_db=trim_db)

    print(f"    measured: I={measurement['input_i']} LUFS  "
          f"TP={measurement['input_tp']}  LRA={measurement['input_lra']}")

    filter_str = (
        f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}"
        f":measured_I={measurement['input_i']}"
        f":measured_TP={measurement['input_tp']}"
        f":measured_LRA={measurement['input_lra']}"
        f":measured_thresh={measurement['input_thresh']}"
        f":offset={measurement['target_offset']}"
        f":linear=true,"
        "alimiter=limit=0.85:attack=1:release=50:level=disabled"   # -1.4 dBFS sample peak: room for inter-sample peaks under -1 dBTP
        + _trim(trim_db)
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-nostats",
        "-i", str(input_path),
        "-c:v", "copy",
        "-af", filter_str,
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart",
        str(output_path),
    ]
    print(f"  loudnorm pass 2: normalizing → {output_path.name}")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return True

def _trim(db: float) -> str:
    return f",volume={db:.2f}dB" if db < -0.005 else ""


def true_peak(path: Path) -> float | None:
    """The file's true peak in dBTP (ffmpeg ebur128, 4× oversampled)."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "ebur128=peak=true",
                        "-f", "null", "-"], capture_output=True, text=True)
    m = re.findall(r"Peak:\s*(-?[0-9.]+|-inf)\s*dBFS", r.stderr)
    return float(m[-1]) if m and m[-1] != "-inf" else None


def apply_loudnorm_two_pass(input_path: Path, output_path: Path, preview: bool = False) -> bool:
    """Loudness-normalize, then make sure the true peak is under the limit: when the limiter (which works on samples)
    lets an inter-sample peak through, run again from the same input a little quieter. The film never ships over."""
    ok = _loudnorm(input_path, output_path, preview=preview)
    trim = 0.0
    for _ in range(2):
        tp = true_peak(output_path)
        if tp is None or tp <= LOUDNORM_TP - 0.05:
            break
        trim += LOUDNORM_TP - 0.3 - tp
        print(f"  true peak {tp:+.1f} dBTP is over {LOUDNORM_TP:.1f}: lowering by {-trim:.1f} dB")
        ok = _loudnorm(input_path, output_path, preview=preview, trim_db=trim)
    return ok



def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="localcut render", description="Render a video from an EDL with the film engine")
    ap.add_argument("edl", type=Path, help="Path to edl.json")
    ap.add_argument("-o", "--output", type=Path, required=True, help="Output video path")
    ap.add_argument("--draft", action="store_true", help="Draft: 1280×720 H.264, one-pass loudness")
    ap.add_argument("--no-subtitles", action="store_true", help="Leave out subtitles and captions")
    ap.add_argument("--res", type=int, choices=[1080, 2160], default=1080,
                    help="Final output height for landscape (1080 = 1920x1080, 2160 = 3840x2160 4K).")
    ap.add_argument("--bitrate", type=int, default=0, help="Video bitrate in Mbps (0 = auto).")
    ap.add_argument("--codec", choices=["h264", "hevc"], default="h264",
                    help="Final codec. hevc = HEVC Main10 10-bit (VideoToolbox), matches DJI/iPhone masters.")
    ap.add_argument("--no-music", action="store_true",
                    help="Skip the music bed (e.g. a no-BGM version for in-app music).")
    ap.add_argument("--no-loudnorm", action="store_true",
                    help="Skip loudness normalization. Default is on (-14 LUFS, -1 dBTP, LRA 11).")
    ap.add_argument("--fps", type=parse_fps, default=None,
                    help="Output frame rate. Default: [output] fps in project.toml. E.g. --fps 30 or 30000/1001.")
    args = ap.parse_args(argv)

    OUTPUT["long"], OUTPUT["short"] = (3840, 2160) if args.res == 2160 else (1920, 1080)
    OUTPUT["codec"] = args.codec
    OUTPUT["bitrate_mbps"] = args.bitrate
    edl_path = args.edl.resolve()
    if not edl_path.exists():
        sys.exit(f"edl not found: {edl_path}")
    edl = json.loads(edl_path.read_text())
    L = Layout(find_edit_dir(edl_path.parent))
    L.tmp.mkdir(parents=True, exist_ok=True)
    out_path = args.output.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    from . import config as C
    cfg = C.load(L.edit)
    engine = C.engine_path(cfg)
    if not engine:
        sys.exit("the film engine isn't built — needs macOS 26 + Xcode; run: app/build.sh --install "
                 "(or: cd app && swift build -c release --product localcut-engine)")
    intro = render_with_engine(engine, edl, L, cfg, out_path, args)
    # the snapshot records the cover opening, so verify and deliver know the film starts `lead` seconds in
    _finish({**edl, "_intro": intro} if intro else edl, L, out_path)


ENGINE_TRIES = 3
ENGINE_STALL_S = 60          # no output from the engine for this long = stalled (AVFoundation can hang, rarely)


def _run_engine(cmd: list[str]) -> tuple[bool, str]:
    """Run localcut-engine, print its progress; kill it when it goes quiet. → (ok, error / "stalled")."""
    import queue
    import threading
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    lines: queue.Queue = queue.Queue()
    errors: list[str] = []

    def pump_out():
        for x in proc.stdout:
            lines.put(x)
        lines.put(None)

    threading.Thread(target=pump_out, daemon=True).start()
    threading.Thread(target=lambda: errors.extend(proc.stderr), daemon=True).start()
    shown = -1
    while True:
        try:
            line = lines.get(timeout=ENGINE_STALL_S)
        except queue.Empty:
            proc.kill()
            proc.wait()
            return False, "stalled"
        if line is None:
            break
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if "progress" in ev and int(ev["progress"] * 10) > shown:
            shown = int(ev["progress"] * 10)
            print(f"  encoding {shown * 10}%", flush=True)
        elif ev.get("stage") in ("sound", "mux"):
            print(f"  {ev['stage']}", flush=True)
    code = proc.wait()
    err = "".join(errors).strip()
    if err:
        print("  " + err.replace("\n", "\n  "), file=sys.stderr)
    return code == 0, (err or f"exit {code}")


def render_with_engine(engine: str, edl: dict, L: Layout, cfg: dict, out_path: Path, args) -> dict | None:
    """Render with the film engine: the same composition the Mac app previews (picture, colour, graphics,
    subtitles, sound), hardware-encoded; then the usual two-pass loudness normalization."""
    from .film import film_plan, intro_for
    portrait = cfg["output"].get("orientation") == "portrait"
    long_, short = (1280, 720) if args.draft else (OUTPUT["long"], OUTPUT["short"])
    size = (short, long_) if portrait else (long_, short)
    fps = args.fps or str(cfg["output"].get("fps", "30000/1001"))
    plan = film_plan(L, edl, size, fps=fps, music=not args.no_music, subtitles=not args.no_subtitles,
                     strict=True, intro=intro_for(L, cfg))
    if plan.get("skipped_filters"):
        print(f"  note: the film engine has no equivalent of {', '.join(plan['skipped_filters'])} — skipped")
    plan_path = L.plan_dir(edl.get("cut", DEFAULT_CUT)) / "film.json"
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    codec = "h264" if args.draft else OUTPUT["codec"]
    raw = L.tmp / f"{out_path.stem}.engine.mp4"
    cmd = [engine, "render", "--plan", str(plan_path), "--out", str(raw), "--codec", codec]
    if args.draft:
        cmd.append("--draft")
    elif OUTPUT.get("bitrate_mbps"):
        cmd += ["--bitrate", str(OUTPUT["bitrate_mbps"])]
    print(f"renderer: native engine · {size[0]}×{size[1]} {codec} · {plan['total']:.1f}s")
    for attempt in range(1, ENGINE_TRIES + 1):
        ok, err = _run_engine(cmd)
        if ok:
            break
        if attempt < ENGINE_TRIES and err == "stalled":
            print(f"  the film engine stopped responding — starting again ({attempt + 1}/{ENGINE_TRIES})", flush=True)
            continue
        sys.exit(f"film engine failed: {err}")
    if args.no_loudnorm:                    # the engine's sound is lossless PCM: encode it once, as AAC
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-nostats", "-v", "error", "-i", str(raw), "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(out_path)],
                       check=True)
        raw.unlink(missing_ok=True)
    else:
        print("loudness normalization → social-ready (-14 LUFS / -1 dBTP / LRA 11)")
        apply_loudnorm_two_pass(raw, out_path, preview=args.draft)
        raw.unlink(missing_ok=True)
    return plan.get("intro")



def _finish(edl: dict, L: Layout, out_path: Path) -> None:
    # snapshot of the cut this render was made from (status / deliver / FCPXML use it)
    snap = L.snapshot(out_path)
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_text(json.dumps(edl, ensure_ascii=False, indent=1))
    from .sheet import build as build_sheet
    (snap.parent / "cut_sheet.md").write_text(build_sheet(edl, out_path.stem), encoding="utf-8")
    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"\ndone: {out_path} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
