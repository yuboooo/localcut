"""Tests for localcut's own modules (transcript shaping, planner, subtitles, config)."""

import json
import tempfile
import unittest
from pathlib import Path

from localcut import config as C
from localcut import planner, subtitles, transcribe


class TranscriptShaping(unittest.TestCase):
    def test_punctuation_reattached(self):
        toks = [{"text": "大", "start": 0, "end": .1}, {"text": "家", "start": .1, "end": .2},
                {"text": "好", "start": .2, "end": .3}, {"text": "Okay", "start": 1, "end": 1.3}]
        out = transcribe.attach_punctuation(toks, "大家好，Okay.")
        self.assertEqual([t["text"] for t in out], ["大", "家", "好，", "Okay."])

    def test_cjk_merged_into_words(self):
        toks = [{"text": c, "start": i * .2, "end": i * .2 + .2} for i, c in enumerate("今天我们")]
        words = [w["text"] for w in transcribe.merge_cjk_words(toks)]
        self.assertEqual("".join(words), "今天我们")
        self.assertLess(len(words), 4)

    def test_edge_token_snapped_to_neighbour(self):
        toks = [{"text": "我", "start": 15.0, "end": 15.0}, {"text": "们", "start": 22.5, "end": 22.7}]
        out = transcribe.snap_edge_tokens(toks)
        self.assertAlmostEqual(out[0]["end"], 22.5)
        self.assertGreater(out[0]["start"], 22.0)

    def test_word_entries_have_spacing_and_monotonic_times(self):
        toks = [{"text": "Hello,", "start": 0.5, "end": 0.8}, {"text": "world", "start": 0.7, "end": 1.1}]
        w = transcribe.to_word_entries(toks)
        self.assertEqual([x["type"] for x in w], ["word", "spacing", "word"])
        self.assertGreaterEqual(w[2]["start"], w[0]["end"])


class Planner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "A_0001_D.mp4").write_bytes(b"")
        (root / "IMG_9000.MOV").write_bytes(b"")
        self.edit = root / "edit"
        self.edit.mkdir()
        (self.edit / "project.toml").write_text('[project]\nvideos_dir = ".."\n[output]\nfps = "30000/1001"\n')

    def tearDown(self):
        self.tmp.cleanup()

    def test_resolve_source_by_suffix_and_stem(self):
        files = planner.index_sources(self.edit.parent)
        self.assertEqual(planner.resolve_source(files, "0001").name, "A_0001_D.mp4")
        self.assertEqual(planner.resolve_source(files, "IMG_9000").name, "IMG_9000.MOV")

    def test_frame_exact_and_repeat_detection(self):
        cfg = C.load(self.edit)
        cut = {"segments": [
            {"src": "0001", "in": 1.0, "out": 2.03, "type": "dialogue", "label": "a"},
            {"src": "0001", "in": 1.5, "out": 3.0, "type": "dialogue", "label": "b"},
        ]}
        edl = planner.plan(cut, cfg, self.edit)
        fr = 1001 / 30000
        for r in edl["ranges"]:
            n = (r["end"] - r["start"]) / fr
            self.assertAlmostEqual(n, round(n), places=4)
        self.assertTrue(any("repeated shot" in p for p in planner.check(edl, cfg)))


class Subtitles(unittest.TestCase):
    def test_bilingual_and_output_timeline(self):
        edl = {"ranges": [
            {"source": "x", "start": 10.0, "end": 12.0, "_t": 0.0, "subs": [[10.5, 11.5, "你好", "Hello"]]},
            {"source": "y", "start": 0.0, "end": 8.0, "speed": 4.0, "_t": 2.0, "subs": [[1, 2, "跳过", "skipped"]]},
            {"source": "z", "start": 5.0, "end": 6.0, "_t": 4.0, "subs": [[5.2, 5.9, "", "Bye"]]},
        ], "captions": [{"start": 0.2, "end": 1.0, "style": "Title", "text": "T"}]}
        ass = subtitles.build(edl)
        self.assertIn("0:00:00.50,0:00:01.50,Sub,,0,0,0,,{\\blur2}你好\\N{\\rSubEN\\blur2}Hello", ass)
        self.assertNotIn("跳过", ass)           # sped-up ranges carry no dialogue subs
        self.assertIn("0:00:04.20", ass)        # z: 4.0 + (5.2 - 5.0)
        self.assertIn(",Title,", ass)


class Config(unittest.TestCase):
    def test_style_and_project_precedence(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            sty = d / "styles"
            sty.mkdir()
            (sty / "s1.toml").write_text('[music]\nbed_db = -10.0\nduck_db = -20.0\n[subtitles.styles.Sub]\nFontsize = 44\n')
            edit = d / "edit"
            edit.mkdir()
            (edit / "project.toml").write_text(f'[project]\nstyle = "s1"\n[styles]\ndirs = ["{sty}"]\n[music]\nbed_db = -12.0\n')
            # styles dirs are read from global/defaults, so patch defaults for this test
            old = C.DEFAULTS["styles"]["dirs"]
            C.DEFAULTS["styles"]["dirs"] = [str(sty)]
            try:
                cfg = C.load(edit, explain=True)
            finally:
                C.DEFAULTS["styles"]["dirs"] = old
            layers = {k: l for k, _, l in C.explain(cfg)}
            self.assertEqual(layers["music.bed_db"], "project.toml")
            self.assertIn("s1", layers["music.duck_db"])
            self.assertIn("s1", layers["subtitles.styles.Sub.Fontsize"])   # nested table set at once
            self.assertEqual(cfg["music"]["bed_db"], -12.0)   # project wins
            self.assertEqual(cfg["music"]["duck_db"], -20.0)  # style over default


if __name__ == "__main__":
    unittest.main()


class TestZoom(unittest.TestCase):
    def test_keys_are_clamped_and_sorted(self):
        from localcut.render import zoom_keys
        self.assertEqual(zoom_keys([[2, 1.4, -1, 0.5], [0, 0.5, 0.5, 2]]), [(0.0, 0.5, 0.5, 2.0), (2.0, 1.0, 0.0, 1.0)])

    def test_expression_matches_smoothstep(self):
        from localcut.render import zoom_keys, _zoom_expr
        keys = zoom_keys([[0, 0.5, 0.5, 1], [2, 0.8, 0.2, 3]])
        expr = _zoom_expr(keys, 3)
        def at(t):  # evaluate the ffmpeg expression with Python semantics
            e = expr.replace("if(", "_if(").replace("lt(", "_lt(")
            return eval(e, {"_if": lambda c, a, b: a if c else b, "_lt": lambda a, b: a < b, "t": t})
        self.assertAlmostEqual(at(-1), 1.0)
        self.assertAlmostEqual(at(1.0), 2.0)           # halfway: smoothstep(0.5) = 0.5
        self.assertAlmostEqual(at(0.5), 1 + 2 * 0.15625)
        self.assertAlmostEqual(at(5), 3.0)

    def test_filter_shape(self):
        from localcut.render import zoom_filter
        f = zoom_filter([[0, 0.5, 0.5, 1], [1, 0.5, 0.5, 2]], 1920, 1080)
        self.assertTrue(f.startswith("scale=w='") and ":eval=frame" in f and "crop=1920:1080:" in f)


class TestCaptionImages(unittest.TestCase):
    def test_static_event_is_one_image(self):
        from localcut.caption_images import _times
        self.assertEqual(len(_times(4.0, animated=False)), 1)

    def test_animated_event_frames_only_at_the_edges(self):
        from localcut.caption_images import _times, ANIM_EDGE, FPS
        t = _times(10.0, animated=True)
        self.assertEqual(len(t), 2 * int(ANIM_EDGE * FPS) + 1)
        self.assertTrue(all(0 <= x <= 10.0 for x in t) and t == sorted(t))

    def test_short_animated_event_is_fully_rendered(self):
        from localcut.caption_images import _times, FPS
        self.assertEqual(len(_times(2.0, animated=True)), int(2.0 * FPS))
