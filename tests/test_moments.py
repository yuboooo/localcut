import json
import shutil
import subprocess

import pytest
import yaml

from localcut import config, feedback, moments
from localcut.layout import Layout


def test_relocated_and_missing_samples(tmp_path):
    source = tmp_path / "a.b.mov"
    layout = Layout(tmp_path / "edit")
    layout.ensure()
    folder = layout.scenes / source.stem
    folder.mkdir(parents=True)
    (folder / "tile.jpg").touch()
    (layout.scenes / "a.b.json").write_text(json.dumps({"shots": [
        {"frame_times": [1, 2], "frames": ["/old/tile.jpg", "/old/lost.jpg"]}]}))
    layout.cut_file().write_text(yaml.safe_dump({"segments": [
        {"src": "a.b", "in": i, "out": i + 1} for i in range(3)]}))
    report = moments.coverage(layout, [source], "main")
    assert report["sampled"] == 1
    assert [item["segment"] for item in report["gaps"]] == [1, 3]
    assert all(item["nearest_sample"] == 1 for item in report["gaps"])


def test_cue_evidence():
    assert moments.cues([-120] * 20, [], 3) == []
    levels = [-60] * 24
    levels[2], levels[3], levels[16] = -10, -11, -18
    rows = moments.cues(levels, [{"start": .5, "end": 1}], 2)
    assert rows == [{"at": .5, "dbfs": -10, "rise_db": 50, "word_overlap": True},
                    {"at": 4, "dbfs": -18, "rise_db": 42, "word_overlap": False}]
    assert moments.cues(levels, None, 1)[0]["word_overlap"] is None


def test_sound_cache(tmp_path, monkeypatch):
    source = tmp_path / "clip.mov"
    source.touch()
    layout = Layout(tmp_path / "edit")
    calls = []
    monkeypatch.setattr(moments, "_levels", lambda path: calls.append(path) or [-50])
    assert moments.sound_map(layout, source) == moments.sound_map(layout, source) == [-50]
    assert calls == [source]
    source.write_bytes(b"x")
    moments.sound_map(layout, source)
    assert len(calls) == 2
    assert layout.sound_maps in layout.cleanable() and layout.evidence in layout.cleanable()
    assert layout.app_state not in layout.cleanable()


@pytest.mark.parametrize("sound", [True, False])
def test_audio_scan(tmp_path, monkeypatch, sound):
    tools = config.ffmpeg_dir(config.load())
    if tools:
        monkeypatch.setenv("PATH", tools, prepend=":")
    if not all(shutil.which(t) for t in ("ffmpeg", "ffprobe")):
        pytest.skip("ffmpeg unavailable")
    source = tmp_path / "clip.mov"
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=64x64:duration=1"]
    if sound:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", "pcm_s16le"]
    subprocess.run([*cmd, str(source)], check=True)
    levels = moments._levels(source)
    if sound:
        assert levels == pytest.approx([-21.1] * 4, abs=.2)
    else:
        assert levels is None


def test_feedback_cli(tmp_path, capsys):
    layout = Layout(tmp_path)
    layout.project_toml.touch()
    args = ["--edit-dir", str(tmp_path)]
    feedback.main(args)
    assert json.loads(capsys.readouterr().out)["events"] == []
    assert not layout.feedback_db.exists()
    feedback.main(args + ["--recording", "off"])
    assert not json.loads(capsys.readouterr().out)["recording"]
    with pytest.raises(SystemExit):
        feedback.main(args + ["--clear"])
    feedback.main(args + ["--clear", "--yes"])
    assert json.loads(capsys.readouterr().out)["cleared"] == 0
