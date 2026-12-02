"""The film plan the one engine renders (preview and export): grade split, LUT baking, plan fields."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from localcut import film
from localcut.layout import Layout


class GradeSplitTests(unittest.TestCase):
    def test_pointwise_grain_and_dropped(self):
        chain = "eq=contrast=1.05:saturation=0.9,hqdn3d=2,noise=alls=6:allf=t,curves=preset=medium_contrast,unsharp=5:5:0.5"
        pointwise, grain, dropped = film.split_grade(chain)
        self.assertEqual(pointwise, "eq=contrast=1.05:saturation=0.9,curves=preset=medium_contrast")
        self.assertEqual(grain, 6.0)
        self.assertEqual(dropped, ["hqdn3d", "unsharp"])

    def test_quoted_commas_stay_in_one_filter(self):
        pointwise, _, _ = film.split_grade("curves=r='0/0 0.5/0.6 1/1':g='0/0,1/1',eq=gamma=1.1")
        self.assertEqual(pointwise, "curves=r='0/0 0.5/0.6 1/1':g='0/0,1/1',eq=gamma=1.1")

    def test_spatial_ops(self):
        ops, unsupported = film.spatial_ops("hqdn3d=5:4:7:7,eq=gamma=1.2,unsharp=5:5:0.8,gblur=sigma=2,"
                                            "vignette=angle=PI/4,deband,noise=alls=3")
        self.assertEqual(ops, [["denoise", 5.0], ["sharpen", 2.5, 0.8], ["blur", 2.0],
                               ["vignette", 3.141592653589793 / 4]])
        self.assertEqual(unsupported, ["deband"])

    def test_grade_presets_and_raw_chains(self):
        from localcut.grade import PRESETS
        self.assertEqual(film.resolve_grade("warm_cinematic", None, 0, 1), PRESETS["warm_cinematic"])
        self.assertEqual(film.resolve_grade("eq=gamma=1.1", None, 0, 1), "eq=gamma=1.1")
        self.assertEqual(film.resolve_grade("none", None, 0, 1), "")
        self.assertEqual(film.resolve_grade("auto", None, 0, 1), "")              # no footage to measure

    def test_empty(self):
        self.assertEqual(film.split_grade(""), ("", 0.0, []))


class FilmPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.edit = Path(self.tmp.name) / "trip" / "edit"
        self.edit.mkdir(parents=True)
        (self.edit / "project.toml").write_text("[project]\n")
        self.L = Layout(self.edit)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_lut_for_identity_grades(self):
        for g in ("", "null", "noise=alls=4"):
            self.assertIsNone(film.lut_for(self.L, g))

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_lut_is_baked_once_and_cached(self):
        p = film.lut_for(self.L, "eq=saturation=0.5")
        self.assertTrue(Path(p).exists())
        self.assertTrue(p.startswith(str(self.L.app_state / "luts")))
        mtime = Path(p).stat().st_mtime_ns
        self.assertEqual(film.lut_for(self.L, "eq=saturation=0.5,noise=alls=3"), p)   # grain doesn't change the LUT
        self.assertEqual(Path(p).stat().st_mtime_ns, mtime)

    def test_plan_fields(self):
        (self.edit / "work" / "overlays" / "title").mkdir(parents=True)
        for i in range(3):
            (self.edit / "work" / "overlays" / "title" / f"{i:04d}.png").write_bytes(b"")
        edl = {
            "sources": {"A": "/footage/a.mov"}, "grade": "noise=alls=5,gblur=sigma=1,deband",
            "total_duration_s": 6.0,
            "ranges": [
                {"source": "A", "start": 10.0, "end": 14.0, "speed": 2.0, "_t": 0.0, "subs": [[11.0, 13.0, "hi"]],
                 "zoom": [[0, 1.0], [1, 1.2]], "mute": True, "_quiet": True},
                {"source": "A", "start": 20.0, "end": 24.0, "_t": 2.0, "hold_end": 0.5, "gain_db": -3},
            ],
            "overlays": [{"file": "work/overlays/title", "start_in_output": 1.0, "duration": 2.0}],
            "music": {"file": "music/song.mp3", "start": 4.0, "quiet": [[1, 2], [3, 4, -40]]},
        }
        with mock.patch("localcut.caption_images.render", return_value=[]):
            p = film.film_plan(self.L, edl, (1920, 1080))
        self.assertEqual(p["canvas"], [1920, 1080])
        a, b = p["ranges"]
        self.assertEqual((a["path"], a["speed"], a["t"], a["mute"], a["quiet"], a["grain"]),
                         ("/footage/a.mov", 2.0, 0.0, True, True, 5.0))
        self.assertIsNone(a["lut"])
        self.assertEqual((b["hold"], b["gain_db"], b["t"]), (0.5, -3.0, 2.0))
        self.assertEqual(p["speech"], [[0.5, 1.5]])                  # source 11–13 s at 2× from t = 0
        self.assertEqual(len(p["overlays"][0]["frames"]), 3)
        self.assertEqual(p["music"]["path"], str((self.edit / "music/song.mp3").resolve()))
        self.assertEqual(p["music"]["quiet"], [[1.0, 2.0], [3.0, 4.0, -40.0]])   # the planner writes [t0, t1, dB]
        self.assertEqual(a["spatial"], [["blur", 1.0]])
        self.assertEqual(p["skipped_filters"], ["deband"])
        with mock.patch("localcut.caption_images.render", return_value=[]):
            self.assertIsNone(film.film_plan(self.L, edl, (1920, 1080), music=False)["music"])


if __name__ == "__main__":
    unittest.main()
