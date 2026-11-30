"""Read (and resolve) feedback left in the review app — the agent's side of the loop.

    localcut feedback                    open comments + approval gates
    localcut feedback --all              include done / won't-fix
    localcut feedback --done <id> …      mark comments done after addressing them
    localcut feedback --json             machine-readable
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .review.server import _atomic_write, _read_json


def tc(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="localcut feedback")
    ap.add_argument("--edit-dir", type=Path, default=Path("."))
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--done", nargs="*", default=None, metavar="ID")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    edit = args.edit_dir.resolve()
    from .layout import Layout
    fb, rv = Layout(edit).feedback, Layout(edit).gates
    items = _read_json(fb, [])
    if args.done:
        hit = 0
        for it in items:
            if it["id"] in args.done:
                it["status"] = "done"
                hit += 1
        _atomic_write(fb, items)
        print(f"marked {hit} comment(s) done")
        return
    shown = [i for i in sorted(items, key=lambda x: x["t"]) if args.all or i["status"] == "open"]
    gates = _read_json(rv, {})
    if args.json:
        print(json.dumps({"comments": shown, "gates": gates}, ensure_ascii=False, indent=1))
        return
    for g in ("plan", "draft", "final"):
        v = gates.get(g)
        if v:
            print(f"  gate {g:5s}: {v['status']}{' — ' + v['note'] if v.get('note') else ''}  ({v.get('render') or ''} {v['at']})")
    if not shown:
        print("  no open comments")
    for it in shown:
        seg = it.get("segment") or {}
        where = f"#{seg['i'] + 1} {seg['label']} (source {seg['source']} @ {seg['source_time']}s)" if seg else "—"
        print(f"  [{it['id']}] {tc(it['t'])} {it['render'] or ''} | {where}\n      {it['text']}"
              + (f"   ({it['status']})" if it["status"] != "open" else ""))


if __name__ == "__main__":
    main()
