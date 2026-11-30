"""Self-check a render before anyone watches it.

Writes renders/<cut>/.meta/<render>/verify/report.md plus images:

  cuts.jpg       one frame just before and just after every cut
  captions.jpg   a frame in the middle of every title / caption card
  report.md      findings with timecodes; FAIL lines must be fixed before sharing

Checks
  - every extracted segment has video AND audio of matching length
    (a missing audio stream desyncs everything after it)
  - rendered duration == EDL timeline (frame drift breaks subtitles and music sync)
  - audio pops at cut points (peak in ±12 ms vs local RMS)
  - integrated loudness / true peak vs the configured target
  - section loudness: dialogue vs music-only segments
  - anchored sections start on a bar (if the EDL has music)
  - repeated shots (same source range used twice)

Usage:
    localcut verify <render.mp4> [--edit-dir DIR] [--draft]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import config as C
from .layout import DEFAULT_CUT, Layout, parse_render
from .planner import check as rules_check

FONT_CANDIDATES = ["/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/Helvetica.ttc"]


def _font(size: int):
    for f in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(f, size)
        except Exception:
            continue
    return ImageFont.load_default()


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,width,height,duration,r_frame_rate,pix_fmt:format=duration,bit_rate",
                          "-of", "json", str(path)], capture_output=True, text=True).stdout
    return json.loads(out)


def frame(video: Path, t: float, out: Path, width: int = 320) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(video),
                    "-frames:v", "1", "-vf", f"scale={width}:-2", str(out)], check=True)


def audio(video: Path, sr: int = 48000) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vn", "-f", "f32le", "-ac", "2",
                          "-ar", str(sr), "pipe:1"], capture_output=True).stdout
    y = np.frombuffer(raw, np.float32)
    return y.reshape(-1, 2).mean(axis=1) if len(y) else y


def ebur128(video: Path) -> tuple[float | None, float | None]:
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(video), "-vn", "-af",
                          "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True).stderr
    summ = err[err.rfind("Summary:"):]
    i = re.search(r"I:\s+(-?[\d.]+) LUFS", summ)
    p = re.search(r"Peak:\s+(-?[\d.]+) dBFS", summ)
    return (float(i.group(1)) if i else None, float(p.group(1)) if p else None)


def sheet(pairs: list[tuple[str, Path, Path]], out: Path, cols: int = 4) -> None:
    if not pairs:
        return
    a0 = Image.open(pairs[0][1])
    W, H = a0.size
    rows = (len(pairs) + cols - 1) // cols
    img = Image.new("RGB", (cols * (2 * W + 30), rows * (H + 22)), (15, 15, 15))
    d = ImageDraw.Draw(img)
    f = _font(12)
    for i, (label, a, b) in enumerate(pairs):
        x, y = (i % cols) * (2 * W + 30), (i // cols) * (H + 22)
        img.paste(Image.open(a), (x, y + 18))
        img.paste(Image.open(b), (x + W + 4, y + 18))
        d.text((x, y + 2), label[:60], fill=(255, 200, 0), font=f)
    img.save(out, quality=85)


def grid(items: list[tuple[str, Path]], out: Path, cols: int = 3) -> None:
    if not items:
        return
    W, H = Image.open(items[0][1]).size
    rows = (len(items) + cols - 1) // cols
    img = Image.new("RGB", (cols * W, rows * (H + 20)), (15, 15, 15))
    d = ImageDraw.Draw(img)
    for i, (label, p) in enumerate(items):
        x, y = (i % cols) * W, (i // cols) * (H + 20)
        img.paste(Image.open(p), (x, y + 20))
        d.text((x + 4, y + 2), label[:70], fill=(255, 200, 0), font=_font(13))
    img.save(out, quality=85)


def run(render: Path, edit: Path, draft: bool, edl_path: Path | None = None) -> Path:
    cfg = C.load(edit)
    L = Layout(edit)
    meta = parse_render(render)
    snap = L.snapshot(render)
    if edl_path is None:
        edl_path = snap if snap.exists() else L.edl(meta.cut if meta else DEFAULT_CUT)
    edl = json.loads(edl_path.read_text())
    if meta is not None:
        draft = draft or meta.mode == "draft"
    vdir = L.verify_dir(render)
    vdir.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [f"# Verify — {render.name}", ""]
    fails = warns = 0

    def ok(msg):
        lines.append(f"- OK   {msg}")

    def warn(msg):
        nonlocal warns
        warns += 1
        lines.append(f"- WARN {msg}")

    def fail(msg):
        nonlocal fails
        fails += 1
        lines.append(f"- FAIL {msg}")

    ranges = edl["ranges"]
    cuts = [(r.get("_t", 0.0), ranges[i - 1].get("beat", ""), r.get("beat", "")) for i, r in enumerate(ranges) if i]
    total = float(edl["total_duration_s"])

    # 1. segments
    seg_dir = L.clips(edl.get("cut", DEFAULT_CUT), "draft" if draft else "final")
    bad = []
    for i, r in enumerate(ranges):
        seg = seg_dir / f"seg_{i:02d}_{r['source']}.mp4"
        if not seg.exists():
            continue
        st = probe(seg)["streams"]
        v = [s for s in st if s["codec_type"] == "video"]
        a = [s for s in st if s["codec_type"] == "audio"]
        if not v or not a or abs(float(a[0]["duration"]) - float(v[0]["duration"])) > 0.05:
            bad.append(seg.name)
    (fail if bad else ok)(f"segments with missing/mismatched audio: {bad or 'none'}")

    # 2. duration / format
    info = probe(render)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    vd = float(v["duration"])
    (ok if abs(vd - total) <= 0.05 else fail)(f"video {vd:.3f}s vs EDL {total:.3f}s (Δ {vd - total:+.3f}s)")
    if a is not None:
        ad = float(a["duration"])
        (ok if abs(ad - vd) <= 0.12 else fail)(f"audio {ad:.3f}s vs video {vd:.3f}s")
    else:
        fail("no audio stream")
    lines.append(f"- INFO {v['width']}x{v['height']} {v.get('codec_name')} {v.get('pix_fmt')} "
                 f"{v.get('r_frame_rate')} fps, {int(info['format'].get('bit_rate', 0)) / 1e6:.0f} Mbps")

    # 3. pops at cuts
    y = audio(render)
    sr = 48000
    pops = []
    for t, _, _ in cuts:
        w = y[int((t - 0.012) * sr):int((t + 0.012) * sr)]
        ctx = y[int((t - 0.25) * sr):int((t + 0.25) * sr)]
        if len(w) and len(ctx):
            ratio = 20 * np.log10((np.abs(w).max() + 1e-9) / (np.sqrt((ctx ** 2).mean()) + 1e-9))
            if ratio > 15:
                pops.append(f"{t:.2f}s ({ratio:.0f} dB)")
    (warn if pops else ok)(f"possible pops at cuts: {pops or 'none'} — inspect with `localcut timeline` "
                           "(transients that also occur away from the cut are source sounds, not pops)")

    # 4. loudness
    target = cfg["loudness"]
    I, P = ebur128(render)
    if I is not None:
        (ok if abs(I - target["integrated_lufs"]) <= (1.5 if draft else 1.0) else warn)(
            f"integrated loudness {I:.1f} LUFS (target {target['integrated_lufs']})")
    if P is not None:
        (ok if P <= target["true_peak_db"] + 0.5 else fail)(f"true peak {P:.1f} dBFS (limit {target['true_peak_db']})")

    # 5. dialogue vs music-only levels
    def rms(a0, b0):
        s = y[int(a0 * sr):int(b0 * sr)]
        return 20 * np.log10(np.sqrt((s ** 2).mean()) + 1e-9) if len(s) else None

    dlg, mus = [], []
    for r in ranges:
        d = (r["end"] - r["start"]) / r.get("speed", 1.0) + r.get("hold_end", 0.0)
        val = rms(r["_t"] + 0.1, r["_t"] + d - 0.1)
        if val is None:
            continue
        (dlg if r.get("subs") else mus).append(val)
    if dlg and mus and edl.get("music"):
        gap = float(np.median(mus) - np.median(dlg))
        (ok if gap <= 6 else warn)(f"music-only sections are {gap:+.1f} dB vs dialogue (median RMS)")

    # 6. bars
    if edl.get("music"):
        mf = Path(edl["music"]["file"])
        bj = L.beats_json(mf)
        if bj.exists():
            b = json.loads(bj.read_text())
            m0 = edl["music"]["start"]
            down = [x - m0 for x in b["downbeats"]]
            day_starts = {c["start"] for c in edl.get("captions", []) if c["style"] in ("Day", "Title")}
            off = [r["beat"] for r in ranges
                   if any(abs(r["_t"] + 0.3 - s) < 0.35 or abs(r["_t"] + 0.2 - s) < 0.35 for s in day_starts)
                   and min(abs(r["_t"] - d) for d in down) > 0.035]
            (warn if off else ok)(f"titled sections off the bar grid: {off or 'none'}")

    # 7. speech running past a dialogue edge (in the SOURCE): catches words the ASR mis-heard and mis-timed,
    #    which the render alone cannot reveal (the clipped part is simply missing there)
    clipped = []
    tdir = L.transcripts
    for idx, r in enumerate(ranges):
        if not r.get("subs") or r.get("speed", 1.0) != 1.0 or r.get("mute"):
            continue
        nxt = ranges[idx + 1] if idx + 1 < len(ranges) else None
        prv = ranges[idx - 1] if idx else None
        tp = tdir / f"{r['source']}.json"
        words = [w for w in json.loads(tp.read_text()).get("words", []) if w.get("type") == "word"] if tp.exists() else []
        src = edl["sources"].get(r["source"])
        if not src:
            continue
        a, b = float(r["start"]), float(r["end"])
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, a - 0.4):.3f}", "-t", f"{b - a + 0.8:.3f}",
                              "-i", src, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"],
                             capture_output=True).stdout
        z = np.frombuffer(raw, np.float32)
        if len(z) < 16000 * 0.5:
            continue
        off = min(0.4, a)

        def db(t0, t1):
            seg = z[int(max(0.0, t0) * 16000):int(max(0.0, t1) * 16000)]
            return 20 * np.log10(np.sqrt((seg ** 2).mean()) + 1e-9) if len(seg) else -120.0

        speech = [db(off + s0 - a, off + s1 - a) for s0, s1, *_ in r["subs"] if s1 > s0]
        level = float(np.median(speech)) if speech else -30.0
        after = max(db(off + b - a + k, off + b - a + k + 0.1) for k in (0.0, 0.1, 0.2))
        before = max(db(off - k - 0.1, off - k) for k in (0.0, 0.1, 0.2)) if a > 0.3 else -120.0
        for where, val, t in (("after the out-point", after, b), ("before the in-point", before, a)):
            if where.startswith("after"):
                # continuous with the next segment in the source → no cut here
                if nxt and nxt["source"] == r["source"] and 0 <= nxt["start"] - b < 0.1:
                    continue
                # the sound is a known next word, deliberately left out
                if any(b + 0.05 <= w["start"] < b + 0.4 for w in words) and not any(w["start"] < b < w["end"] - 0.05 for w in words):
                    continue
            else:
                if prv and prv["source"] == r["source"] and 0 <= a - prv["end"] < 0.1:
                    continue
                if any(a - 0.4 < w["end"] <= a - 0.05 for w in words) and not any(w["start"] + 0.05 < a < w["end"] for w in words):
                    continue
            if val > -35 and val >= level - 6:
                clipped.append(f"'{r['beat']}' {where} (source {t:.2f}s: {val:.0f} dB vs speech {level:.0f} dB)")
    (warn if clipped else ok)(f"speech may continue past a dialogue cut: {clipped or 'none'}"
                              " — listen; mis-heard words get wrong timestamps")

    # 8. rules
    for p in rules_check(edl, cfg):
        (fail if p.startswith("repeated") else warn)(p)

    # 9. images
    pairs = []
    for i, (t, a_lab, b_lab) in enumerate(cuts):
        fa, fb = vdir / f"cut{i:02d}a.jpg", vdir / f"cut{i:02d}b.jpg"
        frame(render, t - 0.08, fa, 240)
        frame(render, t + 0.05, fb, 240)
        pairs.append((f"#{i + 1} {t:.1f}s {a_lab[:16]} → {b_lab[:16]}", fa, fb))
    sheet(pairs, vdir / "cuts.jpg")
    caps = []
    for j, c in enumerate(edl.get("captions", [])):
        fc = vdir / f"cap{j:02d}.jpg"
        frame(render, (c["start"] + c["end"]) / 2, fc, 480)
        caps.append((f"{c['style']} {c['start']:.1f}s", fc))
    grid(caps, vdir / "captions.jpg")

    lines += ["", f"Images: `{vdir / 'cuts.jpg'}`, `{vdir / 'captions.jpg'}`",
              "", f"**{fails} FAIL, {warns} WARN** — look at both images before sharing the render."]
    rep = vdir / "report.md"
    rep.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return rep


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="localcut verify", description="Self-check a render (report + images)")
    ap.add_argument("--edit-dir", type=Path, default=Path("."))
    ap.add_argument("render", type=Path, nargs="?", default=None,
                    help="render to check (default: the newest render of --cut)")
    ap.add_argument("--cut", default=None, help="with no render given: check the newest render of this cut")
    ap.add_argument("--draft", action="store_true", help="draft render (inferred from the file name)")
    ap.add_argument("--edl", type=Path, default=None, help="EDL (default: the render's own snapshot)")
    args = ap.parse_args(argv)
    edit = args.edit_dir.resolve()
    C.activate_tools(C.load(edit))
    render = args.render
    if render is None:
        rs = [r for r in Layout(edit).all_renders() if args.cut in (None, r.cut)]
        if not rs:
            raise SystemExit("no renders yet — run: localcut render --draft")
        render = max(rs, key=lambda r: r.path.stat().st_mtime).path
    run(render.resolve(), edit, args.draft, args.edl)


if __name__ == "__main__":
    main()
