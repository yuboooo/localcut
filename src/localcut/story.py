"""Named story outlines grounded in the project's observed source intervals.

Put reads JSON from stdin, e.g. {"title":"A journey","events":[{"title":"Leaving",
"purpose":"Establish the destination","insights":["ID"],"uncertainty":"Time unknown"}]}.
Each event can span multiple sources. Order is editorial. A new name creates an
alternative. To revise an outline, send title and events with --revision from show.
No command edits a cut or rewrites observations.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys
from uuid import uuid4

from . import insights
from .layout import Layout

MAX_INPUT = 1_000_000


def _database(layout: Layout) -> Path:
    path = layout.stories / "outlines.sqlite3"
    if path.resolve() != path or (path.exists() and path.stat().st_nlink > 1):
        raise ValueError("refusing a symlinked or hard-linked story database")
    return path


def _check_name(name: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", name):
        raise ValueError("use a short story name starting with a letter or number (letters, digits, - or _)")


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate(outline: dict) -> list[str]:
    if not isinstance(outline, dict) or set(outline) != {"title", "events"} or not _text(outline["title"]):
        raise ValueError("provide only title (nonempty text) and events")
    if not isinstance(outline["events"], list) or not outline["events"]:
        raise ValueError("events must be a nonempty array")
    ids = {}
    for i, event in enumerate(outline["events"], 1):
        if (not isinstance(event, dict) or event.keys() - {"title", "purpose", "insights", "uncertainty"}
                or not all(_text(event.get(k)) for k in ("title", "purpose"))
                or not isinstance(event.get("uncertainty", ""), str)):
            raise ValueError(f"event {i}: expected title, purpose, insights and optional uncertainty")
        refs = event.get("insights")
        if not isinstance(refs, list) or not refs or not all(_text(ref) for ref in refs):
            raise ValueError(f"event {i}: provide a nonempty array of insight IDs")
        for ref in refs:
            ids[ref] = None
    return list(ids)


def _resolve(layout: Layout, outline: dict) -> dict:
    ids = _validate(outline)
    rows = insights.lookup(layout, ids)
    warnings = []
    for ref in ids:
        if ref not in rows:
            warnings.append(f"Missing insight: {ref}")
        elif rows[ref]["stale"]:
            warnings.append(f"Stale insight: {ref}")
    return {**outline, "insights": rows, "warnings": warnings}


def list_stories(layout: Layout) -> dict:
    """Return a compact catalog, without creating a database or loading media."""
    path = _database(layout)
    if not path.is_file():
        return {"stories": []}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT name, title, revision FROM outlines ORDER BY name")
        return {"stories": [dict(name=n, title=t, revision=r) for n, t, r in rows]}


def show(layout: Layout, name: str) -> dict:
    """Expand current evidence once per ID, including warnings for missing or changed sources."""
    _check_name(name)
    path = _database(layout)
    row = None
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT revision, body FROM outlines WHERE name=?", (name,)).fetchone()
    if row is None:
        raise ValueError(f"unknown story: {name}")
    return dict(name=name, revision=row[0], **_resolve(layout, json.loads(row[1])))


def put(layout: Layout, name: str, outline: dict, revision: str | None = None) -> dict:
    _check_name(name)
    resolved = _resolve(layout, outline)
    if resolved["warnings"]:
        raise ValueError("refresh the evidence first: " + ", ".join(resolved["warnings"][:5]))
    body = json.dumps(outline, ensure_ascii=False)
    path = _database(layout)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = uuid4().hex
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS outlines (name TEXT PRIMARY KEY, title TEXT, revision TEXT, body TEXT)")
        if revision is None:
            changed = db.execute("INSERT INTO outlines VALUES (?, ?, ?, ?) ON CONFLICT(name) DO NOTHING",
                                 (name, outline["title"], new, body))
        else:
            changed = db.execute("UPDATE outlines SET title=?, revision=?, body=? WHERE name=? AND revision=?",
                                 (outline["title"], new, body, name, revision))
        if not changed.rowcount:
            raise ValueError("story conflict: show the current story, merge edits and pass its --revision")
    return dict(name=name, revision=new, title=outline["title"])


def remove(layout: Layout, name: str, revision: str) -> dict:
    _check_name(name)
    path = _database(layout)
    if not path.is_file():
        raise ValueError(f"unknown story: {name}")
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("PRAGMA secure_delete=ON")
        if not db.execute("DELETE FROM outlines WHERE name=? AND revision=?", (name, revision)).rowcount:
            raise ValueError("missing or changed story: check the current --revision")
    return {"removed": name}


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="localcut story", description=__doc__)
    ap.add_argument("action", choices=["list", "show", "put", "remove"])
    ap.add_argument("name", nargs="?")
    ap.add_argument("--revision", help="required to update or remove an existing story")
    ap.add_argument("--edit-dir", type=Path, required=True)
    args = ap.parse_args(argv)
    layout = Layout(args.edit_dir)
    if not layout.project_toml.is_file():
        ap.error("expected an edit directory with project.toml")
    if (args.action == "list") != (args.name is None):
        ap.error("provide a story name for show, put or remove only")
    if args.revision is not None and args.action not in ("put", "remove"):
        ap.error("--revision only applies to put or remove")
    try:
        if args.action == "list":
            result = list_stories(layout)
        elif args.action == "show":
            result = show(layout, args.name)
        elif args.action == "put":
            raw = sys.stdin.read(MAX_INPUT + 1)
            if len(raw) > MAX_INPUT:
                ap.error("outline too large")
            result = put(layout, args.name, json.loads(raw), args.revision)
        else:
            if not args.revision:
                ap.error("remove requires --revision")
            result = remove(layout, args.name, args.revision)
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, sqlite3.Error, RecursionError) as exc:
        ap.error(str(exc))
