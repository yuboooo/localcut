"""Human-readable cut sheet (markdown table) from a planned cut.

The cut sheet is what the editor (a person) reviews next to the draft:
one row per segment with output time, length, source + range, subtitles,
effects and an empty "notes" column for feedback.

Usage:
    localcut sheet [--cut NAME] [--edit-dir DIR] [-o FILE]   (default: work/plans/<cut>/cut_sheet.md)

Every render also gets its own cut sheet in renders/<cut>/.meta/<render>/cut_sheet.md.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .layout import DEFAULT_CUT, Layout


def tc(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def build(edl: dict, title: str) -> str:
    caps = edl.get("captions", [])
    rows = []
    for i, r in enumerate(edl["ranges"], 1):
        t = r["_t"]
        d = (r["end"] - r["start"]) / r.get("speed", 1.0) + r.get("hold_end", 0.0)
        subs = " / ".join(s[2] or s[3] for s in r.get("subs", []) if (s[2] or s[3])) or "(no dialogue)"
        fx = []
        if r.get("speed", 1.0) != 1.0:
            fx.append(f"{r['speed']:g}x speed")
        if r.get("hold_end"):
            fx.append(f"freeze {r['hold_end']:.1f}s")
        if r.get("fit") == "blur":
            fx.append("vertical, blurred fill")
        if r.get("mute"):
            fx.append("muted")
        for c in caps:
            if t - 0.05 <= c["start"] < t + d - 0.05:
                fx.append(f"{c['style']} card \"{c['text'].split(chr(92))[0]}\"")
        rows.append(f"| {i} | {tc(t)} | {d:.1f}s | {r.get('beat', '')} | {r['source']} "
                    f"{r['start']:.1f}–{r['end']:.1f}s | {subs} | {'; '.join(fx)} |  |")
    return "\n".join([
        f"# Cut sheet — {title} (total {tc(edl['total_duration_s'])})", "",
        "How to give feedback: delete a row = drop the segment; move rows = reorder; edit the subtitle text; "
        "or write anything in the Notes column (\"2 s shorter\", \"swap for a funnier line\").", "",
        "| # | Time | Length | Segment | Source + range | Subtitles | Effects / cards | Notes |",
        "|---|---|---|---|---|---|---|---|", *rows, "", "## General notes", "- ", ""])


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="localcut sheet", description="planned cut → cut sheet (markdown)")
    ap.add_argument("--edit-dir", type=Path, default=Path("."))
    ap.add_argument("--cut", default=DEFAULT_CUT)
    ap.add_argument("-o", "--output", type=Path, default=None)
    ap.add_argument("--title", default=None)
    args = ap.parse_args(argv)
    edit = args.edit_dir.resolve()
    L = Layout(edit)
    edl = json.loads(L.edl(args.cut).read_text())
    out = args.output or L.plan_dir(args.cut) / "cut_sheet.md"
    out.write_text(build(edl, args.title or f"{edit.parent.name} — {args.cut}"), encoding="utf-8")
    print(f"cut sheet → {out} ({len(edl['ranges'])} rows)")


if __name__ == "__main__":
    main()
