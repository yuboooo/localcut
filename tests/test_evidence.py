import json
from pathlib import Path
import shutil
import subprocess
import wave

import pytest
from PIL import Image

from localcut import config, evidence
from localcut.layout import Layout


@pytest.mark.parametrize("start,end,count", [
    (-1, 1, 5), (1, 1, 5), (0, 31, 5), (0, float("nan"), 2),
    (0, float("inf"), 1), (1, 2, 25), (1, 2, 0),
])
def test_limits(tmp_path, start, end, count):
    with pytest.raises(ValueError, match="require"):
        evidence.extract(tmp_path / "missing.mov", start, end, count, Layout(tmp_path))
    assert not list(tmp_path.iterdir())


def test_refuse_redirected_output(tmp_path):
    source = tmp_path / "clip.mov"
    source.touch()
    layout = Layout(tmp_path / "edit")
    layout.edit.mkdir()
    layout.work.symlink_to(tmp_path)
    with pytest.raises(ValueError, match="symlink"):
        evidence.extract(source, 0, 1, 3, layout)


@pytest.mark.parametrize("sound", [True, False])
def test_extract(tmp_path, monkeypatch, capsys, sound):
    tools = config.ffmpeg_dir(config.load())
    if tools:
        monkeypatch.setenv("PATH", tools, prepend=":")
    if not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe")):
        pytest.skip("requires ffmpeg and ffprobe")
    source = tmp_path / "test clip %.mp4"
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=96x160:rate=10:duration=4"]
    if sound:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=4"]
    subprocess.run([*cmd, "-c:v", "mpeg4", str(source)], check=True)
    original = source.read_bytes()
    layout = Layout(tmp_path / "edit %d")
    evidence.main([str(source), "--start", "0.5", "--end", "1.5", "--frames", "4",
                   "--edit-dir", str(layout.edit)])
    data = json.loads(capsys.readouterr().out)
    assert data["frames"] == pytest.approx([0.5, 0.8, 1.0, 1.3])
    sheet = Path(data["sheet"])
    assert sheet.parent.parent == layout.evidence
    assert json.loads(sheet.with_name("manifest.json").read_text()) == data
    with Image.open(sheet) as img:
        assert img.width == 4 * 240
    if sound:
        with wave.open(data["audio"], "rb") as wav:
            assert wav.getnframes() / wav.getframerate() == pytest.approx(1, abs=.01)
    else:
        assert data["audio"] is None
    again = evidence.extract(source, 3.9, 5, 12, layout)
    assert again["end"] == 4 and len(again["frames"]) == 1
    assert again["sheet"] != data["sheet"] and sheet.exists()
    assert source.read_bytes() == original
    if sound:
        one = evidence.extract(source, .45, 3.95, 1, layout)
        assert one["frames"] == pytest.approx([.5])
        with wave.open(one["audio"], "rb") as wav:
            assert wav.getnframes() / wav.getframerate() == pytest.approx(3.5, abs=.01)


def test_failed_decode_cleans_only_current_request(tmp_path, monkeypatch):
    source = tmp_path / "test.mp4"
    source.touch()
    layout = Layout(tmp_path / "edit")
    layout.evidence.mkdir(parents=True)
    previous = layout.evidence / "previous"
    previous.touch()

    def fake_run(cmd, **kwargs):
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(cmd, 0, b'{"streams":[{"codec_type":"video"}]}')
        Path(kwargs["cwd"], "0.png").touch()
        raise subprocess.TimeoutExpired(cmd, 120)

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(subprocess.TimeoutExpired):
        evidence.extract(source, 0, 1, 3, layout)
    assert list(layout.evidence.iterdir()) == [previous]
