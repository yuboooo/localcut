from concurrent.futures import ThreadPoolExecutor
import io
import json

import pytest

from localcut import story
from localcut.layout import Layout


@pytest.fixture
def project(tmp_path, monkeypatch):
    layout = Layout(tmp_path / "edit")
    layout.ensure()
    layout.project_toml.touch()
    rows = {k: dict(id=k, source=f"{k}.mov", start=1, end=3, observation="A door opens",
                    evidence="frames", interpretation="An arrival", stale=False) for k in ("a", "b")}
    monkeypatch.setattr(story.insights, "lookup", lambda L, ids: {k: rows[k] for k in ids if k in rows})
    return layout, rows


def outline():
    return dict(title="Opening", events=[
        dict(title="Arrive", purpose="Introduce the location", insights=["a", "b"], uncertainty="Time unknown"),
        dict(title="Recall", purpose="Echo the first image", insights=["a"]),
    ])


def test_story_alternatives_and_reordering(project):
    layout, rows = project
    assert story.list_stories(layout) == {"stories": []}
    assert not layout.stories.exists()
    original = outline()
    first = story.put(layout, "main", original)
    variant = {**original, "events": original["events"][::-1]}
    story.put(layout, "flashback", variant)
    assert [r["name"] for r in story.list_stories(layout)["stories"]] == ["flashback", "main"]
    assert story.show(layout, "main") == dict(**first, events=original["events"], insights=rows, warnings=[])
    assert story.show(layout, "flashback")["events"] == variant["events"]
    with pytest.raises(ValueError, match="conflict"):
        story.put(layout, "main", variant)
    new = story.put(layout, "main", variant, first["revision"])
    assert new["revision"] != first["revision"]
    with pytest.raises(ValueError, match="changed"):
        story.remove(layout, "main", first["revision"])
    story.remove(layout, "main", new["revision"])
    assert len(story.list_stories(layout)["stories"]) == 1
    assert not layout.cut_file().exists()


def test_unavailable_evidence(project):
    layout, rows = project
    story.put(layout, "main", outline())
    rows.pop("a")
    rows["b"]["stale"] = True
    result = story.show(layout, "main")
    assert result["warnings"] == ["Missing insight: a", "Stale insight: b"]
    assert result["events"] == outline()["events"]
    with pytest.raises(ValueError, match="refresh"):
        story.put(layout, "bad", outline())
    assert len(story.list_stories(layout)["stories"]) == 1


@pytest.mark.parametrize("patch", [{"insights": []}, {"purpose": ""}, {"insights": "a"}, {"extra": True}])
def test_invalid(project, patch):
    layout, _ = project
    bad = outline()
    bad["events"][0].update(patch)
    with pytest.raises(ValueError):
        story.put(layout, "main", bad)
    assert not layout.stories.exists()


def test_concurrent_update(project):
    layout, _ = project
    revision = story.put(layout, "main", outline())["revision"]

    def write(title):
        try:
            story.put(layout, "main", {**outline(), "title": title}, revision)
            return title
        except ValueError as e:
            assert "conflict" in str(e)
            return None

    with ThreadPoolExecutor(2) as pool:
        winners = list(filter(None, pool.map(write, ["left", "right"])))
    assert winners == [story.show(layout, "main")["title"]]


def test_story_cli(project, monkeypatch, capsys):
    layout, _ = project
    args = ["--edit-dir", str(layout.edit)]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(outline())))
    story.main(["put", "main", *args])
    revision = json.loads(capsys.readouterr().out)["revision"]
    with pytest.raises(SystemExit):
        story.main(["remove", "main", *args])
    assert story.show(layout, "main")["revision"] == revision
    story.main(["remove", "main", "--revision", revision, *args])
    assert story.list_stories(layout)["stories"] == []


def test_no_symlink_writes(project, tmp_path):
    layout, _ = project
    layout.stories.parent.mkdir(exist_ok=True, parents=True)
    layout.stories.symlink_to(tmp_path)
    with pytest.raises(ValueError, match="symlink"):
        story.put(layout, "main", outline())
    assert not (tmp_path / "outlines.sqlite3").exists()


def test_insights_to_story_lifecycle(tmp_path, monkeypatch):
    layout = Layout(tmp_path / "edit")
    layout.ensure()
    layout.project_toml.write_text('[project]\nvideos_dir = ".."\n')
    monkeypatch.setattr(story.insights, "_duration", lambda source: 10)
    items = []
    for name in ("one.mov", "two.mov"):
        (tmp_path / name).touch()
        items.append(dict(source=name, start=1, end=2, observation="Door opens", evidence="Sheet"))
    refs = [row["id"] for row in story.insights.put(layout, items)]
    event = dict(title="Arrive", purpose="Introduce the location", insights=refs)
    story.put(layout, "main", dict(title="Trip", events=[event]))
    result = story.show(layout, "main")
    assert not result["warnings"]
    assert [result["insights"][ref]["source"] for ref in refs] == ["one.mov", "two.mov"]
    (tmp_path / "two.mov").write_bytes(b"new")
    story.insights.remove(layout, refs[0])
    assert story.show(layout, "main")["warnings"] == [
        f"Missing insight: {refs[0]}", f"Stale insight: {refs[1]}"]


def test_link_revise_and_share(project, monkeypatch, capsys):
    layout, _ = project
    layout.cut_file("variant").touch()
    args = ["put", "draft", "--edit-dir", str(layout.edit)]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(outline())))
    story.main([*args, "--cut", "variant"])
    revision = json.loads(capsys.readouterr().out)["revision"]
    assert story.list_stories(layout)["stories"][0]["cut"] == "variant"
    revision = story.put(layout, "draft", outline(), revision)["revision"]
    assert story.show(layout, "draft")["cut"] == "variant"
    layout.cut_file("variant").unlink()
    assert story.show(layout, "draft")["events"] == outline()["events"]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(outline())))
    story.main([*args, "--revision", revision, "--shared"])
    assert story.list_stories(layout)["stories"][0]["cut"] is None
    with pytest.raises(ValueError, match="unknown related cut"):
        story.put(layout, "invalid", dict(outline(), cut="missing"))
