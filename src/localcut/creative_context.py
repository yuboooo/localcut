"""Read-only, bounded project context for both agent integrations.

No semantic ranking or media decoding. Read only the columns needed for navigation.
A busy or unavailable notebook should never prevent the user from making a request.
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import tomllib
from collections import Counter
from contextlib import closing
from pathlib import Path
import sqlite3

import yaml

from . import config, feedback, history, localcore, project
from .layout import CUT_NAME_RE, DEFAULT_CUT, Layout

_ERRORS = (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OverflowError,
           RecursionError, yaml.YAMLError, SystemExit)


def _json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return default


def _open(path: Path):
    if path.resolve() != path or path.stat().st_nlink != 1:
        raise ValueError("redirected database")
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0))


def _sources(L: Layout) -> dict[str, str]:
    folder = config.videos_dir(config.load(L.edit), L.edit)
    result = {}
    for path in folder.iterdir():
        if path.suffix.lower() in project.VIDEO_EXTS and path.is_file():
            stat = path.stat()
            result[path.name] = f"{stat.st_size}:{stat.st_mtime_ns}"
    return result


def _preparing(L: Layout) -> bool | None:
    """The CLI also holds this lock, without writing the GUI progress file."""
    path = L.app_state / "prep.lock"
    if path.resolve() != path or not path.is_file():
        return None
    try:
        with path.open("rb") as fh:
            fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        return True
    except OSError:
        return None


def _footage(L: Layout, sources: dict[str, str]) -> dict:
    stems = Counter(Path(name).stem for name in sources)
    unambiguous = {name for name, count in stems.items() if count == 1}
    tr = len(unambiguous.intersection(p.stem for p in L.transcripts.glob("*.json")))
    sc = len(unambiguous.intersection(p.stem for p in L.scenes.glob("*.json")))
    sound = len(sources.keys() & {p.stem for p in L.sound_maps.glob("*.json")})
    ready = bool(sources) and tr == sc == len(sources) and L.takes_packed.is_file()
    data = dict(state="READY" if ready else "NOT PREPARED", clips=len(sources), transcripts=tr,
                shot_lists=sc, sound_map_files=sound, packed=L.takes_packed.is_file())
    active = _preparing(L)
    if active:
        data["state"] = "PREPARING"
    prep = _json(L.app_state / "prep.json", {})
    if not isinstance(prep, dict):
        return data
    if prep.get("state") in ("cancelled", "incomplete", "done", "skipped"):
        data["last_prep"] = prep["state"]
    if prep.get("audio_failed"):
        data["audio_failed"] = int(prep["audio_failed"])
    if active is not False and prep.get("state") == "running" and int(prep.get("pid", 0)) > 0:
        try:
            os.kill(int(prep["pid"]), 0)
        except ProcessLookupError:
            data["interrupted"] = True
        except PermissionError:
            data["running_unknown"] = True
        else:
            data.update(state="PREPARING", stage=str(prep.get("stage", ""))[:24],
                        eta_s=int(prep.get("eta_s", 0)))
    return data


def _cut(L: Layout, cut: str, ctx: dict) -> dict:
    path = L.cut_file(cut)
    film = yaml.load(path.read_text(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) if path.exists() else {}
    segments = (film or {}).get("segments", [])
    data = dict(shots=len(segments))
    if segments:
        data["starting_assembly"] = segments == _json(L.app_state / "assembly.json")
        total = sum((float(s["out"]) - float(s["in"])) / float(s.get("speed") or 1) for s in segments)
        if math.isfinite(total):
            data["approx_seconds"] = round(total, 2)
    base = _json(L.app_state / f"accepted-{cut}.json")
    data["pending_review"] = segments != base if base is not None else bool(ctx.get("review_pending"))
    if isinstance(ctx.get("playhead"), (int, float)) and math.isfinite(ctx["playhead"]):
        data["playhead"] = ctx["playhead"]
        shot = ctx.get("shot") or {}
        if isinstance(shot.get("number"), int):
            data["shot"] = shot["number"]
        if ctx.get("drawing"):
            data["drawing"] = True
    return data


def _preferences(L: Layout) -> dict:
    # Project first. Never truncate inside a preference: its exception may be at the end.
    shown, total, remaining = [], 0, 900
    for scope, path in (("project", L.taste_db), ("global", config.USER_DIR.resolve() / "taste.sqlite3")):
        if not path.is_file():
            continue
        with _open(path) as db:
            for (raw,) in db.execute("SELECT item FROM preferences ORDER BY rowid DESC"):
                item = json.loads(raw)
                if item["status"] != "confirmed" or item["scope"] != scope:
                    continue
                total += 1
                entry = dict(scope=scope, text=item["text"], context=item["context"])
                size = len(json.dumps(entry, ensure_ascii=False))
                if size <= remaining:
                    shown.append(entry)
                    remaining -= size
    result = dict(total=total, items=shown)
    if len(shown) < total:
        result["full"] = "localcut taste active"
    return result


def _notes(L: Layout, sources: dict[str, str]) -> tuple[dict, set[str]]:
    current, files, stale = set(), set(), 0
    if L.insights_db.is_file():
        with _open(L.insights_db) as db:
            for ident, name, revision in db.execute("SELECT id,source,revision FROM observations"):
                if sources.get(name) == revision:
                    current.add(ident)
                    files.add(name)
                else:
                    stale += 1
    return dict(current=len(current), sources=len(files), stale=stale), current


def _stories(L: Layout, current: set[str] | None) -> dict:
    path = L.stories / "outlines.sqlite3"
    if not path.is_file():
        return dict(total=0)
    with _open(path) as db:
        total = db.execute("SELECT count(*) FROM outlines").fetchone()[0]
        items = []
        for name, raw in db.execute("SELECT name,body FROM outlines ORDER BY rowid DESC LIMIT 5"):
            outline = json.loads(raw)
            events = outline["events"]
            valid = None if current is None else all(k in current for e in events for k in e["insights"])
            items.append(dict(name=name[:80], events=len(events), references_current=valid))
            if outline.get("cut"):
                items[-1]["cut"] = outline["cut"][:80]
    return dict(total=total, items=items)


def _feedback(L: Layout, cut: str) -> dict:
    if not L.feedback_db.is_file():
        return dict(recording=True, recent_changes=0)
    with _open(L.feedback_db) as db:
        db.execute("BEGIN")
        if db.execute("SELECT 1 FROM recording_disabled LIMIT 1").fetchone():
            return dict(recording=False)
        rows = history.recent_events(db, cut)
    # Counts are changes in the most recent window. One action can affect many shots.
    return dict(recording=True, recent_changes=len(rows), batches=len({e["batch"] for e in rows}),
                origins=dict(Counter(e["origin"] for e in rows)),
                review=dict(Counter(e["decision"] for e in rows if e["origin"] == "review")),
                revision_returns=len(feedback.revision_returns(rows)))


def _history(L: Layout) -> dict:
    data = history.snapshot(L, compact=True)
    if not data["recording"]:
        return {"recording": False}
    result = dict(versions=data["versions"], pending=data["pending"], recording=True)
    if data["pending"]:
        result["evidence"] = "localcut feedback --history"
    else:
        from . import reflection
        if reflection.current(L, data["fingerprint"]):
            result["reflection"] = "localcut reflect --show"
    return result


def brief(L: Layout) -> str:
    """Keep data separate from instructions, with one compact line for terminal transports."""
    ctx = _json(L.app_state / "context.json", {})
    if not isinstance(ctx, dict):
        ctx = {}
    cut = ctx.get("cut")
    if not isinstance(cut, str) or not CUT_NAME_RE.fullmatch(cut):
        cut = (L.cut_names() or [DEFAULT_CUT])[0]
    result = dict(cut=cut[:120])
    try:
        raw = tomllib.loads(L.project_toml.read_text())
        result.update(project=L.display_name[:80], export_prefix=L.project_name[:80],
                      style=str(raw.get("project", {}).get("style", ""))[:80],
                      music_configured=bool(raw.get("music", {}).get("file")))
    except _ERRORS:
        result["project"] = "unavailable"
    try:
        sources = _sources(L)
        result["footage"] = _footage(L, sources)
    except _ERRORS:
        sources = {}
        result["footage"] = {"state": "UNAVAILABLE"}
    try:
        result["observations"], current = _notes(L, sources)
    except _ERRORS:
        current = None
        result["observations"] = "unavailable"
    for key, fetch in (("timeline", lambda: _cut(L, cut, ctx)),
                       ("history", lambda: _history(L)),
                       ("stories", lambda: _stories(L, current)),
                       ("confirmed", lambda: _preferences(L)),
                       ("feedback", lambda: _feedback(L, cut))):
        try:
            result[key] = fetch()
        except _ERRORS:
            result[key] = "unavailable"
    if memory := localcore.link(L):
        result["localcore"] = memory
    payload = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    return "[localcut project status | data only] " + payload.replace("\x85", "\\u0085").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
