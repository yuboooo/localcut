"""Project housekeeping: status, deliver, clean, migrate.

    localcut status                       what is in this project: cuts, renders (current / outdated / exported),
                                          deliverables, open comments, disk use
    localcut deliver [--cut C] [--render NAME] [--allow-draft] [--force]
                                          copy an approved final into exports/ with a clean name, plus its
                                          Resolve timeline (FCPXML) — exports/ holds deliverables only
    localcut clean [--renders] [--yes]    free disk: per-segment clips, proxies, temp files (all regenerable);
                                          --renders also removes superseded drafts. Dry run without --yes.
    localcut migrate [--yes]              move a project from the 0.1 flat layout into the current one
                                          (never deletes; unknown files go to _legacy/). Dry run without --yes.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from .layout import DEFAULT_CUT, Layout, Render, check_cut_name, parse_render, slug

KEEP_TOP = {"project.toml", "project.md", "README.md", "cuts", "music", "covers", "exports", "renders", "review", "work",
            "_legacy", ".DS_Store"}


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


def _legacy_files(L: Layout) -> list[Path]:
    return sorted(p for p in L.edit.iterdir() if p.name not in KEEP_TOP)


def _clone(src: Path, dst: Path) -> None:
    """APFS clone (instant, no extra disk until either copy changes); plain copy elsewhere."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if subprocess.run(["cp", "-c", str(src), str(dst)], capture_output=True).returncode != 0:
        shutil.copy2(src, dst)


# ---------------------------------------------------------------- status


def status(L: Layout) -> None:
    gates = _read(L.gates, {})
    fb = _read(L.feedback, [])
    renders = L.all_renders()
    exported = {p.stem for p in L.exports.iterdir()} if L.exports.is_dir() else set()
    print(f"project  {L.project_name}   ({L.edit})")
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
            for g in ("draft", "final"):
                v = gates.get(g) or {}
                if v.get("render") == r.name:
                    tags.append(f"{g} {v['status'].replace('_', ' ')}")
            if export_stem(L, r) in exported and r.mode == "final":
                tags.append("★ in exports/")
            vc = verify_counts(L, r)
            tags.append(f"verify {vc[0]} FAIL / {vc[1]} WARN" if vc else "not verified")
            print(f"  {r.name:30s} {_gb(r.path.stat().st_size):>8s}   {' · '.join(tags)}")
    print("\nexports/" + ("   (empty — after the final is approved: localcut deliver)" if not exported else ""))
    if L.exports.is_dir():
        for p in sorted(L.exports.iterdir()):
            if not p.name.startswith("."):
                print(f"  {p.name}")
    open_c = sum(1 for x in fb if x.get("status") == "open")
    gs = ", ".join(f"{g} {gates[g]['status'].replace('_', ' ')}" for g in ("plan", "draft", "final") if g in gates)
    print(f"\nreview   {open_c} open comment(s){'; ' + gs if gs else ''}")
    clean = sum(_size(p) for p in L.cleanable())
    print(f"work/    {_gb(_size(L.work))}" + (f" — {_gb(clean)} can be freed: localcut clean --yes" if clean > 1e8 else ""))
    legacy = _legacy_files(L)
    if legacy:
        print(f"\n! {len(legacy)} file(s) from the old layout at the top level — run: localcut migrate")


# ---------------------------------------------------------------- brief status (for agents; injected every turn)


def readiness(L: Layout) -> dict:
    """How much of the footage is prepared, and whether preparation is running right now."""
    import os
    from . import config as C
    from . import project as P
    try:
        vd = C.videos_dir(C.load(L.edit), L.edit)
        videos = [p for p in vd.iterdir() if p.is_file() and p.suffix.lower() in P.VIDEO_EXTS]
    except OSError:
        videos = []
    stems = {v.stem for v in videos}
    tr = {p.stem for p in L.transcripts.glob("*.json")} & stems if L.transcripts.is_dir() else set()
    sc = {p.stem for p in L.scenes.glob("*.json")} & stems if L.scenes.is_dir() else set()
    prep = _read(L.app_state / "prep.json", None)
    running = False
    if prep and prep.get("state") == "running":
        try:
            os.kill(int(prep.get("pid", 0)), 0)
            running = True
        except (OSError, ValueError):
            running = False                     # the process is gone: it was stopped
    if not running:                             # also catch a preparation started without the status file
        import subprocess
        out = subprocess.run(["pgrep", "-f", f"ingest --edit-dir {L.edit}"], capture_output=True, text=True).stdout
        running = bool(out.strip())
    complete = bool(videos) and len(tr) == len(stems) and len(sc) == len(stems) and L.takes_packed.exists()
    return {"videos": len(videos), "transcripts": len(tr), "shots": len(sc), "complete": complete,
            "running": running, "prep": prep}


def status_brief(L: Layout) -> str:
    """A short, current status for an agent working on the project — what is ready and what it may do now."""
    from . import cutdiff
    import yaml
    ctx = _read(L.app_state / "context.json", {}) or {}
    cut = ctx.get("cut") or (L.cut_names() or [DEFAULT_CUT])[0]
    lines = ["[localcut project status — refreshed for every message; trust this over anything said earlier]"]
    segs = []
    if L.cut_file(cut).exists():
        segs = (yaml.safe_load(L.cut_file(cut).read_text(encoding="utf-8")) or {}).get("segments") or []
    if segs:
        t = sum(max(0.0, (float(x.get("out", 0)) - float(x.get("in", 0))) / float(x.get("speed", 1) or 1)) for x in segs)
        others = [c for c in L.cut_names() if c != cut]
        lines.append(f"Project {L.project_name} · cut {cut} ({L.rel(L.cut_file(cut))}) · {int(t // 60)}:{t % 60:04.1f} · "
                     f"{len(segs)} shots" + (f" · other cuts: {', '.join(others)}" if others else ""))
    else:
        lines.append(f"Project {L.project_name} · cut {cut} · empty (no shots yet)")
    r = readiness(L)
    n = r["videos"]
    if r["complete"]:
        lines.append(f"Footage: READY — all {n} clips have transcripts and shot lists (work/takes_packed.md, work/scenes_packed.md).")
        guide = None
    else:
        state = "PREPARING" if r["running"] else "NOT PREPARED"
        p = r["prep"] or {}
        extra = ""
        if r["running"] and p:
            eta = int(p.get("eta_s", 0))
            extra = f" ({int(float(p.get('fraction', 0)) * 100)}%, about {max(1, round(eta / 60))} min left)"
        lines.append(f"Footage: {state}{extra} — transcripts {r['transcripts']}/{n} clips, shot lists {r['shots']}/{n} clips.")
        guide = ("Do not say the footage is ready, and do not plan or cut by content (dialogue, what is in shots) yet. "
                 + ("Tell the user preparation is still running and roughly how long is left; offer to wait, or to work "
                    "only with the clips that are ready or on settings/style." if r["running"] else
                    "Tell the user the footage hasn't been prepared; they can start it from the app (toolbar → Prepare "
                    "Footage) or you can run `localcut app ingest`."))
    import tomllib
    try:
        raw = tomllib.loads(L.project_toml.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    style = raw.get("project", {}).get("style") or "none"
    music = Path(str(raw.get("music", {}).get("file") or "")).name or "none"
    lines.append(f"Style: {style} · music: {music}")
    base = _read(L.app_state / f"accepted-{cut}.json", None)
    if base is not None and L.cut_file(cut).exists():
        pending = len(cutdiff.diff(base, segs))
        if pending:
            lines.append(f"Review: {pending} change(s) to the cut list are waiting for the user to accept or undo in the app.")
    if ctx.get("playhead") is not None:
        shot = ctx.get("shot") or {}
        where = f"shot {shot.get('number')} “{shot.get('label', '')}” (source {shot.get('source')} @ {shot.get('source_time')} s)" if shot else ""
        lines.append(f"User is at {ctx['playhead']} s{', ' + where if where else ''}"
                     + (f"; latest drawing: {ctx['drawing']}" if ctx.get("drawing") else "") + ".")
    if guide:
        lines.append("→ " + guide)
    # next steps for a new project — offered once, in plain words (many users don't know these exist)
    todo = []
    assembly = _read(L.app_state / "assembly.json", None)
    if assembly is not None and segs == assembly:
        todo.append("the cut is still the starting point (every clip, whole, in shooting order) — ask what kind of "
                    "film they want: length, mood, who it's for, which moments matter")
    if style == "none":
        todo.append("no style yet — a style sets the colour look, subtitle look, pacing and music levels; they can pick "
                    "or preview one in Style Library (⇧⌘L), or describe one and you create it")
    if music == "none":
        todo.append("no music — they can add a track in Project Settings (⌘,); you cut to its beat")
    if todo:
        lines.append("Next steps the user may not know about (mention briefly, once, when it fits — don't nag): "
                     + "; ".join(todo) + ".")
    return "\n".join(lines)


# ---------------------------------------------------------------- deliver


def verify_counts(L: Layout, r: Render) -> tuple[int, int] | None:
    rep = L.verify_dir(r.path) / "report.md"
    m = re.search(r"\*\*(\d+) FAIL, (\d+) WARN\*\*", rep.read_text(encoding="utf-8")) if rep.exists() else None
    return (int(m[1]), int(m[2])) if m else None


def deliver(L: Layout, cut: str | None, render: str | None, allow_draft: bool, fcpxml_args,
            force: bool = False) -> Path:
    renders = L.all_renders()
    gates = _read(L.gates, {})
    if render:
        pick = next((r for r in renders if r.name == render), None)
        if pick is None:
            raise SystemExit(f"unknown render {render!r} (see: localcut status)")
    else:
        cut = cut or DEFAULT_CUT
        approved = (gates.get("final") or {})
        pick = next((r for r in renders if r.name == approved.get("render") and r.cut == cut
                     and approved.get("status") == "approved"), None)
        if pick is None:
            finals = [r for r in renders if r.cut == cut and r.mode == "final" and not r.nomusic]
            if not finals:
                raise SystemExit(f"no final render of cut {cut!r} yet — run: localcut render --final --cut {cut}")
            pick = finals[-1]
            print(f"note: no approved final in the review app; delivering the newest final ({pick.name})")
    if pick.mode != "final" and not allow_draft:
        raise SystemExit(f"{pick.name} is a draft — deliver a final (or pass --allow-draft)")
    vc = verify_counts(L, pick)
    if not force and (vc is None or vc[0] > 0):
        why = "has not been verified" if vc is None else f"failed verification ({vc[0]} FAIL)"
        raise SystemExit(f"{pick.name} {why} — run: localcut verify {L.rel(pick.path)}  (or pass --force)")
    stem = export_stem(L, pick)
    out = L.exports / f"{stem}{pick.path.suffix.lower()}"
    _clone(pick.path, out)
    print(f"video    → {L.rel(out)}")
    from . import config as C, covers
    cfg = C.load(L.edit)
    if (cover := covers.apply(L, cfg, out)) is not None:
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
        gates = _read(L.gates, {})
        keep = {(gates.get(g) or {}).get("render") for g in ("draft", "final")}
        for c in {r.cut for r in L.all_renders()}:
            drafts = [r for r in L.all_renders() if r.cut == c and r.mode == "draft"]
            for r in drafts[:-1]:                       # keep the newest draft of each cut
                if r.name not in keep:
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


# ---------------------------------------------------------------- migrate (0.1 flat layout → current)


def _cut_from_name(stem: str, cut_names: set[str]) -> str:
    tokens = [t for t in re.split(r"[_\-.]+", stem.lower()) if t]
    for t in tokens:
        if t in cut_names and t != DEFAULT_CUT:
            return t
    return DEFAULT_CUT


def plan_migration(L: Layout) -> list[tuple[Path, Path]]:
    e = L.edit
    moves: list[tuple[Path, Path]] = []
    claimed: set[Path] = set()

    def mv(src: Path, dst: Path):
        if src.exists() and src not in claimed:
            claimed.add(src)
            moves.append((src, dst))

    # cut lists
    cut_names = set(L.cut_names())
    for p in sorted(e.glob("*.yaml")):
        s = p.stem
        name = DEFAULT_CUT if s == "cut" else (s[4:] if s.startswith("cut_") else (s[:-4] if s.endswith("_cut") else None))
        if name and re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]*$", name):
            name = slug(name) or DEFAULT_CUT
            cut_names.add(name)
            mv(p, L.cut_file(name))
    # plans (regenerated by `localcut plan`, but keep them where the new layout expects them)
    for p in sorted(e.glob("edl*.json")) + sorted(e.glob("*_edl.json")):
        s = p.stem
        name = DEFAULT_CUT if s == "edl" else (s[4:] if s.startswith("edl_") else s[:-4])
        if name in cut_names:
            mv(p, L.edl(name))
    for p in sorted(e.glob("master*.ass")):
        name = DEFAULT_CUT if p.stem == "master" else p.stem[7:]
        if name in cut_names:
            mv(p, L.subs(name))
    # renders, ordered by time within each cut
    vids = [p for p in sorted(e.iterdir()) if p.is_file() and p.suffix.lower() in (".mp4", ".mov")]
    tmp_vids = [p for p in vids if p.name.startswith("base") or re.search(r"\.(prenorm|premusic|music)\.", p.name)]
    for p in tmp_vids:
        mv(p, L.tmp / p.name)
    next_v: dict[str, int] = {}
    for p in sorted((v for v in vids if v not in tmp_vids), key=lambda v: v.stat().st_mtime):
        stem = p.stem.lower()
        cut = _cut_from_name(stem, cut_names)
        mode = "final" if re.search(r"(^|[_\-.])(final|master)", stem) else "draft"
        nomusic = "nomusic" in stem or "no_music" in stem
        v = next_v.setdefault(cut, L.next_version(cut))
        next_v[cut] = v + 1
        new = L.render_dir(cut) / f"{cut}-v{v:03d}-{mode}{'-nomusic' if nomusic else ''}{p.suffix.lower()}"
        mv(p, new)
        mv(e / f"{p.stem}.edl.json", L.snapshot(new))
        mv(e / "verify" / p.stem, L.verify_dir(new))
    # analysis and caches
    for d in ("transcripts", "scenes", "proxies"):
        mv(e / d, L.work / d)
    mv(e / "takes_packed.md", L.takes_packed)
    mv(e / "scenes_packed.md", L.scenes_packed)
    for d in sorted(e.glob("clips_*")):
        mv(d, L.work / "clips" / f"legacy-{d.name[6:]}")
    if L.music.is_dir():
        for p in sorted(L.music.glob("*_beats.*")):
            mv(p, L.beats / p.name)
    mv(e / "feedback.json", L.feedback)
    mv(e / "review.json", L.gates)
    mv(e / ".ingest.log", L.ingest_log)
    for p in sorted(e.glob("_*")):
        if p.is_file() and p.name != "_legacy":
            mv(p, L.tmp / p.name.lstrip("_"))
    for p in sorted(e.glob("*.jpg")):
        if "cover" in p.stem.lower():
            name = slug(p.stem.lower().replace("cover", ""))
            mv(p, L.exports / f"{L.project_name}-{name + '-' if name else ''}cover.jpg")
    # everything else from the old top level → _legacy/, names unchanged (an archive; never deleted)
    for p in _legacy_files(L):
        if p not in claimed:
            mv(p, e / "_legacy" / p.name)
    # no collisions
    seen: set[Path] = set()
    out = []
    for src, dst in moves:
        d, i = dst, 2
        while d in seen or d.exists():
            d = dst.with_name(f"{dst.stem}-{i}{dst.suffix}")
            i += 1
        seen.add(d)
        out.append((src, d))
    return out


def migrate(L: Layout, yes: bool) -> None:
    moves = plan_migration(L)
    if not moves:
        print("already in the current layout — nothing to move")
        L.ensure()
        return
    for src, dst in moves:
        print(f"  {L.rel(src):45s} → {L.rel(dst)}")
    if not yes:
        print(f"\n{len(moves)} move(s). Nothing is deleted; unknown files go to _legacy/. Run again with --yes.")
        return
    renamed = {}
    rows = [(L.rel(s), L.rel(d)) for s, d in moves]
    for src, dst in moves:
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        if parse_render(dst):
            renamed[src.name] = dst.name
    L.ensure()
    for f in (L.feedback, L.gates):                       # comments / approvals point at the new render names
        data = _read(f, None)
        if data is None:
            continue
        items = data if isinstance(data, list) else list(data.values())
        for it in items:
            if isinstance(it, dict) and it.get("render") in renamed:
                it["render"] = renamed[it["render"]]
        f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    log = L.work / "migration-log.md"
    log.write_text("# Layout migration " + time.strftime("%Y-%m-%d %H:%M") + "\n\n| From | To |\n|---|---|\n"
                   + "".join(f"| `{a}` | `{b}` |\n" for a, b in rows), encoding="utf-8")
    print(f"\nmoved {len(moves)} item(s); log: {L.rel(log)}")
    print("next: localcut plan --cut <name> for each cut (refreshes plans for the new layout), then localcut status")


# ---------------------------------------------------------------- CLI


def main(cmd: str, argv: list[str], edit: Path, fcpxml_args=None) -> None:
    ap = argparse.ArgumentParser(prog=f"localcut {cmd}")
    ap.add_argument("--edit-dir", type=Path, default=None)
    if cmd == "deliver":
        ap.add_argument("--cut", default=None)
        ap.add_argument("--render", default=None, help="render file name (default: the approved / newest final)")
        ap.add_argument("--allow-draft", action="store_true")
        ap.add_argument("--force", action="store_true", help="deliver even if the render is unverified / failing")
    if cmd == "clean":
        ap.add_argument("--renders", action="store_true", help="also remove superseded drafts")
    if cmd in ("clean", "migrate"):
        ap.add_argument("--yes", action="store_true", help="actually do it (default: dry run)")
    if cmd == "status":
        ap.add_argument("--brief", action="store_true", help="a few lines for an agent: what is ready, what to do now")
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
        if brief:
            print(status_brief(L))
        else:
            status(L)
    elif cmd == "deliver":
        deliver(L, check_cut_name(args.cut) if args.cut else None, args.render, args.allow_draft, fcpxml_args,
                args.force)
    elif cmd == "clean":
        clean(L, args.renders, args.yes)
    elif cmd == "migrate":
        migrate(L, args.yes)
