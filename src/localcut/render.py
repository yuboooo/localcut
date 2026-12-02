"""Render a video from an EDL.

Two renderers ([tools] renderer / --renderer):

  native (default when built) — the film engine `localcut-engine` (Swift: AVFoundation + Core Image +
  VideoToolbox) draws the film plan from `film.film_plan` — the exact plan and code the Mac app previews, so the
  export matches the preview frame for frame (picture, colour LUT, grain, zoom / window, graphics, subtitles,
  music ducking). The plan is kept next to the EDL as `film.json`; ffmpeg then only normalizes loudness
  (two-pass loudnorm, video stream copied).

  ffmpeg (fallback for Macs without the engine) — the older pipeline below:

  1. Per-segment extract with color grade + 30ms audio fades baked in
  2. Lossless -c copy concat into base.mp4
  3. If overlays or subtitles: single filter graph that overlays animations
     (with PTS shift so frame 0 lands at the overlay window start)
     and applies `subtitles` filter LAST → the output file

Optionally builds a master SRT from the per-source transcripts + EDL
output-timeline offsets, applies the proven force_style (2-word
UPPERCASE chunks, Helvetica 18 Bold, MarginV=35).

Usage:
    localcut render --draft [--cut main]     → renders/<cut>/<cut>-v<NNN>-draft.mp4 (numbered automatically)
    localcut render --final [--cut main]     → renders/<cut>/<cut>-v<NNN>-final.mp4
    localcut render --final --no-subtitles / --no-music / -o <path>
    localcut render --final --renderer ffmpeg   (force the fallback pipeline)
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

try:
    from .grade import get_preset, auto_grade_for_clip
except Exception:
    def get_preset(name: str) -> str:
        return ""

    def auto_grade_for_clip(video, start=0.0, duration=None, verbose=False):  # type: ignore
        return "eq=contrast=1.03:saturation=0.98", {}


# -------- Subtitle style (bold-overlay, proven at 1920×1080 and 1080×1920) --
#
# MarginV is NOT taste — it is a platform safe-zone rule.
# TikTok / IG Reels / Shorts UI (caption, username, music, right-rail actions)
# covers roughly the bottom ~25–30% of a 1080×1920 frame. Captions placed near
# the bottom edge get clipped or obscured by the UI. libass auto-scales the
# render canvas relative to PlayResY=288, so MarginV=90 lands the caption
# baseline roughly 30% up from the bottom on any aspect — clear of the UI on
# every major vertical-video platform. Do not drop this below ~75 without a
# specific reason.
SUB_FORCE_STYLE = (
    "FontName=Helvetica,FontSize=18,Bold=1,"
    "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BackColour=&H00000000,"
    "BorderStyle=1,Outline=2,Shadow=0,"
    "Alignment=2,MarginV=90"
)

# -------- Helpers ------------------------------------------------------------


def run(cmd: list[str], quiet: bool = False) -> None:
    if not quiet:
        print(f"  $ {' '.join(str(c) for c in cmd[:6])}{' …' if len(cmd) > 6 else ''}")
    subprocess.run(cmd, check=True)


# -------- Video encoder (Apple VideoToolbox hardware first) -------------------
#
# h264_videotoolbox runs on the Mac's media engine: several times faster than
# libx264 and leaves the CPU free. -q:v is VideoToolbox constant quality
# (0-100, higher = better). Set VIDEO_USE_ENCODER=x264 to force software x264
# (e.g. if a machine has no VideoToolbox). If VideoToolbox is unavailable it
# falls back to libx264 automatically.

import os
import functools

VT_QUALITY = {"final": "72", "preview": "62", "draft": "45", "composite": "75"}
X264_SETTINGS = {"final": ("fast", "20"), "preview": ("medium", "22"),
                 "draft": ("ultrafast", "28"), "composite": ("fast", "18")}


@functools.lru_cache(maxsize=1)
def _videotoolbox_available() -> bool:
    if os.environ.get("VIDEO_USE_ENCODER", "").lower() in {"x264", "libx264", "software"}:
        return False
    try:
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=256x256:d=0.1",
             "-c:v", "h264_videotoolbox", "-allow_sw", "0", "-f", "null", "-"],
            capture_output=True, text=True, timeout=30,
        )
        ok = r.returncode == 0
    except Exception:
        ok = False
    if not ok:
        print("  note: h264_videotoolbox unavailable, falling back to libx264")
    return ok


# Output settings for non-draft renders (set from CLI: --res / --codec).
OUTPUT = {"long": 1920, "short": 1080, "codec": "h264", "bitrate_mbps": 0}


def out_pix_fmt(mode: str) -> str:
    return "p010le" if OUTPUT["codec"] == "hevc" and mode != "draft" else "yuv420p"


def video_encoder_args(mode: str) -> list[str]:
    """Encoder args for mode in {final, preview, draft, composite}."""
    if OUTPUT["codec"] == "hevc" and mode != "draft" and _videotoolbox_available():
        common = ["-allow_sw", "0", "-profile:v", "main10", "-tag:v", "hvc1"]
        if mode == "composite":
            # the delivered encode: bitrate-controlled so film grain can't balloon the file
            # (~100 Mbps at 4K ≈ DJI master; scales with pixel count)
            mbps = OUTPUT["bitrate_mbps"] or (100 if OUTPUT["long"] >= 3840 else 30)
            return ["-c:v", "hevc_videotoolbox", "-b:v", f"{mbps}M", "-maxrate", f"{int(mbps * 1.4)}M",
                    "-bufsize", f"{mbps * 2}M", *common]
        q = {"final": "74", "preview": "62"}[mode]   # per-segment intermediates: quality mode
        return ["-c:v", "hevc_videotoolbox", "-q:v", q, *common]
    if _videotoolbox_available():
        return ["-c:v", "h264_videotoolbox", "-q:v", VT_QUALITY[mode],
                "-allow_sw", "0", "-profile:v", "high"]
    preset, crf = X264_SETTINGS[mode]
    return ["-c:v", "libx264", "-preset", preset, "-crf", crf]


def resolve_grade_filter(grade_field: str | None) -> str:
    """The EDL's 'grade' field can be a preset name, a raw ffmpeg filter, or 'auto'.

    Returns the filter string to embed into the per-segment -vf chain.
    For 'auto', returns the sentinel "__AUTO__" which is resolved per-segment.
    """
    if not grade_field:
        return ""
    if grade_field == "auto":
        return "__AUTO__"
    # Preset names are short identifiers, filter strings contain '=' or ','.
    if re.fullmatch(r"[a-zA-Z0-9_\-]+", grade_field):
        try:
            return get_preset(grade_field)
        except KeyError:
            print(f"warning: unknown preset '{grade_field}', using as raw filter")
            return grade_field
    return grade_field


def resolve_path(maybe_path: str, base: Path) -> Path:
    """Resolve a path that may be absolute or relative to `base`."""
    p = Path(maybe_path)
    if p.is_absolute():
        return p
    return (base / p).resolve()


def resolve_subtitles_path(maybe_path: str, edit_dir: Path) -> Path:
    """Resolve the EDL's subtitles path: relative to the EDL's directory, else the
    current directory (agents often write "edit/master.srt"). A missing file is an
    error: rendering on without it silently ships a video with no captions."""
    candidates = [resolve_path(maybe_path, edit_dir)]
    if not Path(maybe_path).is_absolute():
        candidates.append(Path(maybe_path).resolve())
    for c in candidates:
        if c.exists():
            return c
    tried = ", ".join(str(c) for c in candidates)
    sys.exit(f"subtitles file in EDL not found (tried {tried}). Fix the path or pass --no-subtitles.")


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
# Fix: detect HDR via color_transfer and prepend a zscale+tonemap chain to the
# vf graph so the output is clean Rec.709 SDR.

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


def is_portrait_source(video: Path) -> bool:
    """Return True if the displayed video is portrait, including rotation."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries",
             "stream=width,height:stream_side_data=rotation",
             "-of", "json", str(video)],
            capture_output=True, text=True, check=True,
        )
        streams = json.loads(out.stdout).get("streams") or []
        if not streams:
            return False
        stream = streams[0]
        w, h = int(stream["width"]), int(stream["height"])

        # ffmpeg autorotates display-matrix side data before applying filters.
        # Swap coded dimensions for quarter-turns so the scale axis is selected
        # from the dimensions the filter actually sees. A plain metadata tag is
        # intentionally ignored because it does not guarantee autorotation.
        rotation = 0
        for side_data in stream.get("side_data_list") or []:
            if side_data.get("rotation") is not None:
                rotation = side_data["rotation"]
                break
        if int(round(float(rotation))) % 360 in (90, 270):
            w, h = h, w
        return h > w
    except (
        subprocess.CalledProcessError,
        json.JSONDecodeError,
        OSError,
        OverflowError,
        KeyError,
        TypeError,
        ValueError,
    ):
        return False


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


def probe_source_fps(video: Path) -> str | None:
    """Return an ffmpeg-ready source rate, preferring the average frame rate.

    ``avg_frame_rate`` represents the observed average and is the better default
    for variable-frame-rate inputs. ``r_frame_rate`` remains a fallback for
    streams where the average is unavailable. Values are normalized to an exact
    rational so rates such as ``30000/1001`` survive without rounding.
    """
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=avg_frame_rate,r_frame_rate",
             "-of", "json", str(video)],
            capture_output=True, text=True, check=True,
        )
        streams = json.loads(out.stdout).get("streams") or []
        if not streams:
            return None
        for field in ("avg_frame_rate", "r_frame_rate"):
            value = streams[0].get(field)
            if value and value != "0/0":
                try:
                    return parse_fps(value)
                except argparse.ArgumentTypeError:
                    continue
    except (subprocess.CalledProcessError, json.JSONDecodeError, OSError):
        return None
    return None


# -------- Per-segment extraction (Rule 2 + Rule 3) --------------------------


def zoom_keys(zoom) -> list[tuple[float, float, float, float]]:
    """Cut-list `zoom`: keyframes [t, cx, cy, scale] — t in seconds from the segment's start (output time),
    (cx, cy) the point to centre on as a fraction of the frame (0.5, 0.5 = middle), scale ≥ 1 (2 = twice as big).
    Between keyframes the camera eases (smoothstep); before the first / after the last it holds."""
    keys = []
    for k in zoom or []:
        t, cx, cy, sc = (float(x) for x in k)
        keys.append((max(0.0, t), min(1.0, max(0.0, cx)), min(1.0, max(0.0, cy)), max(1.0, sc)))
    return sorted(keys)


def _zoom_expr(keys, i: int, var: str = "t") -> str:
    """An ffmpeg expression for component i (1 cx, 2 cy, 3 scale) of the zoom at time `var`."""
    expr = f"{keys[-1][i]:.5f}"
    for (t0, *a), (t1, *b) in reversed(list(zip(keys, keys[1:]))):
        v0, v1 = a[i - 1], b[i - 1]
        d = max(1e-3, t1 - t0)
        u = f"(({var}-{t0:.4f})/{d:.4f})"
        seg = f"{v0:.5f}+({v1 - v0:.5f})*{u}*{u}*(3-2*{u})"
        expr = f"if(lt({var},{t1:.4f}),{seg},{expr})"
    return f"if(lt({var},{keys[0][0]:.4f}),{keys[0][i]:.5f},{expr})"


def zoom_filter(zoom, cw: int, ch: int) -> str:
    """Scale to cover the canvas × the zoom, per frame, then crop the canvas around the zoom centre."""
    keys = zoom_keys(zoom)
    S, CX, CY = _zoom_expr(keys, 3), _zoom_expr(keys, 1), _zoom_expr(keys, 2)
    cover = f"max({cw}/iw,{ch}/ih)*({S})"
    return (f"scale=w='2*trunc(iw*{cover}/2)':h='2*trunc(ih*{cover}/2)':eval=frame:flags=bicubic,"
            f"crop={cw}:{ch}:x='clip(({CX})*iw-{cw}/2,0,iw-{cw})':y='clip(({CY})*ih-{ch}/2,0,ih-{ch})'")


def window_spec(folder: str | Path, edit_dir: Path) -> tuple[Path, list[float]]:
    """A `window` presentation folder: frame.png (the backdrop with a transparent rounded hole, shadow and edge
    baked in, drawn at 1920x1080) + window.json {"rect": [x, y, w, h]} (the hole, in 1920x1080 pixels)."""
    d = resolve_path(str(folder), edit_dir)
    frame, meta = d / "frame.png", d / "window.json"
    if not frame.exists() or not meta.exists():
        raise SystemExit(f"window: {d} needs frame.png and window.json")
    return frame, [float(v) for v in json.loads(meta.read_text())["rect"]]


def window_filter(frame: Path, rect: list[float], cw: int, ch: int) -> str:
    """Shrink the (canvas-sized) picture into the window rect and lay the frame (backdrop with a hole) on top."""
    k = cw / 1920
    x, y, w, h = (int(round(v * k / 2) * 2) for v in rect)
    f = str(frame).replace("\\", "\\\\").replace("'", "\\'").replace(":", "\\:")
    return (f"scale={w}:{h}:flags=lanczos,pad={cw}:{ch}:{x}:{y}:color=black[_win];"
            f"movie=filename='{f}':loop=0,scale={cw}:{ch},format=rgba,setpts=N/(30*TB)[_frm];"
            f"[_win][_frm]overlay=0:0:shortest=1")


def extract_segment(
    source: Path,
    seg_start: float,
    duration: float,
    grade_filter: str,
    out_path: Path,
    preview: bool = False,
    draft: bool = False,
    rate: str | None = None,
    speed: float = 1.0,
    gain_db: float = 0.0,
    hold_end: float = 0.0,
    mute: bool = False,
    fit: str | None = None,
    canvas: tuple[int, int] | None = None,
    zoom: list | None = None,
    window: tuple[Path, list[float]] | None = None,
) -> None:
    """Extract a cut range as its own MP4 with grade + 30ms audio fades baked in.

    Optional per-range controls (EDL range fields of the same name):
      speed     >1 = faster (timelapse / compress a process), <1 = slow motion
      gain_db   source audio gain (e.g. -10 to tuck wind under music)
      hold_end  freeze the last frame for N seconds (audio continues as silence)
      mute      drop source audio (silence of the same length)
      fit       "blur": put the source centred on a canvas of the timeline's
                orientation with a blurred, darkened copy of itself behind it
                (vertical phone clips in a 16:9 video, or vice versa).
                "crop": scale to cover the canvas and centre-crop.
                "black": centred on a black background (pillarbox / letterbox).
      zoom      camera moves inside the shot: keyframes [t, cx, cy, scale] (see zoom_keys) — punch in on a
                detail, pan, pull back out. Fills the canvas (like "crop") while it applies.
      window    (frame.png, rect) from window_spec: the picture (after zoom) sits in a rounded window on a
                designed backdrop instead of filling the screen.

    `-ss` before `-i` for fast accurate seeking. Scale to 1080p from 4K.
    Portrait sources (height > width) are scaled by height to preserve orientation.

    Quality ladder (VideoToolbox hardware; libx264 fallback in parentheses):
      - final (default): 1080p VT q72  (x264 fast CRF 20)
      - preview:         1080p VT q62  (x264 medium CRF 22) — evaluable for QC
      - draft:           720p  VT q45  (x264 ultrafast CRF 28) — cut-point check only
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)

    portrait = is_portrait_source(source)
    if draft:
        scale = "scale=-2:1280" if portrait else "scale=1280:-2"
    else:
        L = OUTPUT["long"]
        scale = f"scale=-2:{L}" if portrait else f"scale={L}:-2"

    vf_parts: list[str] = []
    if is_hdr_source(source):
        vf_parts.append(TONEMAP_CHAIN)
    if speed != 1.0:
        vf_parts.append(f"setpts=PTS/{speed:.6f}")
    if window and canvas and not zoom and fit is None:
        fit = "crop"                                   # the window holds a canvas-shaped picture
    if zoom and canvas:
        vf_parts.append(zoom_filter(zoom, *canvas))
    elif fit in ("blur", "crop", "black") and canvas:
        cw, ch = canvas
        if fit == "black":
            # pad AFTER the grade, or a lifting grade (night) turns the bars grey
            vf_parts.append(f"scale=-2:{ch}:force_original_aspect_ratio=decrease")
            post_grade_pad = f"pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
        elif fit == "crop":
            vf_parts.append(f"scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch}")
        else:
            vf_parts.append(
                f"split[_fg][_bg];"
                f"[_bg]scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch},"
                f"boxblur=luma_radius={max(8, ch // 27)}:luma_power=2,eq=brightness=-0.08:saturation=0.8[_b];"
                f"[_fg]scale=-2:{ch}[_f];[_b][_f]overlay=(W-w)/2:0,setsar=1")
    else:
        vf_parts.append(scale)
    if grade_filter:
        vf_parts.append(grade_filter)
    if fit == "black" and canvas:
        vf_parts.append(post_grade_pad)
    if window and canvas:
        vf_parts.append(window_filter(window[0], window[1], *canvas))
    out_dur = duration / speed + hold_end
    if hold_end > 0:
        vf_parts.append(f"tpad=stop_mode=clone:stop_duration={hold_end:.3f}")
    vf = ",".join(vf_parts)

    # 30ms audio fades at both edges (Rule 3) — prevent pops
    af_parts: list[str] = []
    if speed != 1.0:
        t = speed
        while t > 2.0:
            af_parts.append("atempo=2.0")
            t /= 2.0
        while t < 0.5:
            af_parts.append("atempo=0.5")
            t /= 0.5
        af_parts.append(f"atempo={t:.6f}")
    if mute:
        af_parts.append("volume=0")
    elif gain_db:
        af_parts.append(f"volume={gain_db:.2f}dB")
        if gain_db > 0:   # boosted ambience: catch transients before they clip
            af_parts.append("alimiter=limit=0.5:attack=3:release=60:level=disabled")
    if hold_end > 0:
        af_parts.append(f"apad=whole_dur={out_dur:.3f}")
    fade_out_start = max(0.0, out_dur - 0.03)
    af_parts.append(f"afade=t=in:st=0:d=0.03,afade=t=out:st={fade_out_start:.3f}:d=0.03")
    af = ",".join(af_parts)
    duration_in = duration

    enc_mode = "draft" if draft else ("preview" if preview else "final")

    # Frame rate: use the rate the caller resolved once for the whole render
    # (every segment must share it — concat -c copy in Rule 2 requires a uniform
    # frame rate). When called standalone with no rate, preserve this source's
    # own rate; fall back to 24 only if it can't be probed.
    out_rate = rate if rate is not None else (probe_source_fps(source) or "24")

    # Sources without an audio track (timelapses, some drones) must still yield an
    # audio stream of the right length, or the -c copy concat shifts every later
    # segment's audio forward (A/V desync after the first silent clip).
    has_audio = bool(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
         "-of", "csv=p=0", str(source)], capture_output=True, text=True).stdout.strip())
    if not has_audio:
        af = f"apad=whole_dur={out_dur:.3f}"
    silent_in = [] if has_audio else ["-f", "lavfi", "-t", f"{out_dur:.3f}",
                                      "-i", "anullsrc=r=48000:cl=stereo"]
    audio_map = [] if has_audio else ["-map", "0:v:0", "-map", "1:a:0"]

    cmd = [
        "ffmpeg", "-y",
        "-ss", f"{seg_start:.3f}",
        "-t", f"{duration_in:.3f}",
        "-i", str(source),
        *silent_in,
        *audio_map,
        "-t", f"{out_dur:.3f}",
        "-frames:v", str(max(1, round(out_dur * float(Fraction(out_rate))))),
        "-vf", vf,
        "-af", af,
        *video_encoder_args(enc_mode),
        "-pix_fmt", out_pix_fmt(enc_mode), "-r", out_rate,
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def range_out_duration(r: dict) -> float:
    """Length of an EDL range on the OUTPUT timeline (speed + freeze aware)."""
    return (float(r["end"]) - float(r["start"])) / float(r.get("speed", 1.0)) + float(r.get("hold_end", 0.0))


def extract_all_segments(
    edl: dict,
    edit_dir: Path,
    preview: bool,
    draft: bool = False,
    fps: str | None = None,
) -> list[Path]:
    """Extract every EDL range into work/clips/<cut>-<mode>/seg_NN_<source>.mp4.
    Returns the ordered list of segment paths.

    If the EDL `grade` is "auto", analyze each segment range with
    `auto_grade_for_clip` and apply a per-segment subtle correction.
    Otherwise, apply the same preset/raw filter to every segment.
    """
    resolved = resolve_grade_filter(edl.get("grade"))
    is_auto = resolved == "__AUTO__"
    clips_dir = Layout(edit_dir).clips(edl.get("cut", DEFAULT_CUT),
                                       "draft" if draft else ("preview" if preview else "final"))
    clips_dir.mkdir(parents=True, exist_ok=True)

    ranges = edl["ranges"]
    sources = edl["sources"]

    # Resolve ONE output frame rate for the entire render and apply it to every
    # segment. The lossless concat (Rule 2, `-c copy`) requires all segments to
    # share a frame rate; probing per-segment would diverge for multi-source
    # EDLs that mix rates (e.g. a 30fps and a 60fps source) and break the concat.
    # Explicit --fps wins; otherwise preserve the first source's rate.
    if fps is not None:
        out_rate = parse_fps(str(fps))
    elif ranges:
        first_src = resolve_path(sources[ranges[0]["source"]], edit_dir)
        out_rate = probe_source_fps(first_src) or "24"
    else:
        out_rate = "24"

    seg_paths: list[Path] = []
    print(f"extracting {len(ranges)} segment(s) → {clips_dir.name}/  @ {out_rate} fps"
          f"{' (forced)' if fps is not None else ' (from source)'}")
    if is_auto:
        print("  (auto-grade per segment: analyzing each range)")
    for i, r in enumerate(ranges):
        src_name = r["source"]
        src_path = resolve_path(sources[src_name], edit_dir)
        start = float(r["start"])
        end = float(r["end"])
        duration = end - start
        out_path = clips_dir / f"seg_{i:02d}_{src_name}.mp4"

        # canvas = orientation of the FIRST range's source (the timeline's orientation)
        tl_portrait = is_portrait_source(resolve_path(sources[ranges[0]["source"]], edit_dir))
        long_side = 1280 if draft else OUTPUT["long"]
        short_side = 720 if draft else OUTPUT["short"]
        canvas = (short_side, long_side) if tl_portrait else (long_side, short_side)
        fit = r.get("fit")
        if fit is None and is_portrait_source(src_path) != tl_portrait:
            fit = "blur"   # never let a mismatched-orientation clip break the concat
        if "grade" in r:
            seg_filter = resolve_grade_filter(r["grade"])
        elif is_auto:
            seg_filter, _stats = auto_grade_for_clip(src_path, start=start, duration=duration, verbose=False)
        else:
            seg_filter = resolved

        note = r.get("beat") or r.get("note") or ""
        print(f"  [{i:02d}] {src_name}  {start:7.2f}-{end:7.2f}  ({duration:5.2f}s)  {note}")
        if is_auto:
            print(f"        grade: {seg_filter or '(none)'}")
        extract_segment(src_path, start, duration, seg_filter, out_path, preview=preview, draft=draft,
                        rate=out_rate, speed=float(r.get("speed", 1.0)), gain_db=float(r.get("gain_db", 0.0)),
                        hold_end=float(r.get("hold_end", 0.0)), mute=bool(r.get("mute", False)),
                        fit=fit, canvas=canvas, zoom=r.get("zoom"),
                        window=window_spec(r["window"], edit_dir) if r.get("window") else None)
        seg_paths.append(out_path)

    return seg_paths


# -------- Lossless concat ----------------------------------------------------


def concat_segments(segment_paths: list[Path], out_path: Path, edit_dir: Path) -> None:
    """Lossless concat via the concat demuxer. No re-encode."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    concat_list = Layout(edit_dir).tmp / f"concat_{out_path.stem}.txt"
    concat_list.parent.mkdir(parents=True, exist_ok=True)
    concat_list.write_text("".join(f"file '{p.resolve()}'\n" for p in segment_paths))

    cmd = [
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0",
        "-i", str(concat_list),
        "-c", "copy",
        "-movflags", "+faststart",
        str(out_path),
    ]
    print(f"concat → {out_path.name}")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    concat_list.unlink(missing_ok=True)


# -------- Master SRT (Rule 5) ------------------------------------------------


PUNCT_BREAK = set(".,!?;:") | set("，。！？；：、…")


def _is_cjk(ch: str) -> bool:
    o = ord(ch)
    return 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF


def join_words(parts: list[str]) -> str:
    """Join caption words: a space between Latin words, none between CJK ones
    (so Chinese reads 大家好 not 大 家 好; mixed 这里的 sunset 特别 keeps its spaces)."""
    out = ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if out and not (_is_cjk(out[-1]) and _is_cjk(p[0])):
            out += " "
        out += p
    return out


def _srt_timestamp(seconds: float) -> str:
    total_ms = int(round(seconds * 1000))
    h, rem = divmod(total_ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _words_in_range(transcript: dict, t_start: float, t_end: float) -> list[dict]:
    out: list[dict] = []
    for w in transcript.get("words", []):
        if w.get("type") != "word":
            continue
        ws = w.get("start")
        we = w.get("end")
        if ws is None or we is None:
            continue
        if we <= t_start or ws >= t_end:
            continue
        out.append(w)
    return out


CHUNK_WORDS = 2         # target words per cue
CHUNK_MAX_WORDS = 3     # a too-short chunk may grow to this many words
CHUNK_MIN_S = 0.35      # a cue shorter than this reads as a flash
CHUNK_PAUSE_S = 0.3     # a gap this long between words ends the cue


def chunk_words(words: list[dict]) -> list[list[dict]]:
    """Group transcript words into caption cues.

    A cue closes on trailing punctuation or on a pause before the next word.
    Otherwise it closes at CHUNK_WORDS words, unless it would be on screen for
    less than CHUNK_MIN_S; then it takes up to CHUNK_MAX_WORDS words. So
    "does | is" across a pause stays split, and fast "what a" does not flash.
    """
    words = [w for w in words if (w.get("text") or "").strip()]
    chunks: list[list[dict]] = []
    current: list[dict] = []
    for i, w in enumerate(words):
        current.append(w)
        text = w["text"].strip()
        nxt = words[i + 1] if i + 1 < len(words) else None
        gap = (nxt["start"] - w["end"]) if nxt else 0.0
        dur = w["end"] - current[0]["start"]
        if (
            nxt is None
            or text[-1] in PUNCT_BREAK
            or gap >= CHUNK_PAUSE_S
            or len(current) >= CHUNK_MAX_WORDS
            or (len(current) >= CHUNK_WORDS and dur >= CHUNK_MIN_S)
        ):
            chunks.append(current)
            current = []
    return chunks


def build_master_srt(edl: dict, edit_dir: Path, out_path: Path) -> None:
    """Build an output-timeline SRT from per-source transcripts.

    - phrase-aware ~2-word chunks (see chunk_words)
    - UPPERCASE text
    - Output times computed as word.start - segment_start + segment_offset
    """
    transcripts_dir = Layout(edit_dir).transcripts
    sources = edl["sources"]

    entries: list[tuple[float, float, str]] = []
    seg_offset = 0.0

    for r in edl["ranges"]:
        src_name = r["source"]
        seg_start = float(r["start"])
        seg_end = float(r["end"])
        seg_duration = range_out_duration(r)

        tr_path = transcripts_dir / f"{src_name}.json"
        if not tr_path.exists():
            print(f"  no transcript for {src_name}, skipping captions for this segment")
            seg_offset += seg_duration
            continue

        transcript = json.loads(tr_path.read_text())
        words_in_seg = _words_in_range(transcript, seg_start, seg_end)

        for chunk in chunk_words(words_in_seg):
            local_start = max(seg_start, chunk[0].get("start", seg_start))
            local_end = min(seg_end, chunk[-1].get("end", seg_end))
            out_start = max(0.0, local_start - seg_start) + seg_offset
            out_end = max(0.0, local_end - seg_start) + seg_offset
            if out_end <= out_start:
                out_end = out_start + 0.4
            text = join_words([(w.get("text") or "") for w in chunk])
            text = re.sub(r"\s+", " ", text).strip()
            # Strip trailing punctuation for cleaner uppercase look
            text = text.rstrip(",;:，；：、。")
            text = text.upper()
            entries.append((out_start, out_end, text))

        seg_offset += seg_duration

    # Sort and write as SRT
    entries.sort(key=lambda e: e[0])
    lines: list[str] = []
    for i, (a, b, t) in enumerate(entries, start=1):
        lines.append(str(i))
        lines.append(f"{_srt_timestamp(a)} --> {_srt_timestamp(b)}")
        lines.append(t)
        lines.append("")
    out_path.write_text("\n".join(lines))
    print(f"master SRT → {out_path.name} ({len(entries)} cues)")


# -------- Loudness normalization (social-ready audio) -----------------------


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


def apply_loudnorm_two_pass(
    input_path: Path,
    output_path: Path,
    preview: bool = False,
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
                      "alimiter=limit=0.89:attack=1:release=50:level=disabled")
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
        return apply_loudnorm_two_pass(input_path, output_path, preview=True)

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
        "alimiter=limit=0.89:attack=1:release=50:level=disabled"   # safety: never above ~-1 dBFS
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


# -------- Final compositing (Rule 1 + Rule 4) -------------------------------


def build_final_composite(
    base_path: Path,
    overlays: list[dict],
    subtitles_path: Path | None,
    out_path: Path,
    edit_dir: Path,
) -> None:
    """Final pass: base → overlays (PTS-shifted) → subtitles LAST → out.

    If there are no overlays and no subtitles, just copy base to out.
    """
    has_overlays = bool(overlays)
    has_subs = subtitles_path is not None and subtitles_path.exists()

    if not has_overlays and not has_subs:
        # Nothing to do — just rename/copy base to final name
        run(["ffmpeg", "-y", "-i", str(base_path), "-c", "copy", str(out_path)], quiet=True)
        return

    inputs: list[str] = ["-i", str(base_path)]
    for ov in overlays:
        ov_path = resolve_path(ov["file"], edit_dir)
        if ov_path.is_dir():                                   # PNG frames 0001.png … (transparent)
            inputs += ["-framerate", str(ov.get("fps", 30)), "-i", str(ov_path / "%04d.png")]
        elif ov_path.suffix.lower() in (".png", ".jpg", ".jpeg"):
            inputs += ["-loop", "1", "-t", f"{float(ov['duration']):.3f}", "-i", str(ov_path)]
        else:
            inputs += ["-i", str(ov_path)]

    filter_parts: list[str] = []
    # Each overlay: PTS-shift so its frame 0 lands at start_in_output, scale to the base frame (drafts are 720p,
    # finals full size), then composite it during its window.
    current = "[0:v]"
    bw, bh = (OUTPUT["long"], OUTPUT["short"])
    if has_overlays:
        probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                                "-of", "csv=p=0", str(base_path)], capture_output=True, text=True).stdout.strip()
        if "," in probe:
            bw, bh = (int(x) for x in probe.split(",")[:2])
    for idx, ov in enumerate(overlays, start=1):
        t = float(ov["start_in_output"])
        end = t + float(ov["duration"])
        filter_parts.append(f"[{idx}:v]format=rgba,scale={bw}:{bh},setpts=PTS-STARTPTS+{t}/TB[a{idx}]")
        hf = 0.5 / 29.97                                   # half a frame: windows meet at frame centres, no gaps
        filter_parts.append(f"{current}[a{idx}]overlay=enable='gte(t,{t - hf:.4f})*lt(t,{end - hf:.4f})':eof_action=pass[v{idx}]")
        current = f"[v{idx}]"

    # Subtitles LAST — Rule 1
    if has_subs:
        subs_abs = str(subtitles_path.resolve()).replace(":", r"\:").replace("'", r"\'")
        if subtitles_path.suffix.lower() == ".ass":
            # .ass carries its own styles (fonts, sizes, positions) — don't override them
            filter_parts.append(f"{current}ass='{subs_abs}'[outv]")
        else:
            filter_parts.append(
                f"{current}subtitles='{subs_abs}':force_style='{SUB_FORCE_STYLE}'[outv]"
            )
        out_label = "[outv]"
    else:
        # Rename the last overlay output to [outv] for consistency
        if has_overlays:
            filter_parts.append(f"{current}null[outv]")
            out_label = "[outv]"
        else:
            out_label = "[0:v]"

    filter_complex = ";".join(filter_parts)

    cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", out_label,
        "-map", "0:a",
        *video_encoder_args("composite"),
        "-pix_fmt", out_pix_fmt("composite"),
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(out_path),
    ]
    print(f"compositing → {out_path.name}")
    print(f"  overlays: {len(overlays)}, subtitles: {'yes' if has_subs else 'no'}")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


# -------- Music bed with transcript-driven ducking ----------------------------
#
# EDL:
#   "music": {"file": "music/Fretless.mp3", "start": 0.67,   # where in the song output t=0 lands
#             "gain_db": -6,        # bed level when nobody talks (relative to the file)
#             "duck_db": -20,       # bed level under speech
#             "attack": 0.25, "release": 0.6,   # ramp times (s)
#             "fade_in": 0.5, "fade_out": 3.0,
#             "extra_duck": [[t0, t1], ...],    # more output-time spans to duck
#             "no_duck": [[t0, t1], ...],       # spans where speech must NOT duck the bed
#             "quiet": [[t0, t1, -40], ...]}    # force the bed down to a level (hear ambience)
# Speech spans come from the transcripts of every kept range (speed 1, not muted),
# mapped onto the output timeline. Ducking from the transcript instead of a
# sidechain means wind / background noise never pumps the music.


def speech_spans(edl: dict, edit_dir: Path) -> list[tuple[float, float]]:
    spans: list[tuple[float, float]] = []
    off = 0.0
    tdir = Layout(edit_dir).transcripts
    for r in edl["ranges"]:
        dur = range_out_duration(r)
        sp = float(r.get("speed", 1.0))
        tp = tdir / f"{r['source']}.json"
        if sp == 1.0 and not r.get("mute") and float(r.get("gain_db", 0)) > -15 and tp.exists():
            a, b = float(r["start"]), float(r["end"])
            for w in json.loads(tp.read_text()).get("words", []):
                if w.get("type") != "word":
                    continue
                ws, we = float(w["start"]), float(w["end"])
                if we <= a or ws >= b:
                    continue
                spans.append((off + max(ws, a) - a, off + min(we, b) - a))
        off += dur
    spans.sort()
    merged: list[list[float]] = []
    for a, b in spans:  # merge words closer than 0.6 s into one span
        if merged and a - merged[-1][1] < 0.6:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def mix_music(video_in: Path, edl: dict, edit_dir: Path, out_path: Path) -> None:
    import numpy as np
    import wave

    m = edl["music"]
    music = resolve_path(m["file"], edit_dir)
    sr = 48000
    total = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video_in)],
        capture_output=True, text=True, check=True).stdout.strip())
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{float(m.get('start', 0)):.3f}", "-t", f"{total:.3f}",
         "-i", str(music), "-f", "f32le", "-ac", "2", "-ar", str(sr), "-"],
        capture_output=True, check=True).stdout
    if not raw:
        raise SystemExit(f"could not decode music: {music}")
    y = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).copy()
    n = int(total * sr)
    if len(y) < n and m.get("loop", True):
        # film longer than the song: cross-fade back to an earlier bar and keep going
        loop_at = float(m.get("loop_from", 0.0))          # output time to jump back to (0 = song start)
        xf = int(float(m.get("loop_crossfade", 3.0)) * sr)
        src = y.copy()
        seg = src[int(loop_at * sr):]
        while len(y) < n and len(seg) > xf:
            ramp = np.linspace(0, 1, xf, dtype=np.float32)[:, None]
            tail = y[-xf:] * (1 - ramp) + seg[:xf] * ramp
            y = np.vstack([y[:-xf], tail, seg[xf:]])
    if len(y) < n:
        y = np.vstack([y, np.zeros((n - len(y), 2), np.float32)])
    y = y[:n]

    # control curve at 100 Hz
    cr = 100
    k = int(total * cr) + 1
    t = np.arange(k) / cr
    gain_db = np.full(k, float(m.get("gain_db", -6.0)))
    duck = float(m.get("duck_db", -20.0))
    spans = speech_spans(edl, edit_dir) + [tuple(x) for x in m.get("extra_duck", [])]
    no_duck = [tuple(x) for x in m.get("no_duck", [])]
    att, rel = float(m.get("attack", 0.25)), float(m.get("release", 0.6))
    target = np.zeros(k, bool)
    for a, b in spans:
        if any(a >= x and b <= y2 for x, y2 in no_duck):
            continue
        target[(t >= a - att) & (t <= b + rel)] = True
    gain_db[target] = duck
    for a, b, db in m.get("quiet", []):     # [t0, t1, dB]: hold the bed down (e.g. to hear wildlife)
        sel = (t >= a) & (t <= b)
        gain_db[sel] = np.minimum(gain_db[sel], float(db))
    # smooth transitions
    win = max(1, int(att * cr))
    gain_db = np.convolve(np.pad(gain_db, (win, win), mode="edge"), np.ones(2 * win + 1) / (2 * win + 1), "valid")[:k]
    g = 10 ** (gain_db / 20)
    fi, fo = float(m.get("fade_in", 0.5)), float(m.get("fade_out", 3.0))
    end = float(m["end_at"]) if m.get("end_at") is not None else total
    g *= np.clip(t / max(fi, 1e-3), 0, 1) * np.clip((min(end, total) - t) / max(fo, 1e-3), 0, 1)
    env = np.interp(np.arange(n) / sr, t, g).astype(np.float32)
    y *= env[:, None]

    Layout(edit_dir).tmp.mkdir(parents=True, exist_ok=True)
    bed = Layout(edit_dir).tmp / "music_bed.wav"
    pcm = (np.clip(y, -1, 1) * 32767).astype("<i2")
    with wave.open(str(bed), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    (Layout(edit_dir).tmp / "music_duck_spans.json").write_text(json.dumps(spans, indent=0))

    cmd = ["ffmpeg", "-y", "-i", str(video_in), "-i", str(bed),
           "-filter_complex", "[0:a]aresample=48000[d];[d][1:a]amix=inputs=2:duration=first:normalize=0[a]",
           "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k",
           "-movflags", "+faststart", str(out_path)]
    print(f"music bed → {music.name} (start {m.get('start', 0)}s, bed {m.get('gain_db', -6)} dB, "
          f"duck {duck} dB over {len(spans)} speech spans)")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    bed.unlink(missing_ok=True)


# -------- Main ---------------------------------------------------------------


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Render a video from an EDL")
    ap.add_argument("edl", type=Path, help="Path to edl.json")
    ap.add_argument("-o", "--output", type=Path, required=True, help="Output video path")
    ap.add_argument(
        "--preview",
        action="store_true",
        help="Preview mode: 1080p, medium, CRF 22 — evaluable for QC, faster than final.",
    )
    ap.add_argument(
        "--draft",
        action="store_true",
        help="Draft mode: 720p, ultrafast, CRF 28 — cut-point verification only.",
    )
    ap.add_argument(
        "--build-subtitles",
        action="store_true",
        help="Build master.srt from transcripts + EDL offsets before compositing",
    )
    ap.add_argument(
        "--no-subtitles",
        action="store_true",
        help="Skip subtitles even if the EDL references one",
    )
    ap.add_argument("--res", type=int, choices=[1080, 2160], default=1080,
                    help="Final/preview output height for landscape (1080 = 1920x1080, 2160 = 3840x2160 4K).")
    ap.add_argument("--bitrate", type=int, default=0, help="Delivered HEVC bitrate in Mbps (0 = auto).")
    ap.add_argument("--codec", choices=["h264", "hevc"], default="h264",
                    help="Final/preview codec. hevc = HEVC Main10 10-bit (VideoToolbox), matches DJI/iPhone masters.")
    ap.add_argument(
        "--no-music",
        action="store_true",
        help="Skip the EDL music bed (e.g. to export a no-BGM version for in-app music).",
    )
    ap.add_argument(
        "--no-loudnorm",
        action="store_true",
        help="Skip audio loudness normalization. Default is on (-14 LUFS, -1 dBTP, LRA 11).",
    )
    ap.add_argument("--renderer", choices=["auto", "native", "ffmpeg"], default=None,
                    help="native = the film engine the Mac app previews with (what you see is what you get); "
                         "ffmpeg = the older pipeline. Default: [tools] renderer in config (auto = native if built).")
    ap.add_argument(
        "--fps",
        type=parse_fps,
        default=None,
        help="Output frame rate. Default: preserve the source's frame rate "
             "(falls back to 24 if it can't be probed). Pass e.g. --fps 30 or "
             "--fps 30000/1001 to force.",
    )
    args = ap.parse_args(argv)

    OUTPUT["long"], OUTPUT["short"] = (3840, 2160) if args.res == 2160 else (1920, 1080)
    OUTPUT["codec"] = args.codec
    OUTPUT["bitrate_mbps"] = args.bitrate
    edl_path = args.edl.resolve()
    if not edl_path.exists():
        sys.exit(f"edl not found: {edl_path}")

    edl = json.loads(edl_path.read_text())
    edit_dir = find_edit_dir(edl_path.parent)
    L = Layout(edit_dir)
    L.tmp.mkdir(parents=True, exist_ok=True)
    out_path = args.output.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    from . import config as C
    cfg = C.load(edit_dir)
    renderer = args.renderer or cfg["tools"].get("renderer", "auto")
    engine = C.engine_path(cfg)
    if renderer == "native" and not engine:
        sys.exit("the film engine isn't built — run: app/build.sh --install  (or pass --renderer ffmpeg)")
    if renderer in ("auto", "native") and engine:
        render_native(engine, edl, L, cfg, out_path, args)
        _finish(edl, L, out_path)
        return
    print("renderer: ffmpeg (the film engine isn't built — the preview may differ slightly)" if renderer == "auto"
          else "renderer: ffmpeg")

    # 1. Extract per-segment (auto-grade per range if EDL grade is "auto")
    segment_paths = extract_all_segments(
        edl, edit_dir, preview=args.preview, draft=args.draft, fps=args.fps
    )

    # 2. Concat → base
    base_path = L.tmp / f"base_{out_path.stem}.mp4"
    concat_segments(segment_paths, base_path, edit_dir)

    # 3. Subtitles: build if requested, resolve final path
    subs_path: Path | None = None
    if not args.no_subtitles:
        if args.build_subtitles:
            subs_path = L.plan_dir(edl.get("cut", DEFAULT_CUT)) / "subs.srt"
            build_master_srt(edl, edit_dir, subs_path)
        elif edl.get("subtitles"):
            subs_path = resolve_subtitles_path(edl["subtitles"], edit_dir)

    # 4. Composite (overlays + subtitles LAST) → intermediate (pre-loudnorm) path
    overlays = edl.get("overlays") or []
    if edl.get("music") and not args.no_music:
        pre_music = L.tmp / f"{out_path.stem}.premusic.mp4"
        build_final_composite(base_path, overlays, subs_path, pre_music, edit_dir)
        with_music = L.tmp / f"{out_path.stem}.music.mp4"
        mix_music(pre_music, edl, edit_dir, with_music)
        pre_music.unlink(missing_ok=True)
        if args.no_loudnorm:
            with_music.replace(out_path)
        else:
            print("loudness normalization → social-ready (-14 LUFS / -1 dBTP / LRA 11)")
            apply_loudnorm_two_pass(with_music, out_path, preview=args.draft)
            with_music.unlink(missing_ok=True)
    elif args.no_loudnorm:
        # Composite directly to final output
        build_final_composite(base_path, overlays, subs_path, out_path, edit_dir)
    else:
        # Composite to a temp file, then run loudnorm → final output
        tmp_composite = L.tmp / f"{out_path.stem}.prenorm.mp4"
        build_final_composite(base_path, overlays, subs_path, tmp_composite, edit_dir)
        print("loudness normalization → social-ready (-14 LUFS / -1 dBTP / LRA 11)")
        apply_loudnorm_two_pass(tmp_composite, out_path, preview=args.draft)
        tmp_composite.unlink(missing_ok=True)

    base_path.unlink(missing_ok=True)
    _finish(edl, L, out_path)


def render_native(engine: str, edl: dict, L: Layout, cfg: dict, out_path: Path, args) -> None:
    """Render with the film engine: the same composition the Mac app previews (picture, colour, graphics,
    subtitles, sound), hardware-encoded; then the usual two-pass loudness normalization."""
    from .film import film_plan
    portrait = cfg["output"].get("orientation") == "portrait"
    long_, short = (1280, 720) if args.draft else (OUTPUT["long"], OUTPUT["short"])
    size = (short, long_) if portrait else (long_, short)
    fps = args.fps or str(cfg["output"].get("fps", "30000/1001"))
    plan = film_plan(L, edl, size, fps=fps, music=not args.no_music)
    if plan.get("skipped_filters"):
        print(f"  note: the grade's {', '.join(plan['skipped_filters'])} can't be part of the colour LUT — skipped")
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
    shown = -1
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for line in proc.stdout:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if "progress" in ev and int(ev["progress"] * 10) > shown:
            shown = int(ev["progress"] * 10)
            print(f"  encoding {shown * 10}%", flush=True)
    err = proc.stderr.read()
    if proc.wait() != 0:
        sys.exit(f"film engine failed: {err.strip() or proc.returncode}")
    if args.no_loudnorm:
        raw.replace(out_path)
    else:
        print("loudness normalization → social-ready (-14 LUFS / -1 dBTP / LRA 11)")
        apply_loudnorm_two_pass(raw, out_path, preview=args.draft)
        raw.unlink(missing_ok=True)


def _finish(edl: dict, L: Layout, out_path: Path) -> None:
    # snapshot of the cut this render was made from (the review app shows the matching cut sheet)
    snap = L.snapshot(out_path)
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_text(json.dumps(edl, ensure_ascii=False, indent=1))
    from .sheet import build as build_sheet
    (snap.parent / "cut_sheet.md").write_text(build_sheet(edl, out_path.stem), encoding="utf-8")
    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"\ndone: {out_path} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
