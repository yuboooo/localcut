"""Export an EDL as FCPXML 1.10 for DaVinci Resolve (File → Import → Timeline).

The timeline references the ORIGINAL source files (nothing is copied or
re-encoded), so every cut can be trimmed further by hand in Resolve.

What is exported
  - every EDL range as a clip on the main track, in order, frame-accurate
    (cut points snapped to the nearest frame of the sequence rate)
  - cutaways as video-only connected clips, with graphics above them
  - the clip name carries the beat ("HOOK", "SHOT 3"...), the note carries
    the EDL "reason"
What is NOT exported (do it in Resolve, or use the film from `localcut render`)
  - color grade, 30 ms audio fades, loudness normalization, burned subtitles.
    master.srt (if present) can be imported separately in Resolve
    (File → Import → Subtitle) and dropped on the timeline.

Source timecode is respected: if a file carries a start timecode (most
cameras, iPhone .mov), asset and clip times are offset by it so Resolve
relinks to the right frames.

Usage:
    localcut export fcpxml [--cut main]            → work/plans/<cut>/<project>-<cut>.fcpxml
    localcut export fcpxml --render main-v003-final.mp4 -o out.fcpxml --name "My cut v3"
    (`localcut deliver` writes the deliverable timeline into exports/)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr


def ffprobe_json(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(out.stdout)


def parse_rate(s: str | None) -> Fraction | None:
    if not s or s in ("0/0", "0"):
        return None
    try:
        r = Fraction(s)
    except (ValueError, ZeroDivisionError):
        return None
    return r if r > 0 else None


def normalize_rate(r: Fraction) -> Fraction:
    """Snap measured rates (29.97003...) to the standard NTSC/integer rate."""
    for std in (Fraction(24000, 1001), Fraction(30000, 1001), Fraction(60000, 1001),
                Fraction(24), Fraction(25), Fraction(30), Fraction(50), Fraction(60),
                Fraction(48), Fraction(120), Fraction(120000, 1001)):
        if abs(float(r) - float(std)) < 0.01:
            return std
    return r


def tc_to_seconds(tc: str, rate: Fraction) -> Fraction:
    """'01:00:00:00' or '01:00:00;00' → seconds (drop-frame approximated as NDF count)."""
    parts = tc.replace(";", ":").split(":")
    if len(parts) != 4:
        return Fraction(0)
    h, m, s, f = (int(p) for p in parts)
    nominal = round(float(rate))
    frames = ((h * 60 + m) * 60 + s) * nominal + f
    return Fraction(frames) / rate if rate else Fraction(0)


class Source:
    def __init__(self, key: str, path: Path):
        self.key, self.path = key, path
        info = ffprobe_json(path)
        v = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
        a = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
        self.has_video, self.has_audio = v is not None, a is not None
        self.duration = Fraction(info["format"].get("duration", "0"))
        self.rate = normalize_rate(parse_rate(v.get("avg_frame_rate")) or parse_rate(v.get("r_frame_rate"))
                                   or Fraction(24)) if v else Fraction(24)
        w, h = (int(v.get("width", 1920)), int(v.get("height", 1080))) if v else (1920, 1080)
        rot = 0
        if v:
            for sd in v.get("side_data_list", []) or []:
                if "rotation" in sd:
                    rot = int(sd["rotation"])
            rot = int(v.get("tags", {}).get("rotate", rot))
        if abs(rot) in (90, 270):
            w, h = h, w
        self.width, self.height = w, h
        self.audio_channels = int(a.get("channels", 2)) if a else 0
        self.audio_rate = int(a.get("sample_rate", 48000)) if a else 48000
        tc = info["format"].get("tags", {}).get("timecode")
        for s in info["streams"]:
            tc = tc or s.get("tags", {}).get("timecode")
        self.tc_start = tc_to_seconds(tc, self.rate) if tc else Fraction(0)


def t(x: Fraction) -> str:
    """FCPXML rational time string."""
    x = Fraction(x).limit_denominator(1_000_000)
    if x.denominator == 1:
        return f"{x.numerator}s"
    return f"{x.numerator}/{x.denominator}s"


def snap(sec: float | Fraction, rate: Fraction) -> Fraction:
    """Round seconds to the nearest whole frame at `rate`."""
    frames = round(Fraction(sec) * rate)
    return Fraction(frames) / rate


def file_url(p: Path) -> str:
    return "file://" + quote(str(p.resolve()))


def format_name(w: int, h: int, rate: Fraction) -> str:
    fps = {Fraction(24000, 1001): "2398", Fraction(30000, 1001): "2997",
           Fraction(60000, 1001): "5994"}.get(rate, str(round(float(rate))))
    if (w, h) == (1920, 1080):
        return f"FFVideoFormat1080p{fps}"
    if (w, h) == (3840, 2160):
        return f"FFVideoFormat3840x2160p{fps}"
    if (w, h) == (1280, 720):
        return f"FFVideoFormat720p{fps}"
    return "FFVideoFormatRateUndefined"


def resolve_path(maybe: str, base: Path) -> Path:
    p = Path(maybe)
    if p.is_absolute():
        return p
    for cand in (base / p, Path.cwd() / p, base.parent / p):
        if cand.exists():
            return cand.resolve()
    return (base / p).resolve()


def overlay_movie(frames_dir: Path, fps: float) -> Path:
    """A folder of PNG frames (0001.png …) → one ProRes 4444 movie with alpha next to it (`<dir>.mov`), which
    Resolve / FCP can import as a clip. Rebuilt only when a frame is newer than the movie."""
    frames = sorted(frames_dir.glob("[0-9][0-9][0-9][0-9].png"))
    if not frames:
        raise FileNotFoundError(f"no PNG frames (0001.png …) in {frames_dir}")
    mov = frames_dir.with_suffix(".mov")
    if mov.exists() and mov.stat().st_mtime >= max(f.stat().st_mtime for f in frames):
        return mov
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-framerate", str(fps), "-i", str(frames_dir / "%04d.png"),
         "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-alpha_bits", "16", str(mov)],
        check=True,
    )
    return mov


def build(edl: dict, edl_dir: Path, name: str, fps: str | None,
          width: int | None, height: int | None) -> str:
    sources = {k: Source(k, resolve_path(v, edl_dir)) for k, v in edl["sources"].items()}
    ranges = edl["ranges"]
    if not ranges:
        sys.exit("EDL has no ranges")
    first = sources[ranges[0]["source"]]
    seq_rate = normalize_rate(Fraction(fps)) if fps else first.rate
    portrait = first.height > first.width
    seq_w = width or (1080 if portrait else 1920)
    seq_h = height or (1920 if portrait else 1080)

    res: list[str] = []
    fmt_ids: dict[tuple, str] = {}
    next_id = [1]

    def new_id() -> str:
        i = f"r{next_id[0]}"
        next_id[0] += 1
        return i

    def fmt_for(w: int, h: int, rate: Fraction) -> str:
        key = (w, h, rate)
        if key not in fmt_ids:
            fid = new_id()
            fmt_ids[key] = fid
            res.append(f'    <format id="{fid}" name="{format_name(w, h, rate)}" '
                       f'frameDuration="{t(1 / rate)}" width="{w}" height="{h}" colorSpace="1-1-1 (Rec. 709)"/>')
        return fmt_ids[key]

    seq_fmt = fmt_for(seq_w, seq_h, seq_rate)

    asset_ids: dict[str, str] = {}

    def asset_for(src: Source, key: str) -> str:
        if key in asset_ids:
            return asset_ids[key]
        aid = new_id()
        fid = fmt_for(src.width, src.height, src.rate)
        audio = (f' hasAudio="1" audioSources="1" audioChannels="{src.audio_channels}" '
                 f'audioRate="{src.audio_rate}"') if src.has_audio else ""
        res.append(
            f'    <asset id="{aid}" name={quoteattr(src.path.stem)} uid={quoteattr(str(src.path))} '
            f'start="{t(src.tc_start)}" duration="{t(snap(src.duration, src.rate))}" '
            f'hasVideo="{1 if src.has_video else 0}" format="{fid}"{audio}>\n'
            f'      <media-rep kind="original-media" src={quoteattr(file_url(src.path))}/>\n'
            f'    </asset>')
        asset_ids[key] = aid
        return aid

    # ---- main spine
    spine: list[dict] = []
    offset = Fraction(0)
    for i, r in enumerate(ranges):
        src = sources[r["source"]]
        aid = asset_for(src, r["source"])
        speed = Fraction(str(r.get("speed", 1.0))).limit_denominator(1000)
        hold = Fraction(str(r.get("hold_end", 0.0)))
        start = snap(float(r["start"]), src.rate)
        end = snap(float(r["end"]), src.rate)
        if end <= start:
            end = start + 1 / src.rate
        span = end - start
        dur = snap(span / speed + hold, seq_rate)
        label = r.get("beat") or f"{r['source']} {i + 1:02d}"
        note = r.get("reason") or r.get("quote") or ""
        if r.get("fit") == "blur":
            note = (note + " | " if note else "") + "vertical source: the render used a blurred-background fill; in Resolve, scale/position it in the Inspector"
        spine.append({"aid": aid, "src": src, "offset": offset, "start": start, "span": span,
                      "speed": speed, "hold": hold, "dur": dur, "name": f"{i + 1:02d} {label}",
                      "gain_db": None if r.get("mute") is None and not r.get("gain_db") else
                                 (-96.0 if r.get("mute") else float(r.get("gain_db", 0))),
                      "note": note, "lanes": []})
        offset += dur
    total = offset

    # Connected video-only clips reuse the original asset, including its timecode.
    graphics_lane = 1
    for parent, r in zip(spine, ranges):
        for clip in r.get("cutaways", []):
            graphics_lane = 2
            src = sources[clip["source"]]
            aid = asset_for(src, clip["source"])
            at = snap(clip["at"], seq_rate)
            end = snap(clip["at"] + (clip["end"] - clip["start"]), seq_rate)
            if end <= at or end > parent["dur"]:
                raise SystemExit(f"Cutaway outside {parent['name']} at {seq_rate} fps")
            origin = 0 if parent["speed"] != 1 or parent["hold"] else parent["start"] + parent["src"].tc_start
            start = src.tc_start + snap(clip["start"], src.rate)
            parent["lanes"].append(
                f'            <asset-clip ref="{aid}" lane="1" srcEnable="video" name={quoteattr(src.path.stem)} '
                f'offset="{t(origin + at)}" start="{t(start)}" duration="{t(end - at)}"/>')

    # ---- graphics above the picture
    for j, ov in enumerate(edl.get("overlays") or []):
        ov_path = resolve_path(ov["file"], edl_dir)
        if not ov_path.exists():
            print(f"  warning: overlay not found, skipped: {ov_path}")
            continue
        if ov_path.is_dir():                       # PNG frames → a movie with alpha the NLE can import
            ov_path = overlay_movie(ov_path, float(ov.get("fps", 30)))
        osrc = Source(f"overlay{j}", ov_path)
        oid = asset_for(osrc, f"__overlay_{j}")
        t0 = snap(float(ov["start_in_output"]), seq_rate)
        odur = snap(float(ov["duration"]), seq_rate)
        if osrc.duration > 0:                      # never past the end of the overlay media
            odur = min(odur, Fraction(int(osrc.duration * seq_rate), 1) / seq_rate)
        parent = next((c for c in spine if c["offset"] <= t0 < c["offset"] + c["dur"]), spine[-1])
        parent["lanes"].append(
            f'            <asset-clip ref="{oid}" lane="{graphics_lane}" name={quoteattr("overlay " + ov_path.stem)} '
            f'offset="{t(parent["start"] + parent["src"].tc_start + (t0 - parent["offset"]))}" '
            f'start="{t(osrc.tc_start)}" duration="{t(odur)}" format="{fmt_ids[(osrc.width, osrc.height, osrc.rate)]}" '
            f'audioRole="effects"/>')

    clips_xml: list[str] = []
    for c in spine:
        src = c["src"]
        inner = []
        if c["note"]:
            inner.append(f"            <note>{escape(c['note'])}</note>")
        if c["gain_db"] is not None:
            inner.append(f'            <adjust-volume amount="{c["gain_db"]:.1f}dB"/>')
        retimed = c["speed"] != 1 or c["hold"] > 0
        if retimed:
            # clip-local time → source media time (speed ramp + optional freeze at the end)
            s0 = c["start"] + src.tc_start
            s1 = s0 + c["span"]
            pts = [(Fraction(0), s0), (c["span"] / c["speed"], s1)]
            if c["hold"] > 0:
                pts.append((c["dur"], s1))
            inner.insert(0, "            <timeMap>\n" + "\n".join(
                f'              <timept time="{t(a)}" value="{t(b)}" interp="linear"/>' for a, b in pts)
                + "\n            </timeMap>")
        inner.extend(c["lanes"])
        clip_start = Fraction(0) if retimed else c["start"] + src.tc_start
        attrs = (f'ref="{c["aid"]}" name={quoteattr(c["name"])} offset="{t(c["offset"])}" '
                 f'start="{t(clip_start)}" duration="{t(c["dur"])}" tcFormat="NDF"')
        if inner:
            clips_xml.append(f"          <asset-clip {attrs}>\n" + "\n".join(inner) + "\n          </asset-clip>")
        else:
            clips_xml.append(f"          <asset-clip {attrs}/>")

    return "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!DOCTYPE fcpxml>",
        '<fcpxml version="1.10">',
        "  <resources>",
        *res,
        "  </resources>",
        "  <library>",
        f'    <event name={quoteattr(name)}>',
        f'      <project name={quoteattr(name)}>',
        f'        <sequence format="{seq_fmt}" duration="{t(total)}" tcStart="0s" tcFormat="NDF" '
        f'audioLayout="stereo" audioRate="48k">',
        "        <spine>",
        *clips_xml,
        "        </spine>",
        "        </sequence>",
        "      </project>",
        "    </event>",
        "  </library>",
        "</fcpxml>",
        "",
    ]), float(total), len(spine)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Export an EDL to FCPXML for DaVinci Resolve")
    ap.add_argument("edl", type=Path)
    ap.add_argument("-o", "--output", type=Path, required=True)
    ap.add_argument("--name", default=None, help="Timeline name (default: <edit dir name> cut)")
    ap.add_argument("--fps", default=None, help="Sequence rate, e.g. 25 or 30000/1001 (default: first source)")
    ap.add_argument("--width", type=int, default=None)
    ap.add_argument("--height", type=int, default=None)
    args = ap.parse_args(argv)

    edl_path = args.edl.resolve()
    edl = json.loads(edl_path.read_text())
    from .layout import Layout, find_edit_dir
    L = Layout(find_edit_dir(edl_path.parent))
    name = args.name or f"{L.project_name} {edl.get('cut', 'main')}"
    xml, total, n = build(edl, L.edit, name, args.fps, args.width, args.height)
    out = args.output.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(xml, encoding="utf-8")
    print(f"fcpxml → {out}  ({n} clips, {total:.2f}s)")


if __name__ == "__main__":
    main()
