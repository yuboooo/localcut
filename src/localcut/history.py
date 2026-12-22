"""A bounded view over existing cuts, deliveries and recorded decisions.

Compare segment baselines, or the saved file if no baseline exists. A baseline
can be seeded on open. Neither that fact nor alphabetical order is an approval
or an ancestry claim. No media, source names or free text enter the report.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import hashlib
import itertools
import json
import math
from pathlib import Path
import re
import sqlite3
from statistics import median

import yaml

from . import cutdiff, feedback
from .layout import CUT_NAME_RE, Layout

_MAX_CUTS = 12
_MAX_BYTES = 2_000_000
_MAX_SHOTS = 600  # cutdiff matching is quadratic
_MAX_PAIRS = 12


def _read(path: Path) -> bytes:
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("unsafe history input")
    with path.open("rb") as f:
        raw = f.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("history input too large")
    return raw


def _segments(raw: bytes, basis: str) -> list:
    if basis == "baseline":
        shots = json.loads(raw)
    else:
        data = yaml.load(raw, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        shots = data.get("segments") if isinstance(data, dict) else None
    if not isinstance(shots, list) or not all(isinstance(s, dict) for s in shots):
        raise ValueError("invalid segment list")
    # YAML aliases can create cyclic or exponentially expanding structures.
    # Traverse each container once before comparison or canonical serialization.
    if basis == "file":
        seen, todo = set(), [shots]
        while todo:
            node = todo.pop()
            if isinstance(node, (list, dict)):
                if id(node) in seen:
                    raise ValueError("aliased segment data")
                seen.add(id(node))
                todo.extend(node.values() if isinstance(node, dict) else node)
    return shots


def _metrics(shots: list) -> dict:
    durations = [cutdiff._dur(s) for s in shots]
    mid = median(durations)
    if not math.isfinite(mid) or not all(math.isfinite(v) for v in durations):
        raise ValueError("invalid cut duration")
    return dict(shots=len(shots), median_shot_seconds=round(mid, 3),
                muted_shots=sum(bool(s.get("mute")) for s in shots),
                quiet_music_shots=sum(bool(s.get("quiet_music")) for s in shots),
                subtitled_shots=sum(bool(s.get("subs")) for s in shots),
                captioned_shots=sum(bool(s.get("captions")) for s in shots))


def _compare(a: str, b: str, left: list, right: list) -> dict:
    pair = dict(left=a, right=b)
    if max(len(left), len(right)) > _MAX_SHOTS:
        return dict(pair, skipped="large")
    kinds, fields, examples = Counter(), Counter(), []
    for change in cutdiff.diff(left, right):
        i, j = change["base_index"], change["new_index"]
        keys = [] if i is None or j is None else [
            k for k in feedback._FIELDS if left[i].get(k) != right[j].get(k)]
        kinds.update(change["kinds"])
        fields.update(keys)
        if len(examples) < 3:
            examples.append(dict(left_shot=feedback._snapshot(left, i), right_shot=feedback._snapshot(right, j),
                                 kinds=change["kinds"], fields=keys))
    return dict(pair, counts=dict(kinds), fields=dict(fields), examples=examples)


def _event(cut: str, raw: str) -> dict:
    """Allow only known evidence fields, even for project files from other machines."""
    e = json.loads(raw)
    if (not isinstance(e, dict) or not CUT_NAME_RE.fullmatch(cut) or len(cut) > 120 or
            not re.fullmatch("[0-9a-f]{32}", e["batch"]) or
            not re.fullmatch("[0-9T:+.-]{1,40}", e["at"]) or
            not all(re.fullmatch("[0-9a-f]{24}", e[key]) for key in ("base_revision", "result_revision"))
            or e["origin"] not in ("review", "undo", "redo", "edit", "restore", "save")):
        raise ValueError("invalid change")
    item = {k: e[k] for k in ("batch", "at", "origin", "base_revision", "result_revision")}
    if not isinstance(e["batch_size"], int) or not 0 < e["batch_size"] <= 10**9:
        raise ValueError("invalid batch size")
    item.update(cut=cut, batch_size=e["batch_size"],
                kinds=[k for k in ("added", "trimmed", "moved", "edited", "removed") if k in e["kinds"]],
                fields=[k for k in feedback._FIELDS if k in e.get("fields", [])])
    if e.get("decision") in ("kept", "retained", "rejected"):
        item["decision"] = e["decision"]
    for key in ("before", "proposed", "after"):
        if key in e:
            shot = e[key]
            item[key] = None if shot is None else {
                k: shot[k] for k in ("index", *feedback._VALUES)
                if isinstance(shot.get(k), (float, int)) and math.isfinite(shot[k])}
    return item


def _log(L: Layout) -> tuple[bool, str | None, list]:
    path = feedback._database(L)
    if not path.exists():
        return True, None, []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
        db.execute("BEGIN")
        if not feedback._enabled(db):
            return False, None, []
        prior = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reflection_cursor'").fetchone():
            row = db.execute("SELECT fingerprint FROM reflection_cursor WHERE id=1").fetchone()
            prior = row[0] if row else None
        return True, prior, recent_events(db)


def recent_events(db: sqlite3.Connection, cut: str | None = None) -> list[dict]:
    """Skip malformed records in both foreground and idle review."""
    rows = db.execute("SELECT cut,event FROM changes WHERE length(event)<=8192 AND length(cut)<=120 "
                      "AND (? IS NULL OR cut=?) ORDER BY id DESC LIMIT 20", (cut, cut))
    events = []
    for name, raw in rows:
        try:
            events.append(_event(name, raw))
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
            continue
    return events


def snapshot(L: Layout, *, compact: bool = False) -> dict:
    """Stable across playback, switching cuts, analysis, notebook writes and acknowledgements."""
    enabled, prior, changes = _log(L)
    if not enabled:
        return dict(recording=False, pending=False, fingerprint="", cuts=[], comparisons=[], changes=[])
    names = L.cut_names()
    cuts, skipped, segments, keys = [], [], {}, []
    groups = {}
    assembly_file = L.app_state / "assembly.json"
    try:
        assembly = json.loads(_read(assembly_file)) if assembly_file.is_file() else None
    except (OSError, ValueError, RecursionError):
        assembly = None
    has_exports = L.exports.is_dir() and next(L.exports.glob("*.mp4"), None) is not None
    for name in names[:_MAX_CUTS]:
        try:
            if (len(name) > 120 or not CUT_NAME_RE.fullmatch(name) or not L.cut_file(name).is_file()
                    or L.cut_file(name).resolve() != L.cut_file(name)):
                raise ValueError("invalid cut")
            baseline = L.app_state / f"accepted-{name}.json"
            basis = "baseline" if baseline.is_file() else "file"
            raw = _read(baseline if basis == "baseline" else L.cut_file(name))
            delivered = L.delivered_videos(name) if has_exports else []
            versions = sorted((v, muted) for _, v, muted in delivered)
            item = dict(cut=name, basis=basis, exports=len(versions))
            if versions:
                item["latest_export"] = versions[-1][0]
            shots = _segments(raw, basis)
            if not shots or (shots == assembly and not versions):
                continue
            item.update(_metrics(shots))
            revision = feedback._revision(shots)
            item["segment_group"] = groups.setdefault(revision, len(groups) + 1)
            if not compact:
                segments[name] = shots
            cuts.append(item)
            keys.append((name, revision, versions))
        except (KeyError, ValueError, TypeError, OSError, OverflowError, RecursionError, yaml.YAMLError):
            skipped.append(name[:120])
    fingerprint = hashlib.sha256(json.dumps([keys, changes], sort_keys=True).encode()).hexdigest()
    pending = bool(changes or cuts) and fingerprint != prior
    data = dict(recording=True, pending=pending, fingerprint=fingerprint, versions=len(cuts))
    if compact:
        return data
    pairs = list(itertools.combinations(segments, 2))
    comparisons = [_compare(a, b, segments[a], segments[b]) for a, b in pairs[:_MAX_PAIRS]]
    returns = [dict(cut=name, **r) for name in sorted({e["cut"] for e in changes})
               for r in feedback.revision_returns([e for e in changes if e["cut"] == name])]
    return dict(data, cuts=cuts, comparisons=comparisons, changes=changes, revision_returns=returns,
                omitted_versions=len(skipped) + max(0, len(names) - _MAX_CUTS),
                omitted_pairs=max(0, len(pairs) - _MAX_PAIRS))


def acknowledge(L: Layout, fingerprint: str) -> None:
    """Mark exactly the supplied evidence as considered, never endorse a preference."""
    report = snapshot(L, compact=True)
    if not report["recording"] or report["fingerprint"] != fingerprint:
        raise ValueError("recording disabled or history changed")
    path = feedback._database(L)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=0)) as db, db:
        feedback._setup(db)
        db.execute("BEGIN IMMEDIATE")
        if not feedback._enabled(db):
            raise ValueError("recording disabled")
        db.execute("CREATE TABLE IF NOT EXISTS reflection_cursor (id INTEGER PRIMARY KEY, fingerprint TEXT)")
        db.execute("INSERT OR REPLACE INTO reflection_cursor VALUES (1, ?)", (fingerprint,))
