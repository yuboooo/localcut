"""Render cache: fingerprints, manifests, loudness-measurement reuse, up-to-date skip.

Re-implements the fast re-render from issue #4 for the 0.5 one-engine
architecture: there is no segment pipeline any more, so the cache works on
the film plan — a subtitle-only change reuses the loudness measurement (the
sound is unchanged) and an unchanged cut skips the engine outright.
"""

import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from localcut import film as film_mod
from localcut import render
from localcut.layout import Layout

FFMPEG = shutil.which("ffmpeg")


def _plan(**overrides) -> dict:
    plan = {
        "canvas": [1920, 1080],
        "fps": "30/1",
        "total": 2.0,
        "ranges": [{"path": "/footage/A.mp4", "start": 0.0, "end": 2.0, "speed": 1.0,
                    "hold": 0.0, "t": 0.0, "fit": None, "zoom": None, "window": None,
                    "mute": False, "gain_db": 0.0, "quiet": False, "lut": None, "grain": 0.0,
                    "spatial": []}],
        "overlays": [],
        "captions": [{"start": 0.0, "end": 2.0, "keys": [[0.0, "/captions/one.png"]]}],
        "music": None,
        "speech": [],
        "skipped_filters": [],
    }
    plan.update(overrides)
    return plan


def _args(**overrides):
    args = SimpleNamespace(draft=False, no_music=False, no_subtitles=False,
                           no_loudnorm=False, no_cache=False, fps=None,
                           res=1080, bitrate=0, codec="h264")
    for k, v in overrides.items():
        setattr(args, k, v)
    return args


def _settings(engine: str = "/usr/bin/localcut-engine", **overrides):
    settings = render.render_settings(_args(), {"output": {}}, engine, "h264", (1920, 1080), "30/1")
    settings.update(overrides)
    return settings


def _make_video(path: Path, seconds: float = 2.0) -> None:
    """A small real video with an audio track (for loudnorm tests)."""
    subprocess.run([FFMPEG, "-v", "error", "-y",
                    "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=30:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                    str(path)], check=True, capture_output=True)


class FingerprintTests(unittest.TestCase):
    def test_same_plan_and_settings_same_fingerprint(self):
        plan, settings = _plan(), _settings()
        self.assertEqual(render.plan_fingerprint(plan, settings),
                         render.plan_fingerprint(_plan(), _settings()))

    def test_caption_change_keeps_base_but_changes_full(self):
        plan = _plan()
        settings = _settings()
        base = {k: v for k, v in plan.items() if k != "captions"}
        changed = _plan(captions=[{"start": 0.0, "end": 2.0,
                                   "keys": [[0.0, "/captions/two.png"]]}])
        self.assertEqual(render.plan_fingerprint(base, settings),
                         render.plan_fingerprint({k: v for k, v in changed.items()
                                                  if k != "captions"}, settings))
        self.assertNotEqual(render.plan_fingerprint(plan, settings),
                            render.plan_fingerprint(changed, settings))

    def test_range_music_and_settings_changes_change_the_fingerprint(self):
        plan, settings = _plan(), _settings()
        fp = render.plan_fingerprint(plan, settings)
        changed_range = _plan(ranges=[{**_plan()["ranges"][0], "gain_db": -6.0}])
        changed_music = _plan(music={"path": "/music/track.mp3", "start": 0.0,
                                     "gain_db": -14.0, "duck_db": -26.0, "quiet_db": -38.0,
                                     "fade_in": 0.3, "fade_out": 3.0, "end_at": None, "quiet": []})
        for other in (changed_range, changed_music):
            with self.subTest(other=other):
                self.assertNotEqual(render.plan_fingerprint(other, settings), fp)
        for change in ({"codec": "hevc"}, {"draft": True}, {"size": [1280, 720]},
                       {"fps": "24/1"}, {"no_music": True}, {"no_subtitles": True},
                       {"loudnorm": [-16.0, -1.0, 11.0]}):
            with self.subTest(change=change):
                self.assertNotEqual(render.plan_fingerprint(plan, _settings(**change)), fp)


class ManifestTests(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "main-final-abc123.json"
            entry = {"version": 1, "base": "aaa", "full": "bbb",
                     "loudnorm": {"input_i": "-14.0"}, "output": "/renders/main-v001-final.mp4"}
            render.save_render_cache(p, entry)
            self.assertEqual(render.load_render_cache(p), entry)

    def test_missing_corrupt_wrong_version_or_malformed_all_miss(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "corrupt.json").write_text("{not json", encoding="utf-8")
            (root / "old.json").write_text(json.dumps({"version": 0, "full": "x"}), encoding="utf-8")
            (root / "list.json").write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
            for name in ("missing.json", "corrupt.json", "old.json", "list.json"):
                with self.subTest(name=name):
                    self.assertEqual(render.load_render_cache(root / name), {})

    def test_cache_path_is_per_cut_mode_and_settings(self):
        with tempfile.TemporaryDirectory() as d:
            edit = Path(d) / "edit"
            edit.mkdir()
            L = Layout(edit)
            a = render.render_cache_path(L, "main", "final", _settings())
            b = render.render_cache_path(L, "main", "final", _settings(codec="hevc"))
            c = render.render_cache_path(L, "main", "draft", _settings())
            self.assertEqual(a.parent, L.tmp / "render-cache")
            self.assertTrue(a.name.startswith("main-final-") and a.suffix == ".json")
            self.assertNotEqual(a, b)
            self.assertNotEqual(a, c)


@unittest.skipIf(FFMPEG is None, "ffmpeg is required for loudnorm tests")
class LoudnormReuseTests(unittest.TestCase):
    def test_cached_measurement_skips_the_measure_pass(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src, out1, out2 = root / "src.mp4", root / "out1.mp4", root / "out2.mp4"
            _make_video(src)
            used = render.apply_loudnorm_two_pass(src, out1)
            self.assertIsInstance(used, dict)
            self.assertTrue(out1.is_file() and out1.stat().st_size > 0)
            with mock.patch.object(render, "measure_loudness",
                                   side_effect=AssertionError("must not re-measure")):
                reused = render.apply_loudnorm_two_pass(src, out2, measurement=used)
            self.assertEqual(reused, used)
            self.assertTrue(out2.is_file() and out2.stat().st_size > 0)
            # Same numbers in → same loudness out: both outputs measure alike.
            for out in (out1, out2):
                got = render.measure_loudness(out)
                self.assertIsNotNone(got)
                self.assertAlmostEqual(float(got["input_i"]), -14.0, delta=1.0)

    def test_without_a_cached_measurement_it_measures(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src, out = root / "src.mp4", root / "out.mp4"
            _make_video(src)
            calls = []
            real = render.measure_loudness

            def counting(path):
                calls.append(path)
                return real(path)

            with mock.patch.object(render, "measure_loudness", counting):
                self.assertIsInstance(render.apply_loudnorm_two_pass(src, out), dict)
            self.assertEqual(len(calls), 1)


@unittest.skipIf(FFMPEG is None, "ffmpeg is required for engine-stub tests")
class RenderWithEngineCacheTests(unittest.TestCase):
    """End to end through render_with_engine with the engine stubbed out
    (the real engine is a macOS-only binary and cannot run on this VM)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.edit = Path(self.tmp.name) / "trip" / "edit"
        self.edit.mkdir(parents=True)
        (self.edit / "project.toml").write_text("[project]\n")
        self.L = Layout(self.edit)
        self.L.tmp.mkdir(parents=True, exist_ok=True)
        self.renders = self.edit / "renders" / "main"
        self.renders.mkdir(parents=True)
        self.engine = Path(self.tmp.name) / "localcut-engine"
        self.engine.write_bytes(b"fake-engine")
        self.cfg = {"output": {"orientation": "landscape", "fps": "30/1"}}
        self.plan = _plan()
        self._saved_output = dict(render.OUTPUT)
        render.OUTPUT.update({"long": 1920, "short": 1080, "codec": "h264", "bitrate_mbps": 0})
        self.engine_calls: list[list[str]] = []
        self.measure_calls: list[Path] = []
        real_measure = render.measure_loudness

        def counting_measure(path):
            self.measure_calls.append(Path(path))
            return real_measure(path)

        self._patches = [
            mock.patch.object(film_mod, "film_plan", lambda *a, **k: self.plan),
            mock.patch.object(render, "_run_engine", self._fake_engine),
            mock.patch.object(render, "measure_loudness", counting_measure),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        render.OUTPUT.clear()
        render.OUTPUT.update(self._saved_output)
        self.tmp.cleanup()

    def _fake_engine(self, cmd):
        """Stub engine: writes a real 2 s video to the --out path."""
        self.engine_calls.append(list(cmd))
        out = Path(cmd[cmd.index("--out") + 1])
        _make_video(out)
        return True, ""

    def _render(self, name, **arg_overrides):
        out = self.renders / name
        render.render_with_engine(str(self.engine), {"cut": "main", "total_duration_s": 2.0},
                                  self.L, self.cfg, out, _args(**arg_overrides))
        return out

    def test_unchanged_cut_skips_the_engine_and_reuses_the_measurement(self):
        out1 = self._render("main-v001-final.mp4")
        self.assertTrue(out1.is_file())
        self.assertEqual(len(self.engine_calls), 1)
        self.assertEqual(len(self.measure_calls), 1)

        out2 = self._render("main-v002-final.mp4")
        self.assertEqual(len(self.engine_calls), 1, "second render must not run the engine")
        self.assertEqual(len(self.measure_calls), 1, "second render must not re-measure")
        self.assertEqual(out2.read_bytes(), out1.read_bytes(), "up-to-date copy must match")

        # A one-word subtitle fix: the engine re-renders, the measurement is reused.
        self.plan = _plan(captions=[{"start": 0.0, "end": 2.0,
                                     "keys": [[0.0, "/captions/edited.png"]]}])
        out3 = self._render("main-v003-final.mp4")
        self.assertEqual(len(self.engine_calls), 2, "subtitle-only change must re-render")
        self.assertEqual(len(self.measure_calls), 1, "subtitle-only change must reuse the measurement")
        self.assertTrue(out3.is_file() and out3.stat().st_size > 0)

        # --no-cache forces a full render: engine + fresh measurement.
        out4 = self._render("main-v004-final.mp4", no_cache=True)
        self.assertEqual(len(self.engine_calls), 3)
        self.assertEqual(len(self.measure_calls), 2)
        self.assertTrue(out4.is_file() and out4.stat().st_size > 0)

    def test_a_changed_cut_re_measures(self):
        self._render("main-v001-final.mp4")
        self.plan = _plan(music={"path": "/music/other.mp3", "start": 0.0,
                                 "gain_db": -14.0, "duck_db": -26.0, "quiet_db": -38.0,
                                 "fade_in": 0.3, "fade_out": 3.0, "end_at": None, "quiet": []})
        self._render("main-v002-final.mp4")
        self.assertEqual(len(self.engine_calls), 2)
        self.assertEqual(len(self.measure_calls), 2, "a music change must re-measure")

    def test_missing_previous_output_is_a_miss_not_a_crash(self):
        out1 = self._render("main-v001-final.mp4")
        out1.unlink()  # e.g. `localcut clean --renders` removed it
        out2 = self._render("main-v002-final.mp4")
        self.assertEqual(len(self.engine_calls), 2, "deleted output must re-render")
        self.assertTrue(out2.is_file())


class HelpTests(unittest.TestCase):
    def test_no_cache_is_in_render_help(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit) as cm, redirect_stdout(buf):
            render.main(["--help"])
        self.assertEqual(cm.exception.code, 0)
        self.assertIn("--no-cache", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
