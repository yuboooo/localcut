"""Synthetic project tests for cached, optional sound analysis and cancellation."""
import json
import os
import subprocess
import sys

import pytest

from localcut import app_api, cli, moments, scenes, transcribe
from localcut.layout import Layout


@pytest.fixture
def project(tmp_path, monkeypatch):
    layout = Layout(tmp_path / "edit")
    layout.ensure()
    layout.project_toml.write_text('[project]\nvideos_dir = ".."\n')
    layout.transcripts.mkdir(exist_ok=True)
    layout.scenes.mkdir(exist_ok=True)
    clip = tmp_path / "clip.mov"
    clip.touch()
    (layout.transcripts / "clip.json").write_text('{"words":[]}')
    (layout.scenes / "clip.json").write_text('{"shots":[]}')
    monkeypatch.delenv("LOCALCUT_NOTIFY", raising=False)
    monkeypatch.delenv("LOCALCUT_PREP_RUN", raising=False)
    monkeypatch.setattr(app_api, "_probe_many", lambda files: [{"duration": 10} for _ in files])
    return layout, clip


def test_prepare_reuses_maps_across_cli_and_app(project, monkeypatch, capsys):
    layout, clip = project
    calls = []
    monkeypatch.setattr(moments, "_levels", lambda source: calls.append(source))
    app_api.ingest_with_progress(layout)
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith('{"stage"')]
    assert [event["stage"] for event in events].count("audio") == 2
    assert events[-1]["stage"] == "done" and events[-1]["fraction"] == 1
    assert [e["fraction"] for e in events] == sorted(e["fraction"] for e in events)
    assert calls == [clip]
    assert moments.sound_map(layout, clip) is None
    cli.ingest(["--edit-dir", str(layout.edit)])
    assert calls == [clip]
    clip.write_bytes(b"new")
    cli.ingest(["--edit-dir", str(layout.edit), "--skip-audio"])
    assert calls == [clip]
    cli.ingest(["--edit-dir", str(layout.edit)])
    assert calls == [clip, clip]


def test_audio_failure_is_nonfatal(project, monkeypatch):
    layout, _ = project

    def fail(source):
        raise subprocess.CalledProcessError(1, ["ffmpeg"])

    monkeypatch.setattr(moments, "_levels", fail)
    app_api.ingest_with_progress(layout)
    progress = json.loads((layout.app_state / "prep.json").read_text())
    assert progress["state"] == "done"
    assert progress["audio_failed"] == 1
    assert "clip.mov" in progress["warnings"][0]


def test_missing_transcript_is_not_ready(project, monkeypatch):
    layout, _ = project

    def fail(*args, **kwargs):
        raise RuntimeError("unavailable")

    (layout.transcripts / "clip.json").unlink()
    monkeypatch.setattr(transcribe, "transcribe_one", fail)
    monkeypatch.setattr(moments, "_levels", lambda source: None)
    app_api.ingest_with_progress(layout)
    progress = json.loads((layout.app_state / "prep.json").read_text())
    assert progress["state"] == "incomplete"
    assert "unavailable" in progress["warnings"][0]


def test_serialize_and_release(project):
    layout, _ = project
    with app_api.preparation_lock(layout):
        with pytest.raises(SystemExit, match="already running"):
            cli.ingest(["--edit-dir", str(layout.edit)])
    with app_api.preparation_lock(layout):
        pass


def test_cancel_uses_only_live_session(project, monkeypatch):
    layout, _ = project
    layout.app_state.mkdir(exist_ok=True)
    progress = layout.app_state / "prep.json"
    progress.write_text(json.dumps(dict(pid=os.getpid(), state="running", run="../../bad")))
    assert not app_api.request_cancel(layout)
    original = subprocess.Popen

    def sleeper(cmd, **kwargs):
        assert kwargs["start_new_session"]
        worker = original([sys.executable, "-c", "import time; time.sleep(10)"], **kwargs)
        assert not app_api.request_cancel(layout, "wrong-session")
        assert app_api.request_cancel(layout)
        assert app_api.request_cancel(layout)  # two requests for the same worker are harmless
        return worker

    monkeypatch.setattr(subprocess, "Popen", sleeper)
    with pytest.raises(SystemExit):
        app_api.supervise_ingest(layout)
    assert json.loads(progress.read_text())["state"] == "cancelled"
    assert not app_api.request_cancel(layout)


def test_duplicate_stems_never_reuse_another_clips_transcript(project):
    layout, source = project
    source.with_suffix(".mp4").touch()
    app_api.ingest_with_progress(layout)
    progress = json.loads((layout.app_state / "prep.json").read_text())
    assert progress["stage"] == "incomplete"
    assert "base name" in progress["note"]
    with pytest.raises(SystemExit):
        cli.ingest(["--edit-dir", str(layout.edit)])


def test_proxy_not_published_on_failed_encode(project, monkeypatch):
    layout, source = project

    def fail(cmd, **kwargs):
        from pathlib import Path
        Path(cmd[-1]).write_bytes(b"partial")
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        scenes.make_scan_proxy(source, layout.proxies, False)
    assert not (layout.proxies / "clip_scan.mp4").exists()
