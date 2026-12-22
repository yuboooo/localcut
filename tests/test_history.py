"""Regression tests for reflection over existing project evidence."""
import json

import pytest

from localcut import creative_context, feedback, history
from localcut.layout import Layout


@pytest.fixture
def film(tmp_path):
    L = Layout(tmp_path / "edit")
    L.ensure()
    L.project_toml.write_text('[project]\nname = "film"')
    return L


def shots(end=4):
    return [dict(src="private.mov", label="private", **{"in": 0, "out": end},
                 captions=[dict(text="private")], mute=True)]


def cut(L, name="main", end=4, baseline=True):
    L.cut_file(name).write_text(json.dumps(dict(segments=shots(end))))
    if baseline:
        L.app_state.mkdir(parents=True, exist_ok=True)
        (L.app_state / f"accepted-{name}.json").write_text(json.dumps(shots(end)))


def test_legacy_versions_and_exports(film, capsys):
    cut(film)
    cut(film, "other", 3, baseline=False)
    (film.app_state / "accepted-orphan.json").write_text(json.dumps(shots()))
    args = ["--edit-dir", str(film.edit)]
    feedback.main(args + ["--history"])
    snapshot = json.loads(capsys.readouterr().out)
    assert "private" not in str(snapshot)
    assert snapshot["pending"] and snapshot["versions"] == 2
    assert snapshot["cuts"][0]["captioned_shots"] == 1
    assert snapshot["cuts"][0]["median_shot_seconds"] == 4
    pair, = snapshot["comparisons"]
    assert pair["counts"] == {"trimmed": 1} and pair["fields"] == {"out": 1}
    assert pair["examples"][0]["right_shot"]["out"] == 3
    assert not film.feedback_db.exists()
    feedback.main(args + ["--reviewed", snapshot["fingerprint"]])
    assert not history.snapshot(film)["pending"]
    cut(film, end=9, baseline=False)  # pending proposal is not approved evidence
    (film.app_state / "context.json").write_text('{"cut":"other"}')
    assert not creative_context._history(film)["pending"]
    film.exports.mkdir(exist_ok=True)
    (film.exports / "film-other-v001.mp4").touch()
    assert creative_context._history(film)["pending"]
    assert history.snapshot(film)["cuts"][1]["latest_export"] == 1
    with pytest.raises(ValueError):
        history.acknowledge(film, snapshot["fingerprint"])


def test_disabled_and_assembly(film):
    cut(film)
    (film.app_state / "assembly.json").write_text(json.dumps(shots()))
    assert not history.snapshot(film)["pending"]
    cut(film, end=3)
    old = history.snapshot(film)
    assert old["pending"]
    feedback.set_enabled(film, False)
    assert not history.snapshot(film)["cuts"]
    assert creative_context._history(film) == {"recording": False}
    with pytest.raises(ValueError):
        history.acknowledge(film, old["fingerprint"])


def test_kept_retained_and_rejected(film):
    feedback.record(film, "main", [], shots() * 3, rejected=["c2"], kept=["c1", "c2", "c9", {}], result=shots()*2)
    s = history.snapshot(film)
    assert [e["decision"] for e in s["changes"]] == ["retained", "rejected", "kept"]
    history.acknowledge(film, s["fingerprint"])
    feedback.record(film, "main", shots() * 2, shots(), origin="edit")
    feedback.record(film, "other", shots(), [], origin="edit")
    feedback.record(film, "main", shots(), shots() * 2, origin="undo")
    s = history.snapshot(film)
    assert s["pending"] and len(s["revision_returns"]) == 1
    assert "private" not in str(s)
    assert "private" not in str(film.feedback_db.read_bytes())


def test_bounds(film):
    for i in range(20):
        cut(film, f"v{i}", end=i+1)
        feedback.record(film, f"v{i}", [], shots()*2)
    snapshot = history.snapshot(film)
    assert len(snapshot["cuts"]) == len(snapshot["comparisons"]) == 12
    assert snapshot["omitted_versions"] == 8
    assert len(snapshot["changes"]) == 20
    assert len(json.dumps(snapshot)) < 50000
    assert snapshot["fingerprint"] == history.snapshot(film, compact=True)["fingerprint"]


def test_corrupt_and_redirected_inputs(film):
    cut(film)
    film.cut_file("alt").write_text("broken: [")
    film.cut_file("link").symlink_to(film.cut_file("main"))
    snapshot = history.snapshot(film)
    assert snapshot["versions"] == 1 and snapshot["omitted_versions"] == 2
    assert snapshot["fingerprint"] == history.snapshot(film, compact=True)["fingerprint"]
    film.feedback_db.symlink_to(film.project_toml)
    with pytest.raises(ValueError):
        history.acknowledge(film, snapshot["fingerprint"])


def test_same_segment_group_and_malformed_logs(film):
    import sqlite3

    cut(film)
    cut(film, "copy", baseline=False)
    cut(film, "other", 6)
    film.cut_file("bad").write_text("segments: &x [*x]")
    film.cut_file("blank").write_text("segments: []")
    feedback.record(film, "main", [], shots(), origin="edit")
    with sqlite3.connect(film.feedback_db) as db:
        db.executemany("INSERT INTO changes(cut,event) VALUES ('main',?)",
                       [("{",), ("[]",), ("null",), ("x" * 10000,)])
    s = history.snapshot(film)
    assert len(s["changes"]) == 1
    assert [item["segment_group"] for item in s["cuts"]] == [1, 1, 2]
    assert s["fingerprint"] == history.snapshot(film, compact=True)["fingerprint"]
    history.acknowledge(film, s["fingerprint"])
    cut(film, "copy")  # opening a version seeds a baseline without changing its segments
    assert not history.snapshot(film)["pending"]
