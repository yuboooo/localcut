"""Project-local preparation queue. Reconcile under the existing ingest lock.

The queue holds one desired revision per clip. Atomic output files are checkpoints:
after interruption reconcile from disk instead of trusting the last progress line.
No project-supplied path is used to select files to move or tasks to execute.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

from . import config, moments, project
from .layout import Layout


def _read(path: Path) -> dict:
    if path.is_symlink():
        raise ValueError("redirected preparation cache")
    try:
        obj = json.loads(path.read_text())
        return obj if isinstance(obj, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _stamp(source: Path) -> list:
    info = source.stat()
    return [str(source), info.st_size, info.st_mtime_ns]


def _local(path: Path):
    if path.resolve() != path or (path.is_file() and path.stat().st_nlink != 1):
        raise ValueError("redirected preparation output")


def _outputs(L, v):
    return {"speech": L.transcripts / f"{v.stem}.json", "shots": L.scenes / f"{v.stem}.json",
            "proxy": L.proxies / f"{v.stem}_scan.mp4"}


def _save(L, obj):
    path = L.app_state / "prep-queue.json"
    if _read(path) != obj:
        with tempfile.TemporaryDirectory(dir=L.app_state) as folder:
            tmp = Path(folder) / "queue.json"
            tmp.write_text(json.dumps(obj))
            os.replace(tmp, path)


class FootageChanging(ValueError):
    """Wait for a different source revision before automatic retry."""


def fingerprint(plan):
    return hashlib.sha256(json.dumps(plan.get("revisions", {}), sort_keys=True).encode()).hexdigest()


def reconcile(L: Layout, *, expected=None, retry_audio=False, failed_audio=(), packed=False) -> dict:
    """Check only unless the worker owns the lock and is about to run (expected).
    Retain superseded analysis outside lookup paths. Never invalidate on check.
    """
    folder = config.videos_dir(config.load(L.edit), L.edit)
    videos = sorted(v for v in folder.iterdir() if v.suffix.lower() in project.VIDEO_EXTS and v.is_file())
    if not videos or len({v.stem.casefold() for v in videos}) != len(videos):
        return dict(action="unavailable", pending=0)
    for path in (L.app_state, L.scenes, L.proxies, L.transcripts, L.sound_maps, L.scenes_packed, L.takes_packed):
        _local(path)
    prior = _read(L.app_state / "prep-queue.json")
    old = prior.get("sources", {})
    if not isinstance(old, dict):
        old = {}
    # Key by stem, like the transcript and shot caches. A replaced extension is a new revision too.
    revisions = {v.stem.casefold(): _stamp(v) for v in videos}
    pending, retired, sounds, unavailable = {}, [], {}, []
    legacy_stale = set()
    for v in videos:
        stem = v.stem.casefold()
        stamp, previous = revisions[stem], old.get(stem)
        jobs = []
        # A drive remount changes the absolute path, not the speech or the shot content.
        same = (isinstance(previous, list) and len(previous) == 3 and isinstance(previous[0], str)
                and Path(previous[0]).name == v.name and previous[1:] == stamp[1:])
        for stage, path in _outputs(L, v).items():
            _local(path)
            exists = path.is_file()
            # Legacy projects lack revision metadata. Use the source write time once.
            stale = exists and (not same if previous else path.stat().st_mtime_ns < stamp[2])
            if stale:
                retired.append(path)
                legacy_stale.add(stem)
            if stage != "proxy" and (not exists or stale):
                jobs.append(stage)
        if "shots" in jobs:
            frames = L.scenes / v.stem
            _local(frames)
            _local(L.scenes / (v.stem + "_sheet.jpg"))
            if frames.is_dir():
                for jpg in frames.glob("*.jpg"):
                    _local(jpg)
        sound = L.sound_maps / (v.name + ".json")
        _local(sound)
        if sound.is_file():
            sig = _stamp(sound)
            known = prior.get("sounds")
            if (previous == stamp and isinstance(known, dict) and known.get(v.name) == sig or
                    _read(sound).get("key") == [1, *stamp, moments.STEP]):
                sounds[v.name] = sig
        if v.name not in sounds:
            # Optional failures are retryable manually. Don't restart on every window activation.
            if v.name in failed_audio or (not retry_audio and previous == stamp and
                                          v.name in (prior.get("unavailable") or [])):
                unavailable.append(v.name)
            else:
                jobs.append("audio")
        if jobs:
            pending[v.name] = jobs
    # Adopt the current revision only after stale entries leave the cache. An interrupted
    # worker can then reuse fresh files from already-completed stages on the next pass.
    if expected is not None:
        if expected.get("jobs") != pending or expected.get("revisions") != revisions:
            raise FootageChanging("footage changed during preparation")
        if retired:
            archive = Path(tempfile.mkdtemp(prefix="superseded-", dir=L.app_state))
            for path in retired:
                dest = archive / path.parent.name
                dest.mkdir(exist_ok=True)
                os.replace(path, dest / path.name)
        old.update(revisions)
    else:
        for key, revision in revisions.items():
            if key not in legacy_stale:
                old.setdefault(key, revision)
    # A crash between the final decoder and packing must leave a durable reading job.
    active = sorted(revisions)
    reading = (not (L.takes_packed.is_file() and L.scenes_packed.is_file())
               or (not packed and (bool(prior.get("reading")) or prior.get("active", active) != active))
               or any("speech" in stages or "shots" in stages for stages in pending.values()))
    obj = dict(sources=old, active=active, sounds=sounds, pending=pending, reading=reading, unavailable=unavailable)
    _save(L, obj)
    return dict(action="prepare" if pending or reading else "ready", pending=len(pending),
                jobs=pending, revisions=revisions, reading=reading)


def check_locked(L: Layout) -> dict:
    status = _read(L.app_state / "prep.json")
    if status.get("state") in ("skipped", "cancelled") or (
            status.get("state") == "incomplete" and not status.get("waiting_for")):
        return dict(action="paused", pending=0)
    result = reconcile(L)
    if status.get("waiting_for") == fingerprint(result):
        return dict(action="paused", pending=result["pending"])
    if status.get("state") == "running" and result["action"] == "ready":
        # No supervisor holds the lock. Finish packing if interrupted after the last clip.
        return dict(action="prepare", pending=0)
    return dict(action=result["action"], pending=result["pending"])


def pack_active(L: Layout, videos: list[Path]) -> None:
    """Stage the existing packers against only online clips. Preserve offline caches."""
    from . import pack, scenes
    with tempfile.TemporaryDirectory(dir=L.app_state) as tmp:
        staging = Layout(Path(tmp))
        for folder, dest in ((L.transcripts, staging.transcripts), (L.scenes, staging.scenes)):
            dest.mkdir(parents=True, exist_ok=True)
            for video in videos:
                source = folder / (video.stem + ".json")
                _local(source)
                if source.is_file():
                    shutil.copyfile(source, dest / source.name)
        scenes.pack_scenes(staging.analysis_root)
        pack.main(["--edit-dir", str(staging.edit)])
        os.replace(staging.takes_packed, L.takes_packed)
        os.replace(staging.scenes_packed, L.scenes_packed)
