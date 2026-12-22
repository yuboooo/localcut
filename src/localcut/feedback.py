"""Bounded project-local edit evidence. No source names, captions, labels or inferred preferences.

A review compares the accepted baseline to a proposal. "retained" only means the change
was not rejected. "kept" means the user explicitly kept that change. Saves compare consecutive files and may include coalesced operations,
undo or redo. Revision fingerprints link reversals without storing the cut lists.
--history compares project cuts and recent decisions. --reviewed acknowledges
the exact project snapshot after considering it, without deciding any preference.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from uuid import uuid4

from . import cutdiff
from .layout import Layout

MAX_ROWS = 2000
_VALUES = ("in", "out", "speed", "hold", "gain_db", "mute", "quiet_music", "bars", "max_out")
_FIELDS = (*_VALUES, "anchor", "subs", "captions", "overlays", "grade", "label", "fit", "type")


def _snapshot(segments: list, index: int | None) -> dict | None:
    if index is None:
        return None
    shot = segments[index]
    values = {k: shot[k] for k in _VALUES if isinstance(shot.get(k), (int, float)) and math.isfinite(shot[k])}
    return {"index": index, **values}


def _revision(segments: list) -> str:
    # The app normalizes in/out to float when saving, including history restores.
    normalized = [{**s, "in": float(s["in"]), "out": float(s["out"])} for s in segments]
    data = json.dumps(normalized, sort_keys=True, default=str).encode()
    return hashlib.sha256(data).hexdigest()[:24]


def _database(L: Layout):
    path = L.feedback_db
    if path.resolve() != path or (path.exists() and path.stat().st_nlink != 1):
        raise ValueError("refusing a symlinked feedback database")
    return path


def _setup(db: sqlite3.Connection) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS changes (id INTEGER PRIMARY KEY, cut TEXT, event TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS recording_disabled (id INTEGER PRIMARY KEY)")


def _enabled(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM recording_disabled").fetchone() is None


def enabled(L: Layout) -> bool:
    if not _database(L).exists():
        return True
    with closing(sqlite3.connect(_database(L).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return _enabled(db)


def set_enabled(L: Layout, enabled: bool) -> None:
    """Project-wide switch. Existing history stays until explicitly cleared."""
    _database(L).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(_database(L))) as db, db:
        _setup(db)
        db.execute("DELETE FROM recording_disabled" if enabled else "INSERT OR IGNORE INTO recording_disabled VALUES (1)")


def record(L: Layout, cut: str, before: list, proposed: list, *,
           origin: str = "save", rejected: list | None = None,
           kept: list | None = None, result: list | None = None) -> None:
    """Best effort after a successful write. A busy or damaged log must never break editing."""
    try:
        if before == proposed:
            return
        changes = cutdiff.diff(before, proposed)
        if not changes:
            return
        review = rejected is not None
        denied = set(rejected or [])
        explicit = {k for k in kept if isinstance(k, str)} if isinstance(kept, list) else set()
        if origin not in ("edit", "undo", "redo", "restore"):
            origin = "save"
        batch = {"batch": uuid4().hex, "at": datetime.now(timezone.utc).isoformat(),
                 "origin": "review" if review else origin, "batch_size": len(changes),
                 "base_revision": _revision(before),
                 "result_revision": _revision(result if result is not None else proposed)}
        rows = []
        for change in changes[-MAX_ROWS:]:
            i, j = change["base_index"], change["new_index"]
            item = {**batch, "id": change["id"], "kinds": change["kinds"],
                    "before": _snapshot(before, i),
                    "proposed" if review else "after": _snapshot(proposed, j)}
            if i is not None and j is not None:
                item["fields"] = [k for k in _FIELDS if before[i].get(k) != proposed[j].get(k)]
            if review:
                item["decision"] = ("rejected" if change["id"] in denied else
                                    "kept" if change["id"] in explicit else "retained")
            rows.append((cut, json.dumps(item)))

        path = _database(L)
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=0)) as db, db:
            _setup(db)
            db.execute("BEGIN IMMEDIATE")
            if not _enabled(db):
                return
            db.executemany("INSERT INTO changes(cut, event) VALUES (?, ?)", rows)
            db.execute("DELETE FROM changes WHERE id <= (SELECT id FROM changes ORDER BY id DESC LIMIT 1 OFFSET ?)",
                       (MAX_ROWS,))
    except Exception as exc:
        logging.getLogger(__name__).warning("Feedback unavailable (%s)", type(exc).__name__)


def recent(L: Layout, cut: str, limit: int = 20) -> list[dict]:
    """Newest changes first. Reading an unused project creates no files."""
    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    if not _database(L).exists():
        return []
    with closing(sqlite3.connect(_database(L).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return [json.loads(row[0]) for row in db.execute(
            "SELECT event FROM changes WHERE cut = ? ORDER BY id DESC LIMIT ?", (cut, limit))]


def clear(L: Layout, cut: str) -> int:
    """Remove only this cut's feedback, preserving project history and other cuts."""
    if not _database(L).exists():
        return 0
    with closing(sqlite3.connect(_database(L))) as db, db:
        db.execute("PRAGMA secure_delete=ON")
        return db.execute("DELETE FROM changes WHERE cut = ?", (cut,)).rowcount


def revision_returns(events: list[dict]) -> list[dict]:
    """Identify returns within a connected chain, without inferring the user's intent.

    Repeated rows in a batch represent one action. A rejected proposal that left
    the revision unchanged is not a reversal. External edits can break the chain.
    """
    returns = []
    seen = {}
    last_batch = previous = None
    for event in reversed(events):
        batch = event["batch"]
        if batch == last_batch:
            continue
        last_batch = batch
        base, result = event["base_revision"], event["result_revision"]
        if base != previous:
            seen.clear()
        previous = result
        if result == base:
            continue
        if result in seen:
            returns.append({"batch": batch, "returned_to_before_batch": seen[result]})
        seen[base] = batch
    return returns


def main(argv: list[str]) -> None:
    """Inspect edit history or manage recording without changing any cut or preference."""
    import argparse
    from pathlib import Path

    from .layout import DEFAULT_CUT, check_cut_name

    ap = argparse.ArgumentParser(prog="localcut feedback", description=__doc__)
    ap.add_argument("--edit-dir", type=Path, required=True)
    ap.add_argument("--cut", default=DEFAULT_CUT, type=check_cut_name)
    ap.add_argument("--limit", type=int, default=20, help="newest changes to show (1–200)")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--recording", choices=("on", "off"), help="change recording for the whole project")
    group.add_argument("--clear", action="store_true", help="clear this cut's feedback only (requires --yes)")
    group.add_argument("--history", action="store_true", help="project-wide cut and decision evidence")
    group.add_argument("--reviewed", metavar="FINGERPRINT", help="mark this project snapshot as considered")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)
    layout = Layout(args.edit_dir)
    if not layout.project_toml.is_file():
        ap.error("expected an edit directory with project.toml")
    if args.clear != args.yes:
        ap.error("use --clear and --yes together")
    try:
        if args.history or args.reviewed is not None:
            from . import history
            if args.history:
                print(json.dumps(history.snapshot(layout)))
            else:
                history.acknowledge(layout, args.reviewed)
                print(json.dumps({"reviewed": args.reviewed}))
            return
        report = {"cut": args.cut}
        if args.recording:
            set_enabled(layout, args.recording == "on")
        elif args.clear:
            report["cleared"] = clear(layout, args.cut)
        else:
            events = recent(layout, args.cut, args.limit)
            report.update(events=events, revision_returns=revision_returns(events))
        report["recording"] = enabled(layout)
        print(json.dumps(report))
    except (OSError, ValueError, sqlite3.Error) as exc:
        ap.error(str(exc))
