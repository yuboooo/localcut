"""Named story outlines grounded in the project's observed source intervals.

Put reads JSON from stdin, e.g. {"title":"A journey","events":[{"title":"Leaving",
"purpose":"Establish the destination","insights":["ID"],"uncertainty":"Time unknown"}]}.
Each event can span multiple sources. Order is editorial. A new name creates an
alternative. To revise an outline, send title and events with --revision from show.
Use --cut NAME for a version-specific outline, --shared for a project-wide one.
Omission preserves an existing link on revision. New outlines default to shared.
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
from .layout import CUT_NAME_RE, Layout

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
    if not isinstance(outline, dict) or set(outline) - {"title", "events", "cut"} or not _text(outline.get("title")):
        raise ValueError("provide title (nonempty text), events and optionally cut")
    if "cut" in outline and (not isinstance(outline["cut"], str) or not CUT_NAME_RE.fullmatch(outline["cut"])):
        raise ValueError("invalid related cut")
    if not isinstance(outline.get("events"), list) or not outline["events"]:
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
        rows = db.execute("SELECT name, title, revision, json_extract(body, '$.cut') FROM outlines ORDER BY name")
        return {"stories": [dict(name=n, title=t, revision=r, cut=c) for n, t, r, c in rows]}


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
    if isinstance(outline, dict):
        outline = dict(outline)
        if "cut" in outline:
            if outline["cut"] is None:
                del outline["cut"]
            elif outline["cut"] not in layout.cut_names():
                raise ValueError("unknown related cut")
        elif revision is not None:
            # The UPDATE below still checks revision atomically.
            previous = show(layout, name)
            if "cut" in previous:
                outline["cut"] = previous["cut"]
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
    scope = ap.add_mutually_exclusive_group()
    scope.add_argument("--cut", help="link this outline to an existing cut")
    scope.add_argument("--shared", action="store_true", help="remove the link and share across versions")
    ap.add_argument("--revision", help="required to update or remove an existing story")
    ap.add_argument("--edit-dir", type=Path, required=True)
    args = ap.parse_args(argv)
    layout = Layout(args.edit_dir)
    if not layout.project_toml.is_file():
        ap.error("expected an edit directory with project.toml")
    if (args.action == "list") != (args.name is None):
        ap.error("provide a story name for show, put or remove only")
    if (args.cut is not None or args.shared) and args.action != "put":
        ap.error("--cut and --shared only apply to put")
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
            data = json.loads(raw)
            if args.cut is not None or args.shared:
                if not isinstance(data, dict) or "cut" in data:
                    ap.error("supply a JSON object and specify the cut only once")
                data["cut"] = args.cut
            result = put(layout, args.name, data, args.revision)
        else:
            if not args.revision:
                ap.error("remove requires --revision")
            result = remove(layout, args.name, args.revision)
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, sqlite3.Error, RecursionError) as exc:
        ap.error(str(exc))
