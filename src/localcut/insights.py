"""Browse project sources and store source-timed observations from the editing agent.

list returns media and cache paths plus intervals already annotated. inspect returns cached
frames and words for --source FILENAME --start S --end E (up to 30s). put reads one JSON
object or an array from stdin: source (file name), start, end (source seconds), observation,
evidence (what was inspected), optional interpretation and revision (from list). Each
distinct record is immutable. search matches text literally, ignoring case. Changes to
the file size or modification time make old observations stale.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import subprocess
import sys
from uuid import uuid4

from . import config, planner
from .layout import Layout


def _path(L: Layout) -> Path:
    path = L.insights_db
    if path.resolve() != path or (path.exists() and path.stat().st_nlink > 1):
        raise ValueError("refusing a symlinked or hard-linked insights database")
    return path


def _sources(L: Layout) -> dict[str, Path]:
    folder = config.videos_dir(config.load(L.edit), L.edit)
    return {p.name: p for p in planner.index_sources(folder)}


def _revision(source: Path) -> str:
    stat = source.stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def _duration(source: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams", "v:0",
         "-show_entries", "stream=duration:format=duration", "-of", "json", str(source)],
        capture_output=True, check=True, timeout=30,
    )
    data = json.loads(result.stdout)
    streams = data.get("streams")
    if streams:
        for stream in (streams[0], data.get("format", {})):
            try:
                seconds = float(stream["duration"])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(seconds) and seconds > 0:
                return seconds
    raise ValueError(f"no measurable video stream in {source.name}")


def _text(item: dict, key: str) -> str:
    value = item.get(key, "")
    if not isinstance(value, str) or len(value) > 4096 or (key != "interpretation" and not value.strip()):
        raise ValueError(f"expected {key} text (up to 4096 characters)")
    return value.strip()


def put(L: Layout, items: list[dict]) -> list[dict]:
    """Validate the whole batch before opening a write transaction. Identical retries reuse IDs."""
    if not isinstance(items, list) or not 1 <= len(items) <= 200:
        raise ValueError("supply 1–200 observations")
    sources = _sources(L)
    media = {}
    rows = []
    for item in items:
        if not isinstance(item, dict) or set(item) - {
            "source", "start", "end", "observation", "evidence", "interpretation", "revision"
        }:
            raise ValueError("expected an observation object with only the documented keys")
        name = _text(item, "source")
        if name not in sources:
            raise ValueError(f"use a project filename from insights list: {name}")
        start, end = item.get("start"), item.get("end")
        if any(type(t) not in (float, int) or not math.isfinite(t) for t in (start, end)) or not 0 <= start < end:
            raise ValueError("expected source seconds 0 <= start < end")
        observation, evidence, interpretation = (_text(item, key) for key in ("observation", "evidence", "interpretation"))
        if name not in media:
            media[name] = _revision(sources[name]), _duration(sources[name])
        revision, seconds = media[name]
        if "revision" in item and item["revision"] != revision:
            raise ValueError(f"{name} changed; inspect the new revision")
        if end > seconds:
            raise ValueError(f"range exceeds video duration of {seconds}s for {name}")
        rows.append(dict(source=name, revision=revision, start=float(start), end=float(end),
                         observation=observation, evidence=evidence, interpretation=interpretation))

    path = _path(L)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS observations (
            id TEXT PRIMARY KEY, source TEXT NOT NULL, revision TEXT NOT NULL,
            start REAL NOT NULL, end REAL NOT NULL, observation TEXT NOT NULL,
            evidence TEXT NOT NULL, interpretation TEXT NOT NULL,
            UNIQUE(source, revision, start, end, observation, evidence, interpretation))""")
        db.execute("BEGIN IMMEDIATE")
        for name, (revision, _) in media.items():
            if _revision(sources[name]) != revision:
                raise ValueError(f"{name} changed while indexing")
        for row in rows:
            values = tuple(row.values())
            db.execute("INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                       (uuid4().hex, *values))
            row["id"] = db.execute("""SELECT id FROM observations WHERE source=? AND revision=? AND
                start=? AND end=? AND observation=? AND evidence=? AND interpretation=?""", values).fetchone()[0]
            row["stale"] = False
            row["path"] = str(sources[row["source"]])
    return rows


def _read(L: Layout, sql: str, params: tuple = ()):
    path = _path(L)
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            for row in db.execute(sql, params):
                yield dict(row)


def _annotate(rows, sources: dict[str, Path]):
    revisions = {}
    for row in rows:
        name = row["source"]
        if name not in revisions:
            try:
                revisions[name] = _revision(sources[name]) if name in sources else None
            except OSError:
                revisions[name] = None
        yield {**row, "stale": revisions[name] != row["revision"],
               "path": str(sources[name]) if revisions[name] is not None else None}


def _available(L: Layout) -> dict[str, Path]:
    try:
        return _sources(L)
    except OSError:
        return {}  # A detached media volume should not make a story unreadable.


def lookup(L: Layout, ids: list[str]) -> dict[str, dict]:
    """Resolve story references. Omit deleted IDs; preserve stale provenance."""
    if not ids or not _path(L).exists():
        return {}
    sources = _available(L)
    result = {}
    for i in range(0, len(ids), 500):
        group = tuple(ids[i:i + 500])
        sql = "SELECT * FROM observations WHERE id IN (" + ",".join("?" for _ in group) + ")"
        result.update((r["id"], r) for r in _annotate(_read(L, sql, group), sources))
    return result


def remove(L: Layout, ident: str) -> bool:
    path = _path(L)
    if not path.exists():
        return False
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA secure_delete=ON")
        return bool(db.execute("DELETE FROM observations WHERE id=?", (ident,)).rowcount)


def search(L: Layout, query: str = "", source: str | None = None, include_stale: bool = False,
           offset: int = 0, limit: int = 20) -> dict:
    sql = "SELECT * FROM observations" + (" WHERE source=?" if source else "") + " ORDER BY source,start,end,id"
    needle = query.casefold()
    items = []
    total = 0
    rows = _read(L, sql, (source,) if source else ())
    for row in _annotate(rows, _available(L)):
        if row["stale"] and not include_stale:
            continue
        if needle and not any(needle in row[k].casefold() for k in ("observation", "interpretation", "evidence", "source", "id")):
            continue
        if offset <= total < offset + limit:
            items.append(row)
        total += 1
    return dict(total=total, offset=offset, items=items)


def _cache_warning(L: Layout, source: Path) -> dict:
    older = [k for k, root in (("shots", L.scenes), ("transcript", L.transcripts))
             if (path := root / (source.stem + ".json")).is_file()
             and path.stat().st_mtime_ns < source.stat().st_mtime_ns]
    if older:
        return {"cache_warning": f"older than source: {', '.join(older)}; inspect the original"}
    return {}


def inventory(L: Layout, source: str | None = None, offset: int = 0, limit: int = 20) -> dict:
    sources = _sources(L)
    if source and source not in sources:
        raise ValueError(f"unknown project file: {source}")
    selected = [sources[source]] if source else list(sources.values())
    items = []
    for path in selected[offset:offset + limit]:
        revision = _revision(path)
        row = dict(source=path.name, path=str(path), revision=revision)
        items.append(row)
        try:
            duration = _duration(path)
        except (subprocess.SubprocessError, ValueError) as exc:
            row["error"] = str(exc)
            continue
        spans = _read(L, "SELECT start,end,revision FROM observations WHERE source=? ORDER BY start", (path.name,))
        covered, stale = [], 0
        for span in spans:
            if span["revision"] != revision:
                stale += 1
            elif covered and span["start"] <= covered[-1][1]:
                covered[-1][1] = max(covered[-1][1], span["end"])
            else:
                covered.append([span["start"], span["end"]])
        gaps = []
        cursor = 0
        for start, end in covered:
            if cursor < start:
                gaps.append([cursor, start])
            cursor = end
        if cursor < duration:
            gaps.append([cursor, duration])
        row.update(duration=duration, covered=covered, uncovered=gaps, stale_count=stale)
        row.update(_cache_warning(L, path))
        if sum(p.stem == path.stem for p in sources.values()) > 1:
            row["cache_warning"] = "ambiguous stem; inspect original"
            continue
        for key, cached in (("sheet", L.scenes / (path.stem + "_sheet.jpg")),
                            ("shots", L.scenes / (path.stem + ".json")),
                            ("frames", L.scenes / path.stem),
                            ("transcript", L.transcripts / (path.stem + ".json"))):
            if cached.exists():
                row[key] = str(cached)
    return dict(total=len(selected), offset=offset, items=items)


def inspect(L: Layout, source: str, start: float, end: float) -> dict:
    """Read existing ingest artifacts only, rebasing old frame paths after a project move."""
    if not 0 <= start < end or end - start > 30:
        raise ValueError("require 0 <= start < end, at most 30 seconds")
    sources = _sources(L)
    if source not in sources:
        raise ValueError(f"unknown project file: {source}")
    path = sources[source]
    stem = path.stem
    if sum(p.stem == stem for p in sources.values()) > 1:
        raise ValueError("ambiguous cache; use evidence on the original instead")
    frames = []
    scene_file = L.scenes / (stem + ".json")
    if scene_file.is_file():
        for shot in json.loads(scene_file.read_text())["shots"]:
            for t, f in zip(shot.get("frame_times", []), shot.get("frames", [])):
                frame = L.scenes / stem / Path(f).name
                if start <= t < end and frame.is_file():
                    frames.append(dict(at=t, path=str(frame)))
    words = None
    if (L.transcripts / (stem + ".json")).is_file():
        words = [dict(start=w["start"], end=w["end"], text=w.get("text", ""))
                 for w in planner.load_words(L.edit, stem)
                 if w.get("start") is not None and w.get("end") is not None and w["start"] < end and w["end"] > start]
    return dict(source=source, revision=_revision(path), start=start, end=end,
                frames=frames if scene_file.is_file() else None, words=words, **_cache_warning(L, path))


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="localcut insights", description=__doc__)
    ap.add_argument("action", choices=["list", "inspect", "put", "search", "remove"])
    ap.add_argument("value", nargs="?", help="search text or observation ID to remove")
    ap.add_argument("--edit-dir", required=True, type=Path)
    ap.add_argument("--source", help="exact project filename")
    ap.add_argument("--start", type=float)
    ap.add_argument("--end", type=float)
    ap.add_argument("--include-stale", action="store_true", help="include old revisions and missing sources in search")
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--yes", action="store_true", help="confirm removal")
    args = ap.parse_args(argv)
    L = Layout(args.edit_dir)
    if not L.project_toml.is_file():
        ap.error("expected an edit directory with project.toml")
    if args.offset < 0 or not 1 <= args.limit <= 200:
        ap.error("use --offset >= 0 and --limit 1..200")
    if args.action in ("list", "put") and args.value is not None:
        ap.error("unexpected argument")
    try:
        if args.action == "put":
            raw = sys.stdin.read(3_000_001)
            if len(raw) > 3_000_000:
                ap.error("batch too large")
            data = json.loads(raw)
            report = {"items": put(L, data if isinstance(data, list) else [data])}
        elif args.action == "inspect":
            if args.source is None or args.start is None or args.end is None:
                ap.error("use inspect --source FILENAME --start S --end E")
            report = inspect(L, args.source, args.start, args.end)
        elif args.action == "remove":
            if not args.value or not args.yes:
                ap.error("use remove ID --yes")
            report = {"removed": remove(L, args.value)}
        elif args.action == "search":
            report = search(L, args.value or "", args.source, args.include_stale, args.offset, args.limit)
        else:
            report = inventory(L, args.source, args.offset, args.limit)
        print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    except (KeyError, TypeError, ValueError, OSError, OverflowError, RecursionError, sqlite3.Error, subprocess.SubprocessError) as exc:
        ap.error(str(exc))
