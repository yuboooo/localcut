import subprocess
from types import SimpleNamespace

from localcut import app_api as api


def test_setup_missing_tools(monkeypatch):
    monkeypatch.setattr(api.C, "load", lambda _: api.C.DEFAULTS)
    monkeypatch.setattr(api.C, "ffmpeg_dir", lambda _: None)
    monkeypatch.setattr(api.C, "engine_path", lambda _: None)
    monkeypatch.setattr(api.shutil, "which", lambda *_a, **_k: None)
    result = api.setup_status()
    assert not result["engine"] and not result["agents"]
    assert result["missing"] == ["ffmpeg and ffprobe"]


def test_setup_capabilities_and_timeout(monkeypatch):
    monkeypatch.setattr(api.C, "load", lambda _: api.C.DEFAULTS)
    monkeypatch.setattr(api.C, "ffmpeg_dir", lambda _: "/tools")
    monkeypatch.setattr(api.C, "engine_path", lambda _: "/bin/sh")
    monkeypatch.setattr(api.shutil, "which", lambda cmd, **kw: None if cmd == "claude" else cmd)
    def run(args, **kw):
        assert args[0] == "/tools/ffmpeg" and kw["timeout"] == 5
        return SimpleNamespace(stdout="ass subtitles h264_videotoolbox hevc_videotoolbox")
    monkeypatch.setattr(api.subprocess, "run", run)
    result = api.setup_status()
    assert result["engine"] and result["agents"] == ["Codex"]
    assert result["missing"] == ["zscale"]
    def timeout(*a, **kw):
        raise subprocess.TimeoutExpired("ffmpeg", 5)
    monkeypatch.setattr(api.subprocess, "run", timeout)
    assert api.setup_status()["missing"] == ["a working FFmpeg installation"]


def test_packaged_media_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALCUT_PACKAGED", "1")
    monkeypatch.setattr(api.C, "REPO_ROOT", tmp_path / "Resources")
    folder = tmp_path / "MacOS"
    folder.mkdir()
    monkeypatch.setattr(api.shutil, "which", lambda tool: "/usr/bin/" + tool)
    for name in ("ffmpeg", "ffprobe"):
        assert api.C.ffmpeg_dir(api.C.DEFAULTS) is None
        path = folder / name
        path.touch(mode=0o755)
    assert api.C.ffmpeg_dir(api.C.DEFAULTS) == str(folder)
    assert api.C.ffmpeg_dir({"tools": {"ffmpeg_dir": "/custom"}}) == "/custom"
    (folder / "ffprobe").chmod(0o644)
    assert api.C.ffmpeg_dir(api.C.DEFAULTS) is None
