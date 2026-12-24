"""Picture edits must never split the dialogue or change the shot clock."""
import xml.etree.ElementTree as ET
from fractions import Fraction

import pytest

from localcut import export_fcpxml, film, planner
from localcut.layout import Layout


@pytest.fixture
def project(tmp_path, monkeypatch):
    for name in ("a", "b"):
        (tmp_path / f"{name}.mp4").touch()
    monkeypatch.setattr(planner, "_video_duration", lambda *_: Fraction(20))
    cfg = dict(project=dict(videos_dir="."), output=dict(fps="60000/1001"), subtitles={}, music={})
    shot = {"src": "a", "in": 2, "out": 5, "gain_db": -4, "subs": [[2.1, 3, "hi", "hi"]]}
    return lambda **kw: planner.plan({"segments": [{**shot, **kw}, shot]}, cfg, tmp_path)


def test_native_picture_only(project, tmp_path):
    before = project()
    assert "cutaways" not in before["ranges"][0]
    clips = [{"src": "b", "in": 1, "at": 0, "dur": 0.8, "fit": "crop"},
             {"src": "a", "in": 9, "at": 0.8, "dur": 0.05}]
    after = project(cutaways=clips)
    assert before["total_duration_s"] == after["total_duration_s"]
    assert after["ranges"][1] == before["ranges"][1]
    assert set(after["sources"]) == {"a", "b"}
    old, new = [film.film_plan(Layout(tmp_path), e, (1920, 1080), subtitles=False) for e in (before, after)]
    a, b = new["ranges"][0].pop("cutaways")
    assert new == old
    assert a["mute"] and b["mute"] and a["fit"] == "crop"
    assert a["path"] == str(tmp_path / "b.mp4")
    assert a["end"] - a["start"] == pytest.approx(b["t"])
    assert b["end"] - b["start"] == pytest.approx(3 * 1001 / 60000)
    assert len(list(tmp_path.iterdir())) == 2


@pytest.mark.parametrize("changes", [{"in": -1}, {"in": 19.9}, {"at": -0.01}, {"at": 3},
                                     {"src": "x"}, {"dur": 0.001}, {"dur": "nan"}, {"mute": False},
                                     {"fit": "other"}, {"zoom": [[1, 2]]}])
def test_invalid_cutaway(project, changes):
    with pytest.raises(SystemExit):
        project(cutaways=[{"src": "a", "in": 0, "at": 0, "dur": 1, **changes}])


def test_overlap(project):
    with pytest.raises(SystemExit, match="overlapping"):
        project(cutaways=[{"src": "a", "in": 0, "at": t, "dur": 1} for t in (0, 0.9)])


def test_video_only_xml(project, monkeypatch, tmp_path):
    monkeypatch.setattr(export_fcpxml, "ffprobe_json", lambda _: {
        "streams": [{"codec_type": "video", "width": 1920, "height": 1080, "avg_frame_rate": "60000/1001"},
                    {"codec_type": "audio"}], "format": {"duration": "20"}})
    edl = project(cutaways=[{"src": "b", "in": 1, "at": 0.8, "dur": 0.5}])
    xml, _, n = export_fcpxml.build(edl, tmp_path, "example", "60000/1001", None, None)
    root = ET.fromstring(xml)
    assert n == 2 and len(root.findall(".//asset")) == 2
    child = root.find(".//spine/asset-clip/asset-clip")
    assert child.get("srcEnable") == "video"
    assert child.get("ref") == root.find(".//asset[@name='b']").get("id")
    assert child.get("duration") == "1001/2000s"


def test_retimed_parent_keeps_insert_at_normal_speed(project, tmp_path):
    zoom = [[0, 0.5, 0.5, 1], [0.4, 0.5, 0.5, 1.2]]
    clip = {"src": "b", "in": 1, "at": 1.5, "dur": 0.5, "zoom": zoom}
    edl = project(speed=2, hold=1, cutaways=[clip])
    result = film.film_plan(Layout(tmp_path), edl, (1280, 720), subtitles=False)
    shot = result["ranges"][0]
    insert, = shot["cutaways"]
    assert shot["speed"] == 2 and shot["hold"] > 0
    assert insert["speed"] == 1 and insert["hold"] == 0 and insert["zoom"] == zoom
    assert insert["t"] == pytest.approx(1.5015)
    assert insert["end"] - insert["start"] == pytest.approx(0.5005)


def test_metadata_cached_by_file_revision(tmp_path, monkeypatch):
    import subprocess

    calls = []
    path = tmp_path / "footage.mov"

    def probe(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="12.500000\n")

    monkeypatch.setattr(subprocess, "run", probe)
    for stamp in (1, 1, 2):
        assert planner._video_duration(path, stamp) == Fraction(25, 2)
    assert len(calls) == 2
