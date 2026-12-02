"""Build a styled ASS subtitle file (output timeline) from an EDL.

Two kinds of text:

1. Dialogue subtitles — per EDL range, field "subs": a list of
       [src_start, src_end, "<Chinese>", "<English>"]          (either text may be "")
   in SOURCE seconds. They are mapped to the output timeline
   (output = range start + (src - range in) / speed), clipped to the range, and skipped for
   ranges with speed != 1. Rendered as two lines: Chinese on top, English
   below (style "Sub" / "SubEN").

2. Captions — top-level EDL field "captions": a list of
       {"start": t0, "end": t1, "style": "Title", "text": "...",
        "fade": [in_ms, out_ms], "pos": [x, y]}           (pos optional)
   in OUTPUT seconds: title, Day cards, genre tags, credits, end line.
   "text" may use ASS overrides and \\N for line breaks.

Styles: built-in defaults below (1920x1080 canvas), overridable per EDL via
"ass_styles": {"Sub": {"Fontsize": 44, ...}}.

Usage:
    localcut subs [--cut NAME]   (→ work/plans/<cut>/subs.ass)
The planner sets "subtitles" (path relative to the edit dir) in the EDL; caption_images.py renders each event
with libass for the film engine (preview and export), with these styles.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

FIELDS = ["Name", "Fontname", "Fontsize", "PrimaryColour", "SecondaryColour", "OutlineColour",
          "BackColour", "Bold", "Italic", "Underline", "StrikeOut", "ScaleX", "ScaleY", "Spacing",
          "Angle", "BorderStyle", "Outline", "Shadow", "Alignment", "MarginL", "MarginR", "MarginV",
          "Encoding"]

# Soft dark halo (semi-transparent outline + \blur) keeps white text readable on
# snow / sky without a visible box.
BASE = {"PrimaryColour": "&H00FFFFFF", "SecondaryColour": "&H00FFFFFF", "OutlineColour": "&H78000000",
        "BackColour": "&HA0000000", "Bold": 0, "Italic": 0, "Underline": 0, "StrikeOut": 0,
        "ScaleX": 100, "ScaleY": 100, "Spacing": 0, "Angle": 0, "BorderStyle": 1, "Outline": 1.6,
        "Shadow": 0.8, "Alignment": 2, "MarginL": 80, "MarginR": 80, "MarginV": 56, "Encoding": 1}

# Restrained, cinematic defaults (small white text, soft halo, bilingual) — see styles/xiaohongshu-vlog.md
DEFAULT_STYLES = {
    "Sub":     {"Fontname": "PingFang SC", "Fontsize": 40},
    "SubEN":   {"Fontname": "PingFang SC", "Fontsize": 30, "PrimaryColour": "&H00EDEDED"},
    "Genre":   {"Fontname": "Songti SC", "Fontsize": 50, "Bold": 1, "Spacing": 8, "Alignment": 7,
                "MarginL": 110, "MarginV": 84, "Outline": 3.0, "Shadow": 0},
    "Quote":   {"Fontname": "Songti SC", "Fontsize": 48, "Bold": 1, "Alignment": 2, "MarginV": 150,
                "Outline": 3.0, "Shadow": 0, "Spacing": 2},
    "Title":   {"Fontname": "Songti SC", "Fontsize": 100, "Bold": 1, "Spacing": 10, "Alignment": 5,
                "Outline": 3.5, "Shadow": 0, "OutlineColour": "&H8C202020"},
    "Day":     {"Fontname": "Songti SC", "Fontsize": 72, "Bold": 1, "Spacing": 6, "Alignment": 1,
                "MarginL": 120, "MarginV": 110, "Outline": 3.0, "Shadow": 0},
    "Credits": {"Fontname": "Avenir Next Condensed Heavy", "Fontsize": 64, "Bold": 1, "Italic": 1,
                "Alignment": 5, "Outline": 2.5, "Shadow": 0, "Spacing": 1},
    "End":     {"Fontname": "Songti SC", "Fontsize": 58, "Bold": 1, "Spacing": 8, "Alignment": 5,
                "Outline": 3.0, "Shadow": 0},
}


def ts(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def out_duration(r: dict) -> float:
    return (float(r["end"]) - float(r["start"])) / float(r.get("speed", 1.0)) + float(r.get("hold_end", 0.0))


def esc(text: str) -> str:
    return text.replace("\n", "\\N")


def build(edl: dict) -> str:
    styles = {k: {**BASE, **v} for k, v in DEFAULT_STYLES.items()}
    for k, v in (edl.get("ass_styles") or {}).items():
        styles[k] = {**styles.get(k, BASE), **v}

    events: list[tuple[float, float, str, str]] = []
    off = 0.0
    for r in edl["ranges"]:
        a, b = float(r["start"]), float(r["end"])
        dur = out_duration(r)
        if float(r.get("speed", 1.0)) == 1.0:
            for s0, s1, zh, en in r.get("subs", []):
                s0, s1 = max(float(s0), a), min(float(s1), b)
                if s1 <= s0:
                    continue
                t0, t1 = off + s0 - a, off + s1 - a
                if t1 - t0 < 0.6:          # never flash a cue
                    t1 = min(off + dur, t0 + 0.6)
                lines = []
                if zh:
                    lines.append(esc(zh))
                if en:
                    lines.append("{\\rSubEN\\blur2}" + esc(en) if zh else esc(en))
                events.append((t0, t1, "Sub", "\\N".join(lines)))
        off += dur

    for c in edl.get("captions", []):
        pre = ""
        if c.get("fade"):
            pre += "{\\fad(%d,%d)}" % tuple(c["fade"])
        if c.get("pos"):
            pre += "{\\pos(%d,%d)}" % tuple(c["pos"])
        events.append((float(c["start"]), float(c["end"]), c.get("style", "Sub"), pre + esc(c["text"])))

    # dialogue cues must not overlap each other (later one wins)
    events.sort(key=lambda e: e[0])
    subs = [e for e in events if e[2] == "Sub"]
    for i in range(len(subs) - 1):
        if subs[i][1] > subs[i + 1][0]:
            subs[i] = (subs[i][0], subs[i + 1][0] - 0.01, subs[i][2], subs[i][3])
    events = sorted(subs + [e for e in events if e[2] != "Sub"], key=lambda e: e[0])

    out = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1920", "PlayResY: 1080",
           "WrapStyle: 2", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
           "[V4+ Styles]", "Format: " + ", ".join(FIELDS)]
    for name, st in styles.items():
        out.append("Style: " + ",".join(str(name if f == "Name" else st[f]) for f in FIELDS))
    out += ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for t0, t1, style, text in events:
        layer = 0 if style == "Sub" else 1
        # \blur softens the outline / shadow; on a style without either it blurs the letters themselves
        st = styles.get(style, {})
        edged = float(st.get("Outline", 0) or 0) > 0 or float(st.get("Shadow", 0) or 0) > 0
        blur = ("{\\blur2}" if style == "Sub" else "{\\blur5}") if edged else ""
        out.append(f"Dialogue: {layer},{ts(t0)},{ts(t1)},{style},,0,0,0,,{blur}{text}")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="EDL → styled ASS subtitles (output timeline)")
    ap.add_argument("edl", type=Path)
    ap.add_argument("-o", "--output", type=Path, default=None)
    args = ap.parse_args(argv)
    edl_path = args.edl.resolve()
    edl = json.loads(edl_path.read_text())
    from .layout import find_edit_dir
    out = args.output or find_edit_dir(edl_path.parent) / edl.get("subtitles", "subs.ass")
    text = build(edl)
    out.write_text(text, encoding="utf-8")
    n = sum(1 for ln in text.splitlines() if ln.startswith("Dialogue:"))
    print(f"ass → {out} ({n} events)")


if __name__ == "__main__":
    main()
