"""Project housekeeping: status, deliver, clean.

    localcut status                       what is in this project: cuts, renders (current / outdated / exported),
                                          deliverables, disk use
    localcut deliver [--cut C] [--render NAME] [--allow-draft] [--force]
                                          copy the final the user approved (the newest, or --render) into exports/ with a clean name, plus its
                                          Resolve timeline (FCPXML) — exports/ holds deliverables only
    localcut clean [--renders] [--yes]    free disk: proxies, temp files and old render segments (all regenerable);
                                          --renders also removes superseded drafts. Dry run without --yes.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from .layout import DEFAULT_CUT, Layout, Render, check_cut_name


# ---------------------------------------------------------------- helpers


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    if p.is_dir():
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink())
    return 0


def _gb(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


def _read(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _ranges(p: Path):
    return (_read(p, {}) or {}).get("ranges")


def is_outdated(L: Layout, r: Render) -> bool | None:
    """True if the cut was re-planned since this render; None if unknown (no snapshot or no plan)."""
    snap, plan = L.snapshot(r.path), L.edl(r.cut)
    if not snap.exists() or not plan.exists():
        return None
    return _ranges(snap) != _ranges(plan)


def export_stem(L: Layout, r: Render) -> str:
    return f"{L.project_name}-{r.cut}-v{r.version:03d}" + ("-nomusic" if r.nomusic else "")


def _clone(src: Path, dst: Path) -> None:
    """APFS clone (instant, no extra disk until either copy changes); plain copy elsewhere."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if subprocess.run(["cp", "-c", str(src), str(dst)], capture_output=True).returncode != 0:
        shutil.copy2(src, dst)


# ---------------------------------------------------------------- status


def status(L: Layout) -> None:
    renders = L.all_renders()
    exported = {p.stem for p in L.exports.iterdir()} if L.exports.is_dir() else set()
    print(f"project  {L.display_name}   ({L.edit})")
    cuts = L.cut_names()
    print("\ncuts/" + ("" if cuts else "   (none — write cuts/main.yaml, then: localcut plan)"))
    for c in cuts:
        plan = L.edl(c)
        if plan.exists():
            e = _read(plan, {})
            t = e.get("total_duration_s", 0)
            stale = L.cut_file(c).stat().st_mtime > plan.stat().st_mtime
            state = f"planned {time.strftime('%m-%d %H:%M', time.localtime(plan.stat().st_mtime))}, " \
                    f"{len(e.get('ranges', []))} segments, {int(t // 60)}:{t % 60:04.1f}" + \
                    ("  — cut list changed since, run: localcut plan --cut " + c if stale else "")
        else:
            state = f"not planned — run: localcut plan --cut {c}"
        print(f"  {c:12s} {state}")
    for c in sorted({r.cut for r in renders}, key=lambda n: (n != DEFAULT_CUT, n)):
        print(f"\nrenders/{c}/")
        mine = [r for r in renders if r.cut == c]
        for r in mine:
            tags = []
            od = is_outdated(L, r)
            tags.append({True: "outdated", False: "current", None: "?"}[od])
            if export_stem(L, r) in exported and r.mode == "final":
                tags.append("★ in exports/")
            vc = verify_counts(L, r)
            tags.append(f"verify {vc[0]} FAIL / {vc[1]} WARN" if vc else "not verified")
            print(f"  {r.name:30s} {_gb(r.path.stat().st_size):>8s}   {' · '.join(tags)}")
    print("\nexports/" + ("   (empty — when the user approves the final: localcut deliver)" if not exported else ""))
    if L.exports.is_dir():
        for p in sorted(L.exports.iterdir()):
            if not p.name.startswith("."):
                print(f"  {p.name}")
    clean = sum(_size(p) for p in L.cleanable())
    print(f"work/    {_gb(_size(L.work))}" + (f" — {_gb(clean)} can be freed: localcut clean --yes" if clean > 1e8 else ""))


# ---------------------------------------------------------------- brief status (for agents; injected every turn)


def status_brief(L: Layout) -> str:
    """A current project map for the agent, without prescribing a sequence of tools."""
    from .creative_context import brief
    return brief(L)


# ---------------------------------------------------------------- deliver


RULE_FAILS = ("repeated shot",)            # rules of the cut list (the user may break them on purpose)


def verify_counts(L: Layout, r: Render, accept_rules: bool = False) -> tuple[int, int] | None:
    """(FAIL, WARN) of the render's self-check; accept_rules: don't count FAILs that are cut-list rules."""
    rep = L.verify_dir(r.path) / "report.md"
    text = rep.read_text(encoding="utf-8") if rep.exists() else ""
    m = re.search(r"\*\*(\d+) FAIL, (\d+) WARN\*\*", text)
    if not m:
        return None
    fails = int(m[1])
    if accept_rules:
        fails -= sum(1 for ln in text.splitlines() if ln.startswith("- FAIL ") and ln[7:].startswith(RULE_FAILS))
    return (fails, int(m[2]))


def deliver(L: Layout, cut: str | None, render: str | None, allow_draft: bool, fcpxml_args,
            force: bool = False, accept_rules: bool = False) -> Path:
    renders = L.all_renders()
    if render:
        pick = next((r for r in renders if r.name == render), None)
        if pick is None:
            raise SystemExit(f"unknown render {render!r} (see: localcut status)")
    else:
        cut = cut or DEFAULT_CUT
        finals = [r for r in renders if r.cut == cut and r.mode == "final" and not r.nomusic]
        if not finals:
            raise SystemExit(f"no final render of cut {cut!r} yet — run: localcut render --final --cut {cut}")
        pick = finals[-1]                                 # the newest final; --render picks another
    if pick.mode != "final" and not allow_draft:
        raise SystemExit(f"{pick.name} is a draft — deliver a final (or pass --allow-draft)")
    vc = verify_counts(L, pick, accept_rules=accept_rules)
    if not force and (vc is None or vc[0] > 0):
        why = "has not been verified" if vc is None else f"failed verification ({vc[0]} FAIL)"
        raise SystemExit(f"{pick.name} {why} — run: localcut verify {L.rel(pick.path)}  (or pass --force)")
    stem = export_stem(L, pick)
    out = L.exports / f"{stem}{pick.path.suffix.lower()}"
    _clone(pick.path, out)
    print(f"video    → {L.rel(out)}")
    from . import config as C, covers
    cfg = C.load(L.edit)
    snap = L.snapshot(pick.path)
    baked = _read(snap, {}).get("_intro") if snap.exists() else None      # the opening the engine drew
    if (cover := covers.apply(L, cfg, out, baked=baked)) is not None:
        intro = " — and it opens the film" if cfg["output"].get("cover_intro") else ""
        print(f"cover    → embedded in the video{intro}; image: {L.rel(cover)}")
    snap = L.snapshot(pick.path)
    if snap.exists():
        fcpxml_args(snap, L.exports / f"{stem}.fcpxml")
        print(f"timeline → {L.rel(L.exports / f'{stem}.fcpxml')}  (import into DaVinci Resolve / Final Cut)")
    else:
        print("timeline: skipped (this render has no EDL snapshot)")
    return out


# ---------------------------------------------------------------- clean


def clean(L: Layout, renders: bool, yes: bool) -> None:
    targets = [p for p in L.cleanable() if p.exists()]
    if renders:
        for c in {r.cut for r in L.all_renders()}:
            drafts = [r for r in L.all_renders() if r.cut == c and r.mode == "draft"]
            for r in drafts[:-1]:                       # keep the newest draft of each cut
                targets += [r.path, L.meta_dir(r.path)]
    total = sum(_size(p) for p in targets)
    if not targets:
        print("nothing to clean")
        return
    for p in targets:
        print(f"  {'remove' if yes else 'would remove'}  {L.rel(p):50s} {_gb(_size(p)):>8s}")
    if not yes:
        print(f"{_gb(total)} would be freed — run again with --yes. Transcripts and shot lists are kept.")
        return
    for p in targets:
        shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
    print(f"freed {_gb(total)}")


# ---------------------------------------------------------------- CLI


def main(cmd: str, argv: list[str], edit: Path, fcpxml_args=None) -> None:
    ap = argparse.ArgumentParser(prog=f"localcut {cmd}")
    ap.add_argument("--edit-dir", type=Path, default=None)
    if cmd == "deliver":
        ap.add_argument("--cut", default=None)
        ap.add_argument("--render", default=None, help="render file name (default: the newest final)")
        ap.add_argument("--allow-draft", action="store_true")
        ap.add_argument("--force", action="store_true", help="deliver even if the render is unverified / failing")
        ap.add_argument("--accept-rules", action="store_true",
                        help="deliver although cut-list rules are broken (e.g. a reused shot); other checks still apply")
    if cmd == "clean":
        ap.add_argument("--renders", action="store_true", help="also remove superseded drafts")
    if cmd == "clean":
        ap.add_argument("--yes", action="store_true", help="actually do it (default: dry run)")
    if cmd == "status":
        ap.add_argument("--brief", action="store_true", help="compact project context with optional LocalCore index reference (data only)")
        ap.add_argument("--quiet-outside", action="store_true",
                        help="print nothing (and succeed) when not inside a localcut project — for global agent hooks")
    args = ap.parse_args(argv)
    brief = getattr(args, "brief", False)
    L = Layout(args.edit_dir.resolve() if args.edit_dir else edit)
    if not L.project_toml.exists():
        if getattr(args, "quiet_outside", False):
            return
        raise SystemExit(f"not a localcut project (no project.toml): {L.edit}")
    if cmd == "status":
        if args.quiet_outside:
            # The global hook runs in unrelated repositories too. A project.toml alone
            # must never opt an arbitrary folder into seeing private preferences.
            from . import project
            try:
                registered = any(row.get("edit_dir") == str(L.edit) for row in project._load())
            except (OSError, ValueError, TypeError, AttributeError):
                return
            if not registered or not L.cuts.is_dir() or not L.project_md.is_file():
                return
        if brief:
            print(status_brief(L))
        else:
            status(L)
    elif cmd == "deliver":
        deliver(L, check_cut_name(args.cut) if args.cut else None, args.render, args.allow_draft, fcpxml_args,
                args.force, args.accept_rules)
    elif cmd == "clean":
        clean(L, args.renders, args.yes)
