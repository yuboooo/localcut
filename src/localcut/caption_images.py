"""Subtitles and captions for the app's instant preview, rendered by libass — the same .ass the export burns in.

The preview used to draw text itself and never matched the export (fonts, sizes, outlines, positions, \\fad, \\t …).
Now every event of `subtitles.build(edl)` is rendered on its own to transparent PNGs at the canvas size:
  - a static event → one image, shown for its whole duration;
  - an animated event (\\fad, \\t, \\move, \\k, \\fade) → frames for its animated parts, one held image in between.
Images are cached by content (style block + text + duration), so moving a shot or editing one line re-renders
only what changed. The app shows them like overlays: `keys` = [[seconds into the event, png], …].
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import subtitles as S
from .layout import Layout

FPS = 15                    # animation frames per second (enough for fades / punch-ins)
ANIM_EDGE = 1.2             # seconds animated at each end of a long animated event
ANIM_RE = re.compile(r"\\(t\(|fad|move|k[fo]?\d|fade)")
CACHE_VERSION = "2"          # bump when the images change (2: frames numbered from 0000 — 1 lost every static line)
DIALOGUE_RE = re.compile(r"^Dialogue: (\d+),([^,]+),([^,]+),(.*)$")


def _secs(ts: str) -> float:
    h, m, s = ts.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _ffmpeg() -> str:
    return "ffmpeg"          # C.load() has put the configured ffmpeg (libass) first on PATH


def _times(dur: float, animated: bool) -> list[float]:
    """Event-relative times to render."""
    if not animated:
        return [min(0.05, dur / 2)]
    if dur <= 2 * ANIM_EDGE + 0.2:
        n = max(1, int(dur * FPS))
        return [i / FPS for i in range(n)]
    head = [i / FPS for i in range(int(ANIM_EDGE * FPS))]
    tail_start = dur - ANIM_EDGE
    tail = [tail_start + i / FPS for i in range(int(ANIM_EDGE * FPS))]
    return head + [ANIM_EDGE + 0.01] + tail


def _render(header: str, line_rest: str, layer: str, dur: float, out: Path, size: tuple[int, int]) -> list:
    """Render one event (shifted to start at 0) → [[t, png], …]; skipped when already cached."""
    animated = bool(ANIM_RE.search(line_rest))
    times = _times(dur, animated)
    pngs = [out / f"{i:04d}.png" for i in range(len(times))]
    if not (out / "done").exists():
        out.mkdir(parents=True, exist_ok=True)
        ass = out / "event.ass"
        ass.write_text(header + f"Dialogue: {layer},{S.ts(0)},{S.ts(dur)},{line_rest}\n", encoding="utf-8")
        w, h = size
        sel = "+".join(f"eq(n\\,{round(t * 30)})" for t in times)       # pick frames from a 30 fps render
        last = max(times) + 0.1
        subprocess.run(
            [_ffmpeg(), "-v", "error", "-y", "-f", "lavfi",
             "-i", f"color=c=black@0.0:s={w}x{h}:r=30:d={last:.3f},format=rgba",
             "-vf", f"subtitles={ass}:alpha=1,select='{sel}'", "-fps_mode", "passthrough",
             "-start_number", "0", str(out / "%04d.png")], check=True, capture_output=True)
        (out / "done").write_text("", encoding="utf-8")
    return [[round(t, 3), str(p)] for t, p in zip(times, pngs) if p.exists()]


def render(L: Layout, edl: dict, size: tuple[int, int] = (1920, 1080)) -> list[dict]:
    """[{start, end, keys: [[t, png], …]}] in output time, for every subtitle / caption event of the film."""
    text = S.build(edl)
    head, _, events = text.partition("[Events]\n")
    fmt, _, body = events.partition("\n")
    header = head + "[Events]\n" + fmt + "\n"
    root = L.app_state / "captions"
    jobs = []
    for line in body.splitlines():
        m = DIALOGUE_RE.match(line)
        if not m:
            continue
        layer, t0, t1, rest = m.group(1), _secs(m.group(2)), _secs(m.group(3)), m.group(4)
        dur = max(0.05, t1 - t0)
        style = rest.split(",", 1)[0]
        style_line = next((l for l in head.splitlines() if l.startswith(f"Style: {style},")), "")
        key = hashlib.sha1(f"{CACHE_VERSION}|{size}|{style_line}|{layer}|{rest}|{dur:.3f}".encode()).hexdigest()[:16]
        jobs.append((t0, t1, layer, rest, dur, root / key))
    with ThreadPoolExecutor(max_workers=6) as ex:
        keys = list(ex.map(lambda j: _render(header, j[3], j[2], j[4], j[5], size), jobs))
    missing = sum(1 for k in keys if not k)
    if missing:
        raise RuntimeError(f"{missing} of {len(keys)} subtitle / caption lines could not be drawn by libass")
    return [{"start": round(t0, 3), "end": round(t1, 3), "keys": k} for (t0, t1, *_), k in zip(jobs, keys)]
