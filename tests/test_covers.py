"""Covers: the opening on the cover must work for every film the engine makes (H.264 8-bit, HEVC 10-bit) with any
picture (a full-range JPEG once made VideoToolbox's HEVC encoder refuse to start)."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from localcut import config as C
from localcut import covers

C.activate_tools(C.load(None))


def _can(encoder: str) -> bool:
    if not shutil.which("ffmpeg"):
        return False
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:rate=30:d=0.2",
                        "-c:v", encoder, "-f", "null", "-"], capture_output=True)
    return r.returncode == 0


class CoverIntroTests(unittest.TestCase):
    def _film(self, d: Path, codec: list[str]) -> Path:
        f = d / "film.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:rate=30000/1001:d=2",
                        "-f", "lavfi", "-i", "sine=f=440:d=2", "-shortest", *codec,
                        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                        "-c:a", "aac", str(f)], check=True, capture_output=True)
        return f

    def _cover(self, d: Path) -> Path:
        c = d / "cover.jpg"                               # a JPEG is full-range (yuvj420p)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=orange:s=1080x1440:d=0.1",
                        "-frames:v", "1", str(c)], check=True, capture_output=True)
        return c

    def _check(self, codec: list[str], want_codec: str, want_pix: str):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            film, cover, out = self._film(d, codec), self._cover(d), d / "out.mp4"
            covers._with_intro(film, cover, out)
            info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                              "stream=codec_type,codec_name,pix_fmt:format=duration", "-of", "json",
                                              str(out)], capture_output=True, text=True).stdout)
            v = next(s for s in info["streams"] if s["codec_type"] == "video")
            self.assertEqual((v["codec_name"], v["pix_fmt"]), (want_codec, want_pix))
            self.assertTrue(any(s["codec_type"] == "audio" for s in info["streams"]))
            self.assertAlmostEqual(float(info["format"]["duration"]), 2.5, delta=0.15)   # + the 0.5 s opening

    @unittest.skipUnless(_can("hevc_videotoolbox"), "needs VideoToolbox HEVC")
    def test_hevc_10_bit_film_with_a_jpeg_cover(self):
        self._check(["-pix_fmt", "p010le", "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-b:v", "4M"],
                    "hevc", "yuv420p10le")

    @unittest.skipUnless(_can("h264_videotoolbox"), "needs VideoToolbox H.264")
    def test_h264_film_with_a_jpeg_cover(self):
        self._check(["-pix_fmt", "yuv420p", "-c:v", "h264_videotoolbox", "-b:v", "4M"], "h264", "yuv420p")


class BakedOpeningTests(unittest.TestCase):
    def test_a_render_that_already_opens_on_the_cover_is_not_reencoded(self):
        from unittest import mock
        from localcut.layout import Layout
        with tempfile.TemporaryDirectory() as d:
            edit = Path(d) / "trip" / "edit"
            (edit / "covers").mkdir(parents=True)
            (edit / "project.toml").write_text("[project]\n")
            cover = edit / "covers" / "c.png"
            cover.write_bytes(b"png")
            L = Layout(edit)
            exported = edit / "exports" / "film.mp4"
            exported.parent.mkdir()
            exported.write_bytes(b"film")
            cfg = {"output": {"cover": "covers/c.png", "cover_intro": True}}
            embed = lambda src, cov, out: out.write_bytes(src.read_bytes())
            with mock.patch.object(covers, "_with_intro", side_effect=lambda v, c, o: o.write_bytes(b"x")) as slow, mock.patch.object(covers, "_embed", side_effect=embed):
                covers.apply(L, cfg, exported, baked={"cover": str(cover), "lead": 0.5, "fade": 0.3})
                slow.assert_not_called()                                  # the engine drew the opening already
                covers.apply(L, cfg, exported, baked=None)
                slow.assert_called_once()                                 # an older render: add it afterwards


if __name__ == "__main__":
    unittest.main()
