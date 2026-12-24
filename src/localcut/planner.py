"""cuts/<cut>.yaml → work/plans/<cut>/edl.json

A cut list (`cuts/main.yaml`, `cuts/short.yaml`, …) is the human-editable cut list (one entry per segment). The planner
turns it into the frame-exact EDL that `render`, `subs`, `export` and `verify`
read. It is deterministic: same cut list + same media → same EDL.

Segment fields (times are SOURCE seconds):

  src:      source id — file stem, or the shooting-counter suffix (e.g. "0042")
  in, out:  source range
  type:     dialogue | broll | fixed
              dialogue  fixed length; may grow/shrink into the pauses around it so
                        the next anchored section lands on a bar
              broll     flexible: its end snaps to the music grid (beat, or bar
                        start if the next segment is an anchor), never past max_out
              fixed     exactly as written
  max_out:  latest usable source time for a flexible end (default: out)
  anchor:   true → this segment must start on a bar (downbeat)
  bars:     N → b-roll lasting exactly N bars (montages)
  speed, gain_db, mute, hold, fit (blur|crop), grade (preset name or raw filter)
  quiet_music: true → music bed held at music.quiet_db under this segment
  subs:     [[src_t0, src_t1, "<Chinese>", "<English>"], ...]
  captions: [{style, text, at (s from segment start), dur, fade: [in_ms, out_ms]}]
  cutaways: [{src, in, at, dur}] — picture only, at/dur in segment output seconds
  overlays: [{file, at, dur, fps}] — graphics on top of this segment: a transparent PNG, or a folder of
            PNG frames (0001.png, 0002.png, … at fps). file is relative to the edit dir.
  label:    free text (shows up in cut sheets, FCPXML clip names, logs)

Top level:  grade: <default preset>, segments: [...]
Music, grades, output, rules come from project.toml / style (see config.py).
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
from fractions import Fraction
from pathlib import Path

import yaml

from . import config as C
from .layout import DEFAULT_CUT, Layout, check_cut_name

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".m4v", ".avi", ".mts", ".mxf"}


# ---------------------------------------------------------------- sources


def index_sources(videos_dir: Path) -> list[Path]:
    return sorted(p for p in videos_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS)


def resolve_source(files: list[Path], sid: str) -> Path:
    sid = str(sid)
    exact = [p for p in files if p.stem == sid or p.name == sid]
    if exact:
        return exact[0]
    loose = [p for p in files if f"_{sid}_" in p.stem or p.stem.endswith(sid) or p.stem.endswith(f"_{sid}")]
    if len(loose) == 1:
        return loose[0]
    if not loose:
        raise SystemExit(f"cut.yaml: no source matches '{sid}'")
    raise SystemExit(f"cut.yaml: '{sid}' is ambiguous: {[p.name for p in loose]}")


def load_words(edit_dir: Path, stem: str) -> list[dict]:
    p = Layout(edit_dir).transcripts / f"{stem}.json"
    if not p.exists():
        return []
    return [w for w in json.loads(p.read_text()).get("words", []) if w.get("type") == "word"]


# ---------------------------------------------------------------- music grid


def music_grid(cfg: dict, edit_dir: Path) -> tuple[float, list[float], list[float]]:
    """(song offset at output t=0, beats, downbeats) on the OUTPUT timeline."""
    m = cfg["music"]
    if not m.get("file"):
        return 0.0, [], []
    mf = C.Path(m["file"])
    bj = Layout(edit_dir).beats_json(mf)
    if not bj.exists():
        raise SystemExit(f"no beat analysis at {bj} — run: localcut beats {edit_dir / m['file']}")
    b = json.loads(bj.read_text())
    if m.get("bpm"):
        # a measured grid overrides the detector (its tempo can be a little off, so the bars drift over a film):
        # a beat every 60/bpm through first_downbeat, a bar every 4 beats
        P = 60.0 / float(m["bpm"])
        fd = float(m.get("first_downbeat") or b["downbeats"][0])
        back = int(fd // P)                      # whole beats before the first real bar start
        d0 = fd - back * P
        n = int((float(b["duration"]) - d0) / P) + 1
        b["beats"] = [round(d0 + k * P, 4) for k in range(n)]
        b["downbeats"] = b["beats"][back % 4::4]
    shift = int(m.get("downbeat_shift", 0)) % 4
    if shift and b.get("downbeats") and b.get("beats"):
        # the detected bar phase is a guess: move "beat 1" by N beats when the ear says the bars start elsewhere
        bt = b["beats"]
        first = min(range(len(bt)), key=lambda i: abs(bt[i] - b["downbeats"][0]))
        b["downbeats"] = bt[(first + shift) % 4::4]
    m0 = b["downbeats"][0] if m.get("start", "first_downbeat") == "first_downbeat" else float(m["start"])
    beats = [t - m0 for t in b["beats"] if t >= m0]
    down = [t - m0 for t in b["downbeats"] if t >= m0]
    # the film engine loops the song from `start` when the film is longer (FilmComposer): extend the grid by
    # the same period so cuts after the loop still land on its beats
    L = float(b["duration"]) - m0
    for _ in range(2):
        beats += [x + L for x in beats if x + L > beats[-1]]
        down += [x + L for x in down if x + L > down[-1]]
        L *= 2
    return m0, beats, down


def nearest(grid: list[float], t: float, lo: float, hi: float) -> float | None:
    c = [g for g in grid if lo <= g <= hi]
    return min(c, key=lambda g: abs(g - t)) if c else None


# ---------------------------------------------------------------- planning


@functools.lru_cache(maxsize=512)
def _video_duration(path: Path, mtime_ns: int) -> Fraction:
    """Read video metadata once per file revision, including on interactive replans."""
    import subprocess
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=duration", "-of", "csv=p=0", str(path)],
                           text=True, capture_output=True)
    if probe.returncode:
        raise SystemExit(f"Cannot read cutaway {path.name}: {probe.stderr.strip()}")
    try:
        return Fraction(probe.stdout.strip().split(",")[0])
    except (ValueError, ZeroDivisionError):
        raise SystemExit(f"Cannot determine cutaway video duration for {path.name}") from None


def _cutaways(items, parent, fps, files, grades, default_grade, shot):
    """Resolve after beat/anchor edits. Snap both boundaries, never accumulate rounded lengths."""
    prefix = f"Shot {shot} cutaways"
    if not isinstance(items, list):
        raise SystemExit(f"{prefix}: expected a list")
    length = (parent["end"] - parent["start"]) / parent.get("speed", 1) + parent.get("hold_end", 0)
    limit = round(length * fps)
    clips = []
    previous = 0
    for item in items:
        required = {"src", "in", "at", "dur"}
        if not isinstance(item, dict) or not required <= item.keys() or item.keys() - required - {"grade", "fit", "zoom"}:
            raise SystemExit(f"{prefix}: use src, in, at, dur and optionally grade, fit, zoom")
        try:
            start, at, dur = (Fraction(str(item[k])) for k in ("in", "at", "dur"))
        except (ValueError, ZeroDivisionError):
            raise SystemExit(f"{prefix}: expected numeric in, at and dur") from None
        first, last = round(at * fps), round((at + dur) * fps)
        if min(start, at) < 0 or first < previous or last <= first or last > limit:
            raise SystemExit(f"{prefix}: use ordered, non-overlapping ranges within the shot (at least one frame)")
        if item.get("fit") not in (None, "crop", "blur", "black"):
            raise SystemExit(f"{prefix}: invalid fit")
        if "zoom" in item:
            keys = item["zoom"]
            if not isinstance(keys, list) or not all(
                isinstance(k, list) and len(k) == 4 and all(isinstance(v, (float, int)) for v in k)
                and 0 <= k[0] <= float(dur) and 0 <= k[1] <= 1 and 0 <= k[2] <= 1 and k[3] >= 1
                for k in keys
            ):
                raise SystemExit(f"{prefix}: zoom expects [time, cx, cy, scale] keyframes")
        path = resolve_source(files, item["src"])
        end = start + (last - first) / fps
        if end > _video_duration(path, path.stat().st_mtime_ns):
            raise SystemExit(f"{prefix}: exceeds {path.name} video duration")
        grade = item.get("grade", default_grade)
        clip = {"source": path.stem, "start": float(start), "end": float(end), "at": float(first / fps),
                "grade": grades.get(grade, item.get("grade", ""))}
        for key in ("fit", "zoom"):
            if key in item:
                clip[key] = item[key]
        clips.append(clip)
        previous = last
    return clips


def plan(cut: dict, cfg: dict, edit_dir: Path, subtitles_name: str = "work/plans/main/subs.ass",
         cut_name: str = DEFAULT_CUT) -> dict:
    vdir = C.videos_dir(cfg, edit_dir)
    files = index_sources(vdir)
    fps = Fraction(str(cfg["output"]["fps"]))
    FR = float(1 / fps)
    # quantize on the 29.97/30 grid even for 59.94 output so draft (29.97) and final match
    if fps > 31:
        FR *= 2
    # music (cut.yaml may override project music settings — start, end_at, fade_out … — for this version);
    # merged before the grid so a per-cut `start` moves the beats the cuts snap to
    if cut.get("music"):
        cfg = {**cfg, "music": {**cfg["music"], **cut["music"]}}
    m0, BEATS, DOWN = music_grid(cfg, edit_dir)
    bar = (DOWN[1] - DOWN[0]) if len(DOWN) > 1 else 2.0
    grades = cfg.get("grades", {})
    default_grade = cut.get("grade", "base")

    segs = cut["segments"]
    ranges: list[dict] = []
    caps_rel: list[tuple[int, dict]] = []
    ovs_rel: list[tuple[int, dict]] = []
    off = 0.0

    for i, s in enumerate(segs):
        src = resolve_source(files, s["src"])
        stem = src.stem
        kind = s.get("type", "dialogue")
        sp = float(s.get("speed", 1.0))
        start, end = float(s["in"]), float(s["out"])

        # anchors start on a bar: absorb the gap in the previous segment
        if s.get("anchor") and ranges and DOWN:
            prev = ranges[-1]
            room, shrink, head = 1.3, 0.0, 0.0
            if prev.get("speed", 1.0) == 1.0 and not prev.get("hold_end"):
                ws = load_words(edit_dir, prev["source"])
                nxt = [w["start"] for w in ws if w["start"] >= prev["end"]]
                room = min(2.5, (nxt[0] - 0.15 - prev["end"]) if nxt else 2.5)
                inside = [w["end"] for w in ws if prev["start"] <= w["start"] < prev["end"]]
                shrink = max(0.0, prev["end"] - (max(inside) + 0.08)) if inside else 0.0
                before = [w["end"] for w in ws if w["end"] <= prev["start"]]
                head = max(0.0, prev["start"] - ((max(before) + 0.15) if before else 0.0))
            nd = nearest(DOWN, off, off - shrink, off + max(0.0, room) + min(head, 1.5))
            if nd is not None and nd - off > max(0.0, room):
                extra = nd - off - max(0.0, room)
                prev["start"] = round(prev["start"] - extra, 6)
                prev["end"] = round(prev["end"] + max(0.0, room), 6)
                off = nd
            elif nd is not None and abs(nd - off) > 0.02:
                psp = prev.get("speed", 1.0)
                prev["end"] = round(prev["end"] + (nd - off) * psp, 6)
                off = nd
            if nd is not None:
                # re-quantize the stretched previous range
                pd = (prev["end"] - prev["start"]) / prev.get("speed", 1.0)
                nfr = max(1, round(pd / FR))
                prev["end"] = round(prev["start"] + nfr * FR * prev.get("speed", 1.0), 6)
                off = prev["_t"] + nfr * FR + prev.get("hold_end", 0.0)

        if kind == "broll" and BEATS:
            dur = (end - start) / sp
            maxdur = (float(s.get("max_out", end)) - start) / sp
            nxt = segs[i + 1] if i + 1 < len(segs) else None
            if s.get("bars"):
                sd = nearest(DOWN, off, off - 0.05, off + 0.05)
                target = (sd if sd is not None else off) + int(s["bars"]) * bar
                t_end = nearest(DOWN, target, target - 0.3, target + 0.3) or target
            elif nxt is not None and nxt.get("anchor"):
                t_end = nearest(DOWN, off + dur, off + 0.6 * dur, off + min(maxdur, 1.6 * dur))
            else:
                t_end = nearest(BEATS, off + dur, off + 0.7 * dur, off + min(maxdur, 1.4 * dur))
            if t_end is not None and t_end - off <= maxdur + 1e-6:
                end = start + (t_end - off) * sp

        hold = round(float(s.get("hold", 0.0)) / FR) * FR
        nfr = max(1, round(((end - start) / sp) / FR))
        end = start + nfr * FR * sp
        r = {
            "source": stem, "start": round(start, 6), "end": round(end, 6),
            "beat": s.get("label", ""), "_t": round(off, 4),
            "grade": grades.get(s.get("grade", default_grade), s.get("grade", grades.get(default_grade, ""))),
            "subs": [list(x) for x in s.get("subs", [])],
        }
        for k_in, k_out in (("speed", "speed"), ("gain_db", "gain_db"), ("mute", "mute"), ("fit", "fit"),
                            ("zoom", "zoom"), ("window", "window")):
            if k_in in s and not (k_in == "speed" and sp == 1.0):
                r[k_out] = s[k_in]
        if hold:
            r["hold_end"] = round(hold, 6)
        if s.get("quiet_music"):
            r["_quiet"] = True
        ranges.append(r)
        for c in s.get("captions", []):
            caps_rel.append((len(ranges) - 1, c))
        for o in s.get("overlays", []):
            ovs_rel.append((len(ranges) - 1, o))
        off = r["_t"] + nfr * FR + hold

    # overlays (graphics: a PNG, or a folder of PNG frames 0001.png …) → output time
    overlays = []
    for idx, o in ovs_rel:
        r = ranges[idx]
        rdur = (r["end"] - r["start"]) / r.get("speed", 1.0) + r.get("hold_end", 0.0)
        t0 = r["_t"] + float(o.get("at", 0.0))
        dur = float(o["dur"]) if o.get("dur") else max(0.1, rdur - float(o.get("at", 0.0)))
        overlays.append({"file": str(o["file"]), "start_in_output": round(t0, 3), "duration": round(dur, 3),
                         "fps": float(o.get("fps", 30)), "segment": idx})

    # captions → output time
    captions = []
    for idx, c in caps_rel:
        r = ranges[idx]
        rdur = (r["end"] - r["start"]) / r.get("speed", 1.0) + r.get("hold_end", 0.0)
        t0 = r["_t"] + float(c.get("at", 0.0))
        t1 = t0 + float(c["dur"]) if c.get("dur") else r["_t"] + rdur - 0.1
        captions.append({"start": round(t0, 3), "end": round(t1, 3), "style": c.get("style", "Sub"),
                         "text": c["text"], "fade": list(c.get("fade", [300, 300]))})

    music = None
    if cfg["music"].get("file"):
        m = cfg["music"]
        quiet = []
        for r in ranges:
            if r.pop("_quiet", False):
                d = (r["end"] - r["start"]) / r.get("speed", 1.0) + r.get("hold_end", 0.0)
                quiet.append([round(r["_t"] - 0.3, 3), round(r["_t"] + d + 0.2, 3), float(m["quiet_db"])])
        music = {"file": m["file"], "start": round(m0, 3), "gain_db": float(m["bed_db"]),
                 "duck_db": float(m["duck_db"]), "attack": float(m["attack"]), "release": float(m["release"]),
                 "fade_in": float(m["fade_in"]), "fade_out": float(m["fade_out"]), "quiet": quiet}
        if m.get("end_at") is not None:
            # music fully faded out at this output time (negative = seconds before the end of the film)
            ea = float(m["end_at"])
            music["end_at"] = round(off + ea if ea < 0 else ea, 3)
    else:
        for r in ranges:
            r.pop("_quiet", None)

    used = {r["source"] for r in ranges}
    for i, (s, r) in enumerate(zip(segs, ranges), 1):
        if "cutaways" in s:
            r["cutaways"] = _cutaways(s["cutaways"], r, fps, files, grades, default_grade, i)
            used.update(c["source"] for c in r["cutaways"])

    edl = {
        "version": 1,
        "cut": cut_name,
        "sources": {p.stem: str(p) for p in files if p.stem in used},
        "ranges": ranges,
        "grade": grades.get(default_grade, ""),
        "overlays": overlays,
        "subtitles": subtitles_name,
        "captions": captions,
        "total_duration_s": round(off, 3),
    }
    if music:
        edl["music"] = music
    if cfg["subtitles"].get("styles"):
        edl["ass_styles"] = cfg["subtitles"]["styles"]
    return edl


# ---------------------------------------------------------------- checks


@functools.lru_cache(maxsize=4096)
def shooting_time(path: Path):
    """Local wall-clock shooting time (naive datetime), best effort.

    DJI: DJI_YYYYMMDDHHMMSS_* in the file name (local time; the container's
    creation_time is not reliable). iPhone: com.apple.quicktime.creationdate
    carries the local offset — keep the local wall time. Else: creation_time.
    """
    import re
    import subprocess
    from datetime import datetime
    m = re.match(r"DJI_(\d{14})", path.stem)
    if m:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S")
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format_tags=creation_time,com.apple.quicktime.creationdate", "-of", "json", str(path)],
                         capture_output=True, text=True).stdout
    tags = json.loads(out or "{}").get("format", {}).get("tags", {})
    v = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time")
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=None)


def check(edl: dict, cfg: dict) -> list[str]:
    """Return human-readable problems (rules from config)."""
    probs = []
    rs = edl["ranges"]
    if cfg["rules"].get("no_repeat_shots"):
        for i, a in enumerate(rs):
            for b in rs[i + 1:]:
                if a["source"] == b["source"] and a["start"] < b["end"] and b["start"] < a["end"]:
                    probs.append(f"repeated shot: '{a['beat']}' and '{b['beat']}' overlap in {a['source']}")
    if cfg["rules"].get("chronological"):
        last = None
        for r in rs:
            st = shooting_time(Path(edl["sources"][r["source"]]))
            if st is None:
                continue
            key = (st.timestamp() + float(r["start"]))
            if last is not None and key < last[0] - 1.0:
                probs.append(f"out of shooting order: '{r['beat']}' ({st:%m-%d %H:%M}) comes after '{last[1]}'")
            last = (max(key, last[0]) if last else key, r["beat"]) if not last or key >= last[0] else last
    return probs


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="localcut plan", description="cuts/<cut>.yaml → work/plans/<cut>/edl.json (frame-exact, music-synced)")
    ap.add_argument("--edit-dir", type=Path, default=Path("."), help="project edit dir (default: .)")
    ap.add_argument("--cut", default=DEFAULT_CUT,
                    help=f"cut name: cuts/<name>.yaml → work/plans/<name>/edl.json (default: {DEFAULT_CUT})")
    ap.add_argument("-o", "--output", type=Path, default=None, help="default: work/plans/<cut>/edl.json")
    args = ap.parse_args(argv)
    edit = args.edit_dir.resolve()
    L = Layout(edit)
    cfg = C.load(edit)
    C.activate_tools(cfg)
    name = check_cut_name(args.cut)
    cut_path = L.cut_file(name)
    if not cut_path.exists():
        have = ", ".join(L.cut_names()) or "none"
        raise SystemExit(f"no cut list at {L.rel(cut_path)} (cuts: {have})")
    cut = yaml.safe_load(cut_path.read_text()) or {}
    out = args.output or L.edl(name)
    out.parent.mkdir(parents=True, exist_ok=True)
    edl = plan(cut, cfg, edit, subtitles_name=L.rel(L.subs(name)), cut_name=name)
    out.write_text(json.dumps(edl, indent=1, ensure_ascii=False))
    t = edl["total_duration_s"]
    print(f"{name}: {len(edl['ranges'])} segments, {int(t // 60)}:{t % 60:04.1f} → {L.rel(out)}")
    probs = check(edl, cfg)
    missing = sorted({r["source"] for r in edl["ranges"]} - {p.stem for p in L.transcripts.glob("*.json")})
    if missing:
        print(f"  ! footage not fully prepared: {len(missing)} of the clips in this cut have no transcript yet "
              f"(e.g. {missing[0]}) — subtitles and dialogue edges can't be checked for them")
    for p in probs:
        print(f"  ! {p}")
    if probs and any(p.startswith("repeated") for p in probs):
        sys.exit(1)


if __name__ == "__main__":
    main()
