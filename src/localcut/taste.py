"""Review model-proposed editing preferences. Only confirmed items influence future edits.

localcut taste active  (only confirmed wording, context and scope)
localcut taste list
localcut taste propose < proposal.json
localcut taste confirm --yes < decision.json  (also edit, reject, forget)

A proposal contains text, context, reason, cut and batches (IDs from localcut feedback).
A decision requires id and revision. Confirm defaults to project scope. Set scope to global
only after explicit consent to share the displayed text and context across projects.
Confirm and edit may include revised text and context. Handwritten notes stay separate.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import unicodedata
from uuid import uuid4

from . import config, feedback
from .layout import CUT_NAME_RE, DEFAULT_CUT, Layout


def _checked(path: Path) -> Path:
    if path.resolve() != path or (path.exists() and path.stat().st_nlink > 1):
        raise ValueError("Refusing a redirected preference database.")
    return path


def _paths(L: Layout) -> dict[str, Path]:
    paths = {"project": _checked(L.taste_db), "global": _checked(config.USER_DIR.resolve() / "taste.sqlite3")}
    if paths["project"] == paths["global"]:
        raise ValueError("The preference stores must be separate.")
    return paths


def _field(body: dict, name: str, length: int = 500) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > length or "\0" in value:
        raise ValueError(f"{name} must contain 1–{length} characters.")
    return value.strip()


def _key(item: dict) -> str:
    return json.dumps([" ".join(unicodedata.normalize("NFKC", item[k]).casefold().split())
                       for k in ("text", "context")])


def _history(L: Layout) -> dict[tuple[str, str], list]:
    """Join against the bounded log on demand. Never copy events into either taste database."""
    history = defaultdict(list)
    if L.feedback_db.is_file():
        uri = _checked(L.feedback_db).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            for cut, raw in db.execute("SELECT cut,event FROM changes"):
                event = json.loads(raw)
                history[cut, event["batch"]].append(event)
    return history


def _summary(batch: str, events: list) -> str:
    if not events:
        return f"{batch[:8]} · Evidence expired or cleared."
    first = events[0]
    n = len(events)
    if first["origin"] == "review":
        denied = sum(event["decision"] == "rejected" for event in events)
        kept = sum(event["decision"] == "kept" for event in events)
        count = f"{denied} rejected, {n - denied - kept} retained"
        if kept:
            count += f", {kept} explicitly kept"
    else:
        count = f"{n} saved ({first['origin']})"
    fields = sorted({field for event in events for field in event["kinds"] + event.get("fields", [])})
    missing = first["batch_size"] - n
    suffix = f" · {missing} missing" if missing > 0 else ""
    return f"{batch[:8]} · {count} · {', '.join(fields)}{suffix}"


def _proposal(history: dict, body: dict) -> dict:
    cut = body.get("cut", DEFAULT_CUT)
    if not isinstance(cut, str) or not CUT_NAME_RE.fullmatch(cut):
        raise ValueError("Invalid cut name.")
    batches = body.get("batches")
    if (not isinstance(batches, list) or not 1 <= len(batches) <= 20
            or not all(isinstance(b, str) for b in batches)):
        raise ValueError("Provide 1–20 feedback batch IDs.")
    if any((cut, batch) not in history for batch in batches):
        raise ValueError("Unknown or expired feedback batch for this cut.")
    return dict(id="p-" + uuid4().hex, revision=1, status="pending", scope="project", cut=cut,
                text=_field(body, "text"), context=_field(body, "context"), reason=_field(body, "reason", 1200),
                batches=list(dict.fromkeys(batches)))


def _read(path: Path, scope: str) -> list[dict]:
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT item FROM preferences ORDER BY rowid DESC")
        items = [json.loads(row[0]) for row in rows]
    if any(item["scope"] != scope or not item["id"].startswith(scope[0] + "-") for item in items):
        raise ValueError("Preference belongs to the wrong store.")
    return items


def _setup(db: sqlite3.Connection, schema: str) -> None:
    db.execute(f"PRAGMA {schema}.secure_delete=ON")
    db.execute(f"CREATE TABLE IF NOT EXISTS {schema}.preferences "
               "(id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE, item TEXT NOT NULL)")


def _insert(db: sqlite3.Connection, schema: str, item: dict) -> None:
    try:
        db.execute(f"INSERT INTO {schema}.preferences VALUES (?,?,?)",
                   (item["id"], _key(item), json.dumps(item)))
    except sqlite3.IntegrityError as exc:
        raise ValueError("This preference already exists.") from exc


def _mutate(paths: dict[str, Path], action: str, body: dict, proposal: dict | None, history: dict) -> None:
    item_id = proposal["id"] if proposal else _field(body, "id")
    scope = "global" if item_id.startswith("g-") else "project"
    target = body.get("scope", scope)
    promote = action == "confirm" and scope == "project" and target == "global"
    if target != scope and not promote:
        raise ValueError("Only confirmation can change scope.")
    path = paths[scope]
    if not proposal and not path.is_file():
        raise ValueError("Preference no longer exists.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        if promote:
            # A single SQLite transaction moves this preference. The global copy
            # gets a new identity and carries no project metadata or evidence.
            paths["global"].parent.mkdir(parents=True, exist_ok=True)
            db.execute("ATTACH DATABASE ? AS shared", (str(paths["global"]),))
            _setup(db, "shared")
        _setup(db, "main")
        db.execute("BEGIN IMMEDIATE")
        if proposal:
            item = proposal
        else:
            row = db.execute("SELECT item FROM main.preferences WHERE id=?", (item_id,)).fetchone()
            if not row:
                raise ValueError("Preference no longer exists.")
            item = json.loads(row[0])
            if (type(body.get("revision")) is not int or body["revision"] != item["revision"]
                    or item["id"] != item_id or item["scope"] != scope):
                raise ValueError("Preference changed. Reload before reviewing.")
            if action in ("confirm", "reject") and item["status"] != "pending":
                raise ValueError("Only pending proposals can be confirmed or rejected.")
            if action == "confirm" and any((item["cut"], b) not in history for b in item["batches"]):
                raise ValueError("Evidence expired or cleared. Review fresh feedback before confirming.")
            if action == "forget" and item["status"] != "confirmed":
                raise ValueError("Reject pending proposals instead.")
            db.execute("DELETE FROM main.preferences WHERE id=?", (item_id,))
            if action in ("reject", "forget"):
                return
            for name in ("text", "context"):
                if name in body:
                    item[name] = _field(body, name)
            item["revision"] += 1
            if action == "confirm":
                item["status"] = "confirmed"
        if promote:
            item = dict(id="g-" + uuid4().hex, revision=1, scope="global", status="confirmed",
                        text=item["text"], context=item["context"], batches=[], reason="", cut="")
        if scope == "project" and not promote and any(
                _key(other) == _key(item) for other in _read(paths["global"], "global")):
            raise ValueError("This preference already applies globally.")
        _insert(db, "shared" if promote else "main", item)


def handle(L: Layout, body: dict) -> dict:
    """App and CLI share an optimistic revision check for every decision."""
    if not L.project_toml.is_file():
        raise ValueError("Expected an edit directory with project.toml.")
    if not isinstance(body, dict):
        raise ValueError("Expected a JSON object.")
    paths = _paths(L)
    action = body.get("action", "list")
    if action == "active":
        return {"items": [{k: item[k] for k in ("text", "context", "scope")}
                          for scope, path in paths.items() for item in _read(path, scope)
                          if item["status"] == "confirmed"]}
    recording = feedback.enabled(L)
    history = _history(L)
    if action == "recording":
        if type(body.get("enabled")) is not bool:
            raise ValueError("Expected a boolean recording setting.")
        recording = body["enabled"]
        feedback.set_enabled(L, recording)
    elif action in ("propose", "confirm", "edit", "reject", "forget"):
        _mutate(paths, action, body, _proposal(history, body) if action == "propose" else None, history)
    elif action != "list":
        raise ValueError("Unknown preference action.")
    items = [item for scope, path in paths.items() for item in _read(path, scope)]
    for item in items:
        if item["scope"] == "project":
            item["expired"] = any((item["cut"], b) not in history for b in item["batches"])
            item["evidence_summary"] = [_summary(b, history.get((item["cut"], b), [])) for b in item["batches"]]
    return {"items": items, "recording": recording}


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="localcut taste", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", nargs="?", default="list",
                    choices=("active", "list", "propose", "confirm", "edit", "reject", "forget"))
    ap.add_argument("--edit-dir", type=Path, required=True)
    ap.add_argument("--yes", action="store_true", help="apply the user's explicit decision")
    args = ap.parse_args(argv)
    if args.action not in ("active", "list", "propose") and not args.yes:
        ap.error("review decisions require explicit user authorization and --yes")
    try:
        body = {} if args.action in ("active", "list") else json.load(sys.stdin)
        if not isinstance(body, dict):
            raise ValueError("Expected a JSON object.")
        body["action"] = args.action
        print(json.dumps(handle(Layout(args.edit_dir), body), ensure_ascii=False))
    except (OSError, ValueError, sqlite3.Error) as exc:
        ap.error(str(exc))
