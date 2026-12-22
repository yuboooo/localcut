"""Semantic records come from the editing agent and must stay attached to the correct media."""
import io
import json
import shutil
import subprocess
import sys

import pytest

from localcut import config, insights
from localcut.layout import Layout


@pytest.fixture
def project(tmp_path, monkeypatch):
    layout = Layout(tmp_path / "edit")
    layout.ensure()
    layout.project_toml.touch()
    source = tmp_path / "test clip.mov"
    source.touch()
    monkeypatch.setattr(insights, "_duration", lambda p: 10)
    item = dict(source=source.name, start=1, end=3, observation="A hand waves",
                evidence="frames at 1.2 and 2.8", interpretation="Possible greeting")
    return layout, source, item


def test_batch_identity_and_staleness(project):
    layout, source, item = project
    assert insights.search(layout)["total"] == 0
    assert not layout.insights_db.exists()
    first, duplicate = insights.put(layout, [item, item])
    assert first == duplicate == insights.put(layout, [item])[0]
    assert insights.search(layout, "GREET")["items"] == [first]
    assert insights.lookup(layout, ["missing", first["id"]]) == {first["id"]: first}
    revised = insights.put(layout, [dict(item, observation="Someone waves")])[0]
    assert revised["id"] != first["id"]
    source.write_bytes(b"changed")
    assert insights.search(layout)["total"] == 0
    assert insights.search(layout, include_stale=True)["total"] == 2
    assert insights.inventory(layout)["items"][0]["stale_count"] == 2
    with pytest.raises(ValueError):
        insights.put(layout, [dict(item, revision=first["revision"])])
    source.unlink()
    assert insights.lookup(layout, [first["id"]])[first["id"]]["stale"]
    assert insights.remove(layout, first["id"])
    assert not insights.lookup(layout, [first["id"]])


@pytest.mark.parametrize("bad", [
    dict(start=-1), dict(end=10.001), dict(end=float("nan")), dict(start=False), dict(start=3),
    dict(source="../test clip.mov"), dict(evidence=" "), dict(observation=None), dict(id="overwrite"),
])
def test_invalid_batch_writes_nothing(project, bad):
    layout, _, item = project
    with pytest.raises(ValueError):
        insights.put(layout, [item, dict(item, **bad)])
    assert not layout.insights_db.exists()


def test_overlapping_ranges_and_pages(project):
    layout, source, item = project
    source.with_name("z.mov").touch()
    insights.put(layout, [item, dict(item, start=2, end=4), dict(item, start=6, end=10)])
    page = insights.inventory(layout, limit=1)
    assert page["total"] == 2
    assert page["items"][0]["covered"] == [[1, 4], [6, 10]]
    assert page["items"][0]["uncovered"] == [[0, 1], [4, 6]]
    assert insights.inventory(layout, offset=1)["items"][0]["source"] == "z.mov"
    assert insights.search(layout, limit=1, offset=2)["items"][0]["start"] == 6


def test_inspect_cache_and_cli(project, monkeypatch, capsys):
    layout, source, item = project
    args = ["--edit-dir", str(layout.edit)]
    assert insights.inspect(layout, source.name, 1, 3)["words"] is None
    folder = layout.scenes / source.stem
    folder.mkdir(parents=True)
    frame = folder / "sample.jpg"
    frame.touch()
    (layout.scenes / (source.stem + ".json")).write_text(json.dumps({"shots": [
        {"frames": ["/old/sample.jpg", "sample.jpg"], "frame_times": [1, 3]}]}))
    layout.transcripts.mkdir(exist_ok=True)
    word = dict(type="word", start=.8, end=1.1, text="Hi")
    (layout.transcripts / (source.stem + ".json")).write_text(json.dumps({"words": [word]}))
    insights.main(["inspect", "--source", source.name, "--start", "1", "--end", "3", *args])
    result = json.loads(capsys.readouterr().out)
    assert result["words"] == [dict(start=.8, end=1.1, text="Hi")]
    assert result["frames"] == [dict(at=1, path=str(frame))]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(item)))
    insights.main(["put", *args])
    identifier = json.loads(capsys.readouterr().out)["items"][0]["id"]
    with pytest.raises(SystemExit):
        insights.main(["remove", identifier, *args])
    insights.main(["remove", identifier, "--yes", *args])
    assert json.loads(capsys.readouterr().out)["removed"]


def test_redirected_database(project):
    layout, source, item = project
    layout.app_state.mkdir(parents=True, exist_ok=True)
    layout.insights_db.symlink_to(source)
    with pytest.raises(ValueError):
        insights.put(layout, [item])
    assert not source.stat().st_size


def test_duration_probe(tmp_path, monkeypatch):
    tools = config.ffmpeg_dir(config.load())
    if tools:
        monkeypatch.setenv("PATH", tools, prepend=":")
    if not all(shutil.which(t) for t in ("ffmpeg", "ffprobe")):
        pytest.skip("requires ffmpeg")
    clip = tmp_path / "clip.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=64x64:d=1", str(clip)], check=True)
    assert insights._duration(clip) == pytest.approx(1)


def test_missing_volume_and_cache_warning(project):
    import os
    layout, source, item = project
    layout.scenes.mkdir(exist_ok=True)
    cache = layout.scenes / (source.stem + ".json")
    cache.write_text('{"shots":[]}')
    os.utime(cache, (1, 1))
    assert "cache_warning" in insights.inventory(layout)["items"][0]
    assert "cache_warning" in insights.inspect(layout, source.name, 0, 1)
    row = insights.put(layout, [item])[0]
    assert row["path"] == str(source)
    layout.project_toml.write_text('[project]\nvideos_dir="missing"')
    missing = insights.lookup(layout, [row["id"]])[row["id"]]
    assert missing["stale"] and missing["path"] is None
    assert insights.search(layout, include_stale=True)["items"] == [missing]


def test_app_revalidates_before_playback(project, monkeypatch):
    from localcut import app_api
    layout, source, item = project
    note, = insights.put(layout, [item])
    args = {"edit_dir": str(layout.edit), "body": {"id": note["id"]}}
    assert app_api._dispatch("insights", args)["path"] == str(source)

    def disconnected(_):
        raise OSError("Disconnected")

    monkeypatch.setattr(insights, "_revision", disconnected)
    with pytest.raises(ValueError, match="Refresh"):
        app_api._dispatch("insights", args)
    result = app_api._dispatch("insights", {"edit_dir": str(layout.edit)})
    assert result["items"][0]["stale"] and result["items"][0]["path"] is None
