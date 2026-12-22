"""Preparation queue regression tests using fake decoders and local files."""
import json
import os

import pytest

from localcut import app_api, moments, scenes, transcribe
from localcut.layout import Layout


@pytest.fixture
def project(tmp_path, monkeypatch):
    layout = Layout(tmp_path / "edit")
    layout.ensure()
    layout.project_toml.write_text('[project]\nvideos_dir = ".."\n')
    layout.transcripts.mkdir(exist_ok=True)
    layout.scenes.mkdir(exist_ok=True)
    clip = tmp_path / "clip.mov"
    clip.write_bytes(b"video")
    calls = []

    def transcribe_one(v, *a, **kw):
        calls.append(("speech", v.name))
        (layout.transcripts / f"{v.stem}.json").write_text('{"words":[]}')

    def scan(v, *a):
        calls.append(("shots", v.name))
        (layout.scenes / f"{v.stem}.json").write_text('{"shots":[]}')

    monkeypatch.delenv("LOCALCUT_NOTIFY", raising=False)
    monkeypatch.setattr(app_api, "_probe_many", lambda files: [{"duration": 10} for _ in files])
    monkeypatch.setattr(moments, "_levels", lambda v: calls.append(("audio", v.name)))
    monkeypatch.setattr(transcribe, "transcribe_one", transcribe_one)
    monkeypatch.setattr(scenes, "process_video", scan)
    return layout, clip, calls


def test_dedupe_incremental_and_replacement(project):
    layout, clip, calls = project
    assert app_api.check_preparation(layout) == dict(action="prepare", pending=1)
    queue = layout.app_state / "prep-queue.json"
    assert json.loads(queue.read_text())["pending"] == {clip.name: ["speech", "shots", "audio"]}
    app_api.ingest_with_progress(layout, automatic=True)
    stamp = queue.stat().st_mtime_ns
    assert app_api.check_preparation(layout)["action"] == "ready"
    app_api.supervise_ingest(layout, automatic=True)
    assert queue.stat().st_mtime_ns == stamp
    assert len(calls) == 3
    other = clip.with_name("new.mp4")
    other.write_bytes(b"video")
    app_api.ingest_with_progress(layout, automatic=True)
    assert calls[3:] == [(stage, other.name) for stage in ("speech", "shots", "audio")]
    packed = layout.takes_packed.stat().st_mtime_ns
    (layout.sound_maps / (other.name + ".json")).unlink()
    app_api.ingest_with_progress(layout, automatic=True)
    assert calls[6:] == [("audio", other.name)]
    assert layout.takes_packed.stat().st_mtime_ns == packed
    mtime = clip.stat().st_mtime_ns
    clip.write_bytes(b"changed")
    os.utime(clip, ns=(mtime, mtime))
    assert app_api.check_preparation(layout)["pending"] == 1
    app_api.ingest_with_progress(layout, automatic=True)
    assert calls[7:] == [(stage, clip.name) for stage in ("speech", "shots", "audio")]
    assert list(layout.app_state.glob("superseded-*/transcripts/clip.json"))
    assert app_api.check_preparation(layout)["action"] == "ready"


@pytest.mark.parametrize("state", ["skipped", "cancelled", "incomplete"])
def test_pause_survives_reopen_and_manual_resume(project, state):
    layout, clip, calls = project
    layout.app_state.mkdir(exist_ok=True)
    app_api._write_prep(layout, dict(state=state))
    assert app_api.check_preparation(layout)["action"] == "paused"
    app_api.supervise_ingest(layout, automatic=True)
    assert not calls
    (layout.transcripts / "clip.json").write_text('{"words":[]}')
    app_api.ingest_with_progress(layout)
    assert calls == [("shots", clip.name), ("audio", clip.name)]
    assert app_api.check_preparation(layout)["action"] == "ready"


def test_no_second_worker_or_unsafe_redirect(project, tmp_path):
    layout, clip, calls = project
    with app_api.preparation_lock(layout):
        assert app_api.check_preparation(layout)["action"] == "running"
    app_api._write_prep(layout, dict(state="running"))
    assert app_api.check_preparation(layout)["action"] == "prepare"
    (layout.scenes / "clip").symlink_to(tmp_path)
    assert app_api.check_preparation(layout)["action"] == "unavailable"
    assert not calls


def test_legacy_and_unreadable_preserve_cache(project, monkeypatch):
    layout, clip, calls = project
    transcript = layout.transcripts / "clip.json"
    transcript.write_text('{"words":[]}')
    os.utime(transcript, (1, 1))
    for _ in range(2):
        assert app_api.check_preparation(layout)["pending"] == 1
    monkeypatch.setattr(app_api, "_probe_many", lambda files: [{"duration": 0}])
    app_api.ingest_with_progress(layout, automatic=True)
    assert transcript.is_file() and not calls
    assert app_api.check_preparation(layout)["action"] == "paused"
    clip.write_bytes(b"complete import")
    assert app_api.check_preparation(layout)["action"] == "prepare"


def test_optional_failure_does_not_loop(project, monkeypatch):
    layout, clip, calls = project
    def fail(_):
        raise ValueError("audio unavailable")

    monkeypatch.setattr(moments, "_levels", fail)
    app_api.ingest_with_progress(layout, automatic=True)
    assert app_api.check_preparation(layout)["action"] == "ready"
    monkeypatch.setattr(moments, "_levels", lambda v: calls.append(("audio", v.name)))
    app_api.ingest_with_progress(layout)
    assert calls[-1] == ("audio", clip.name)

def test_repack_after_crash_with_existing_views(project):
    layout, clip, calls = project
    app_api.ingest_with_progress(layout, automatic=True)
    transcript = layout.transcripts / "clip.json"
    transcript.unlink()
    assert app_api.check_preparation(layout)["action"] == "prepare"
    transcript.write_text('{"words":[]}')
    assert app_api.check_preparation(layout) == {"action": "prepare", "pending": 0}
    app_api.ingest_with_progress(layout, automatic=True)
    assert app_api.check_preparation(layout)["action"] == "ready"
    assert len(calls) == 3


def test_offline_clip_excluded_without_losing_cache(project):
    layout, clip, calls = project
    second = clip.with_name("gone.mov")
    second.write_bytes(b"video")
    app_api.ingest_with_progress(layout, automatic=True)
    assert "gone" in layout.scenes_packed.read_text()
    second.rename(clip.with_name("gone.offline"))
    assert app_api.check_preparation(layout) == {"action": "prepare", "pending": 0}
    app_api.ingest_with_progress(layout, automatic=True)
    assert "gone" not in layout.scenes_packed.read_text()
    assert (layout.scenes / "gone.json").is_file()
    assert len(calls) == 6


def test_legacy_one_stale_stage(project):
    layout, clip, calls = project
    transcript = layout.transcripts / "clip.json"
    transcript.write_text('{"words":[]}')
    os.utime(transcript, (1, 1))
    (layout.scenes / "clip.json").write_text('{"shots":[]}')
    assert app_api.check_preparation(layout)["action"] == "prepare"
    app_api.ingest_with_progress(layout, automatic=True)
    assert calls == [("speech", clip.name), ("audio", clip.name)]
