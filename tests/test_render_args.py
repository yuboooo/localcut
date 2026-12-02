"""--fps parsing for `localcut render`."""

import argparse
import sys
import unittest
from pathlib import Path
from unittest import mock

from localcut import render  # noqa: E402  (adapted from video-use tests, MIT)


class ParseFpsTests(unittest.TestCase):
    def test_accepts_integer_decimal_and_rational_rates(self):
        expected = {
            "60": "60/1",
            "29.97": "2997/100",
            "30000/1001": "30000/1001",
        }
        for value, canonical in expected.items():
            with self.subTest(value=value):
                self.assertEqual(render.parse_fps(value), canonical)

    def test_canonical_rates_are_idempotent(self):
        for value in ("60", "29.97", "30000/1001"):
            with self.subTest(value=value):
                canonical = render.parse_fps(value)
                self.assertEqual(render.parse_fps(canonical), canonical)

    def test_rejects_invalid_or_non_positive_rates(self):
        for value in (
            "",
            "nope",
            "0",
            "-24",
            "1/0",
            "1e3",
            "1_000",
            "0.12345678901234567890",
            "1" * 33,
        ):
            with self.subTest(value=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    render.parse_fps(value)


class EngineWatchdogTests(unittest.TestCase):
    def test_a_silent_engine_is_killed(self):
        cmd = [sys.executable, "-c", "import time; print('{\"progress\": 0.5}', flush=True); time.sleep(30)"]
        with mock.patch.object(render, "ENGINE_STALL_S", 1):
            self.assertEqual(render._run_engine(cmd), (False, "stalled"))

    def test_a_finished_engine_succeeds(self):
        cmd = [sys.executable, "-c", "print('{\"done\": \"x\"}')"]
        self.assertEqual(render._run_engine(cmd)[0], True)



class TruePeakGuardTests(unittest.TestCase):
    def test_runs_again_quieter_until_under_the_limit(self):
        calls = []
        peaks = iter([0.1, -1.3])
        with mock.patch.object(render, "_loudnorm", side_effect=lambda *a, **k: calls.append(k.get("trim_db", 0.0)) or True), \
             mock.patch.object(render, "true_peak", side_effect=lambda p: next(peaks)):
            render.apply_loudnorm_two_pass(Path("in.mov"), Path("out.mp4"))
        self.assertEqual(len(calls), 2)
        self.assertAlmostEqual(calls[1], render.LOUDNORM_TP - 0.3 - 0.1)   # -1.4 dB quieter

    def test_leaves_a_film_under_the_limit_alone(self):
        with mock.patch.object(render, "_loudnorm", return_value=True) as ln, \
             mock.patch.object(render, "true_peak", return_value=-1.6):
            render.apply_loudnorm_two_pass(Path("in.mov"), Path("out.mp4"))
        self.assertEqual(ln.call_count, 1)


if __name__ == "__main__":
    unittest.main()
