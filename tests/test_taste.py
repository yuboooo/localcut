"""Preference lifecycle, provenance, stale UI decisions and project isolation."""
from io import StringIO
import json

import pytest

from localcut import config, feedback, taste
from localcut.layout import Layout


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    layout = Layout(tmp_path / "edit")
    layout.edit.mkdir()
    layout.project_toml.touch()
    feedback.record(layout, "main", [], [{"src": "clip", "in": 0, "out": 3}])
    batch = feedback.recent(layout, "main")[0]["batch"]
    return layout, dict(action="propose", text="Keep pauses", context="Interviews",
                        reason="Private evidence", batches=[batch])


def decision(item, action, **fields):
    return dict(action=action, id=item["id"], revision=item["revision"], **fields)


def test_provenance_and_read_only(project):
    layout, proposal = project
    assert taste.handle(layout, {}) == {"items": [], "recording": True}
    assert not layout.taste_db.exists() and not config.USER_DIR.exists()
    for changes in [dict(cut="other"), dict(batches=["missing"]), dict(batches=[]),
                    dict(reason=" "), dict(context=""), dict(scope="global")]:
        with pytest.raises(ValueError):
            taste.handle(layout, {**proposal, **changes})
    item, = taste.handle(layout, proposal)["items"]
    assert item["status"] == "pending" and item["scope"] == "project"
    with pytest.raises(ValueError, match="already"):
        taste.handle(layout, dict(proposal, text="  keep    Pauses"))
    assert not taste.handle(layout, decision(item, "reject"))["items"]
    assert not config.USER_DIR.exists()


def test_revision_and_project_only(project):
    layout, proposal = project
    item, = taste.handle(layout, proposal)["items"]
    edited, = taste.handle(layout, decision(item, "edit", text="Preserve natural pauses"))["items"]
    with pytest.raises(ValueError, match="Reload"):
        taste.handle(layout, decision(item, "confirm"))
    confirmed, = taste.handle(layout, decision(edited, "confirm"))["items"]
    assert confirmed["text"] == "Preserve natural pauses"
    assert confirmed["status"] == "confirmed" and confirmed["scope"] == "project"
    for action in ("reject", "confirm"):
        with pytest.raises(ValueError):
            taste.handle(layout, decision(confirmed, action))
    assert not config.USER_DIR.exists()
    assert not taste.handle(layout, decision(confirmed, "forget"))["items"]


def test_global_privacy_and_explicit_actions(project):
    layout, proposal = project
    config.USER_DIR.mkdir()
    notes = config.USER_DIR / "preferences.md"
    notes.write_text("Handwritten")
    item, = taste.handle(layout, proposal)["items"]
    global_item, = taste.handle(layout, decision(item, "confirm", scope="global"))["items"]
    assert global_item["scope"] == "global" and global_item["status"] == "confirmed"
    assert global_item["id"] != item["id"] and global_item["batches"] == []
    data = (config.USER_DIR / "taste.sqlite3").read_bytes()
    for private in (proposal["reason"], proposal["batches"][0], item["id"]):
        assert private.encode() not in data
    other = Layout(layout.edit.parent / "other")
    other.edit.mkdir()
    other.project_toml.touch()
    assert taste.handle(other, {})["items"] == [global_item]
    assert not other.taste_db.exists()
    with pytest.raises(ValueError, match="globally"):
        taste.handle(layout, proposal)
    another, _ = taste.handle(layout, dict(proposal, text="Trim pauses"))["items"]
    with pytest.raises(ValueError, match="already"):
        taste.handle(layout, decision(another, "confirm", scope="global", text=proposal["text"]))
    assert taste.handle(layout, {})["items"] == [another, global_item]
    assert not taste.handle(other, decision(global_item, "forget"))["items"]
    assert notes.read_text() == "Handwritten"


def test_recording_and_symlinks(project):
    layout, _ = project
    assert not taste.handle(layout, dict(action="recording", enabled=False))["recording"]
    assert taste.handle(layout, dict(action="recording", enabled=True))["recording"]
    layout.taste_db.symlink_to(layout.feedback_db)
    with pytest.raises(ValueError, match="redirected"):
        taste.handle(layout, {})


def test_cli(project, monkeypatch, capsys):
    layout, proposal = project
    args = ["--edit-dir", str(layout.edit)]
    monkeypatch.setattr("sys.stdin", StringIO(json.dumps(dict(proposal, action="confirm"))))
    taste.main([*args, "propose"])
    item, = json.loads(capsys.readouterr().out)["items"]
    assert item["status"] == "pending"
    monkeypatch.setattr("sys.stdin", StringIO(json.dumps(decision(item, "confirm"))))
    with pytest.raises(SystemExit):
        taste.main([*args, "confirm"])
    taste.main([*args, "confirm", "--yes"])
    assert json.loads(capsys.readouterr().out)["items"][0]["status"] == "confirmed"


def test_review_summaries_expire_locally(project):
    layout, proposal = project
    feedback.record(layout, "main", [], [{"src": "a", "in": 0, "out": 1}, {"src": "b", "in": 0, "out": 2}],
                    rejected=["c1"])
    proposal["batches"].append(feedback.recent(layout, "main")[0]["batch"])
    item, = taste.handle(layout, proposal)["items"]
    assert "1 saved" in item["evidence_summary"][0]
    assert "1 rejected, 1 retained" in item["evidence_summary"][1]
    feedback.clear(layout, "main")
    stale, = taste.handle(layout, {})["items"]
    assert all("expired" in line for line in stale["evidence_summary"])
    with pytest.raises(ValueError, match="expired"):
        taste.handle(layout, decision(item, "confirm"))
    assert not taste.handle(layout, decision(item, "reject"))["items"]


def test_active_omits_proposals_and_provenance(project):
    layout, proposal = project
    item, = taste.handle(layout, proposal)["items"]
    active = {"action": "active"}
    assert taste.handle(layout, active) == {"items": []}
    accepted, = taste.handle(layout, decision(item, "confirm"))["items"]
    assert taste.handle(layout, active)["items"] == [
        {"text": proposal["text"], "context": proposal["context"], "scope": "project"}]
    taste.handle(layout, decision(accepted, "forget"))
    assert taste.handle(layout, active)["items"] == []
