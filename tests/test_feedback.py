"""Feedback is evidence from committed operations, not a preference store."""
import sqlite3

import pytest
import yaml

from localcut import app_api, feedback
from localcut.layout import Layout


@pytest.fixture
def project(tmp_path, monkeypatch):
    layout = Layout(tmp_path / "edit")
    layout.ensure()
    shots = [{"src": "private.mov", "in": 1, "out": 3, "label": "secret"}]
    app_api.write_cut(layout, "main", {"segments": shots})
    app_api.set_baseline(layout, "main", shots)
    monkeypatch.setattr(app_api, "state", lambda *args, **kwargs: {})
    return layout, shots


def test_review(project):
    layout, shots = project
    proposal = [dict(shots[0], out=4, subs=[[1, 2, "private"]]), dict(shots[0], src="other.mov")]
    app_api.write_cut(layout, "main", {"segments": proposal})
    app_api.resolve(layout, "main", {"rejected": ["c1"]})
    app_api.resolve(layout, "main", {"rejected": []})
    kept, rejected = feedback.recent(layout, "main")
    assert kept["batch"] == rejected["batch"]
    assert kept["origin"] == "review" and kept["decision"] == "retained"
    assert kept["before"] is None and kept["proposed"]["index"] == 1
    assert rejected["decision"] == "rejected" and rejected["fields"] == ["out", "subs"]
    assert rejected["before"]["out"] == 3 and rejected["proposed"]["out"] == 4
    for value in (b"private", b"secret", b"other.mov"):
        assert value not in layout.feedback_db.read_bytes()


def test_noop_restore_and_undo(project):
    layout, shots = project
    app_api.save(layout, "main", {"segments": shots})
    assert feedback.recent(layout, "main") == []
    assert not layout.feedback_db.exists()
    app_api.save(layout, "main", {"segments": [dict(shots[0], out=5)]})
    app_api.save(layout, "main", {"segments": shots, "origin": "undo"})
    undo, edit = feedback.recent(layout, "main")
    assert edit["origin"] == "save" and undo["origin"] == "undo"
    assert edit["base_revision"] == undo["result_revision"]
    version = next(f for f in (layout.tmp / "cut-history").glob("*.yaml")
                   if yaml.safe_load(f.read_text())["segments"][0]["out"] == 5)
    app_api.restore(layout, "main", {"id": version.name})
    assert feedback.recent(layout, "main", 1)[0]["origin"] == "restore"


def test_retention_and_opt_out(project, monkeypatch):
    layout, shots = project
    monkeypatch.setattr(feedback, "MAX_ROWS", 2)
    assert feedback.enabled(layout)
    for cut in ("old", "main", "other"):
        feedback.record(layout, cut, [], shots)
    assert feedback.recent(layout, "old") == []
    feedback.set_enabled(layout, False)
    assert not feedback.enabled(layout)
    assert feedback.clear(layout, "main") == 1
    feedback.record(layout, "main", [], shots)
    assert not feedback.recent(layout, "main") and feedback.recent(layout, "other")
    feedback.set_enabled(layout, True)
    feedback.record(layout, "main", [], shots)
    assert feedback.recent(layout, "main")
    with pytest.raises(ValueError):
        feedback.recent(layout, "main", -1)


def test_busy_log_does_not_break_save(project):
    layout, shots = project
    feedback.set_enabled(layout, True)
    db = sqlite3.connect(layout.feedback_db)
    try:
        db.execute("BEGIN EXCLUSIVE")
        app_api.save(layout, "main", {"segments": [dict(shots[0], out=5)]})
    finally:
        db.close()
    assert app_api._load_cut(layout, "main")["segments"][0]["out"] == 5
    assert feedback.recent(layout, "main") == []


def test_revision_returns_respect_discontinuities():
    def event(i, a, b):
        return {"batch": i, "base_revision": a, "result_revision": b}

    history = [event(1, "a", "b"), event(1, "a", "b"), event(2, "b", "b"),
               event(3, "b", "a"), event(4, "c", "b")]
    assert feedback.revision_returns(history[::-1]) == [{"batch": 3, "returned_to_before_batch": 1}]
