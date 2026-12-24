import importlib.util
from pathlib import Path

import pytest


spec = importlib.util.spec_from_file_location("media", Path(__file__).parents[1] / "packaging/media.py")
media = importlib.util.module_from_spec(spec)
spec.loader.exec_module(media)


@pytest.mark.parametrize("target", ["11.0", "15.8.2", "26", "26.0.0"])
def test_supported_media_target(monkeypatch, target):
    monkeypatch.setattr(media, "output", lambda *args: f"cmd LC_BUILD_VERSION\n    minos {target}\n sdk 27.2")
    assert media.deployment_target(Path("ffmpeg"), "26.0") == target


@pytest.mark.parametrize("target", ["26.0.1", "26.1", "27.2", "unknown"])
def test_reject_incompatible_media(monkeypatch, target):
    monkeypatch.setattr(media, "output", lambda *args: f"    minos {target}\n sdk 27.2")
    with pytest.raises(ValueError):
        media.deployment_target(Path("libavcodec.dylib"), "26.0")
