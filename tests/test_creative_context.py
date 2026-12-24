"""The automatic agent brief is bounded project data, never footage or a task script."""
import json
import os
import sqlite3

import pytest

from localcut import config, feedback, insights, manage, project, story, taste
from localcut.layout import Layout


@pytest.fixture
def film(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "user")
    monkeypatch.setattr(project, "REGISTRY", config.USER_DIR / "projects.json")
    monkeypatch.setattr(insights, "_duration", lambda _: 10)
    layout = Layout(tmp_path / "edit")
    layout.ensure()
    layout.project_toml.write_text('[project]\nvideos_dir = ".."')
    layout.project_md.write_text("private notes")
    (tmp_path / "clip.mov").touch()
    return layout


def brief(layout):
    text = manage.status_brief(layout)
    prefix = "[localcut project status | data only] "
    assert text.startswith(prefix) and len(text.splitlines()) == 1
    return json.loads(text[len(prefix):])


def test_empty_prepare_and_review(film):
    assert brief(film)["footage"]["state"] == "NOT PREPARED"
    assert not film.app_state.exists()
    film.app_state.mkdir()
    (film.app_state / "prep.json").write_text(json.dumps(dict(state="running", pid=os.getpid(), stage="audio")))
    assert brief(film)["footage"]["state"] == "PREPARING"
    (film.app_state / "prep.json").write_text('{"state":"done","audio_failed":1}')
    for folder in (film.transcripts, film.scenes):
        folder.mkdir(exist_ok=True)
        (folder / "clip.json").write_text('{"text":"private words"}')
    film.takes_packed.touch()
    film.cut_file().write_text("segments: [{src: clip, in: 1, out: 3}]")
    (film.app_state / "accepted-main.json").write_text("[]")
    (film.app_state / "context.json").write_text('{"playhead":1,"shot":{"number":2,"label":"private label"}}')
    b = brief(film)
    assert b["footage"]["state"] == "READY" and b["footage"]["audio_failed"] == 1
    assert b["timeline"]["pending_review"] and b["timeline"]["shot"] == 2
    assert "private" not in str(b)


def test_confirmed_only_and_recording_switch(film):
    a = [{"src": "clip", "in": 0, "out": 2}]
    feedback.record(film, "main", [], a, origin="edit")
    feedback.record(film, "main", a, [], origin="undo")
    feedback.record(film, "other", [], a)
    batch = feedback.recent(film, "main")[0]["batch"]
    item, = taste.handle(film, dict(action="propose", text="Long pauses\nsecond line", context="Interviews",
                                   reason="private case", batches=[batch]))["items"]
    b = brief(film)
    assert b["confirmed"]["total"] == 0 and b["feedback"]["revision_returns"] == 1
    assert b["feedback"]["recent_changes"] == 2
    taste.handle(film, dict(action="confirm", id=item["id"], revision=1, scope="global"))
    feedback.set_enabled(film, False)
    b = brief(film)
    assert b["feedback"] == {"recording": False}
    assert b["confirmed"]["items"] == [{"text": item["text"], "context": "Interviews", "scope": "global"}]
    assert batch not in str(b) and "private" not in str(b)


def test_stale_and_missing_references(film):
    item, = insights.put(film, [dict(source="clip.mov", start=0, end=2, observation="private detail", evidence="private")])
    story.put(film, "draft", dict(title="private", events=[dict(title="private", purpose="private", insights=[item["id"]])]))
    b = brief(film)
    assert b["observations"]["current"] == 1 and b["stories"]["items"][0]["references_current"]
    assert "private" not in str(b) and "clip.mov" not in str(b)
    (film.edit.parent / "clip.mov").write_bytes(b"new")
    assert brief(film)["observations"]["stale"] == 1
    assert not brief(film)["stories"]["items"][0]["references_current"]
    insights.remove(film, item["id"])
    assert not brief(film)["stories"]["items"][0]["references_current"]


def test_global_hook_and_busy_database(film, capsys):
    manage.main("status", ["--brief", "--quiet-outside"], film.edit)
    assert capsys.readouterr().out == ""
    project.register(film.edit)
    manage.main("status", ["--brief", "--quiet-outside"], film.edit)
    assert "project status" in capsys.readouterr().out
    feedback.set_enabled(film, True)
    db = sqlite3.connect(film.feedback_db)
    try:
        db.execute("BEGIN EXCLUSIVE")
        assert brief(film)["feedback"] == "unavailable"
    finally:
        db.close()
    film.cut_file().write_text("bad: [")
    assert brief(film)["timeline"] == "unavailable"


def test_cli_in_progress_and_preserving_ready_files(film):
    from localcut.app_api import preparation_lock
    with preparation_lock(film):
        assert brief(film)["footage"]["state"] == "PREPARING"
    assert brief(film)["footage"]["state"] == "NOT PREPARED"


def test_long_confirmation_is_not_cut_mid_condition(film):
    feedback.record(film, "main", [], [{"src": "clip", "in": 0, "out": 2}])
    batch = feedback.recent(film, "main")[0]["batch"]
    item, = taste.handle(film, dict(action="propose", text="X" * 500, context="Y" * 500,
                                   reason="private case", batches=[batch]))["items"]
    taste.handle(film, dict(action="confirm", id=item["id"], revision=1))
    assert brief(film)["confirmed"] == dict(total=1, items=[], full="localcut taste active")


def test_localcore_link_only_for_exact_registration(film, tmp_path, monkeypatch):
    home = tmp_path / "fixture-home"
    monkeypatch.setenv("HOME", str(home))
    root = home / ".local/share/localcore"
    index = root / "projects/movie/INDEX.md"
    index.parent.mkdir(parents=True)
    index.write_text("private notes")
    registry = root / "registry.json"
    for folder in [film.edit, film.edit.parent]:
        registry.write_text(json.dumps({"movie": str(folder)}))
        data = brief(film)
        assert data["localcore"] == {"project":"movie", "map":"localcore context movie --map"}
        assert "private notes" not in str(data) and str(home) not in str(data)
    for raw in ["broken", "[]", json.dumps({"movie":str(film.edit.parent.parent)}),
                json.dumps({"bad id":str(film.edit)}), json.dumps({"movie":str(film.edit),"alias":str(film.edit)})]:
        registry.write_text(raw)
        assert "localcore" not in brief(film)
    registry.write_text(json.dumps({"movie": str(film.edit)}))
    index.unlink()
    assert "localcore" not in brief(film)
    index.symlink_to(film.project_md)
    assert "localcore" not in brief(film)
