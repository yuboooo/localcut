"""`localcut app …` — the JSON interface used by the native Mac app."""

import json
import tempfile
import unittest
from pathlib import Path

import yaml

from localcut import app_api
from localcut.layout import Layout


class AppApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "trip"
        root.mkdir()
        for n in ("A_0001_D.mp4", "IMG_0002.MOV"):
            (root / n).write_bytes(b"")
        self.edit = root / "edit"
        self.edit.mkdir()
        (self.edit / "project.toml").write_text('[project]\nvideos_dir = ".."\n[output]\nfps = "30000/1001"\n'
                                                '[rules]\nchronological = false\nno_repeat_shots = true\n')
        self.L = Layout(self.edit)
        self.L.ensure()
        self.segs = [
            {"src": "0001", "in": 1.0, "out": 3.0, "type": "dialogue", "label": "hello",
             "subs": [[1.2, 2.0, "你好", "Hello"]]},
            {"src": "IMG_0002", "in": 0.0, "out": 4.0, "type": "fixed", "label": "view", "speed": 2.0},
        ]
        self.L.cut_file("main").write_text(yaml.safe_dump({"grade": "base", "segments": self.segs}))
        self.L.transcripts.mkdir(parents=True)
        (self.L.transcripts / "A_0001_D.json").write_text(json.dumps({"words": [
            {"type": "word", "text": "你好", "start": 1.25, "end": 1.9}]}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_allowing_reused_shots_clears_the_problem(self):
        segs = [self.segs[0], {**self.segs[0], "beat": "again"}]            # the same range twice
        app_api.save(self.L, "main", {"segments": segs})
        self.assertTrue(any(p.startswith("repeated shot") for p in app_api.state(self.L, "main")["problems"]))
        st = app_api.set_settings(self.L, "main", {"no_repeat_shots": False})["state"]
        self.assertIn("no_repeat_shots = false", self.L.project_toml.read_text())
        self.assertFalse(any(p.startswith("repeated shot") for p in st["problems"]))

    def test_export_defaults_are_independent_of_preview_canvas(self):
        path = self.L.project_toml
        path.write_text(path.read_text().replace(
            '[output]', '[output]\nresolution = 2160\ncodec = "hevc"\nbitrate_mbps = 42'))
        project = app_api.state(self.L, "main")["project"]
        self.assertEqual(project["output"], {"resolution": 2160, "codec": "hevc", "bitrate_mbps": 42})
        self.assertEqual(project["canvas"]["height"], 1080)

    def test_export_settings_round_trip(self):
        output = {"resolution": 2160, "codec": "hevc", "bitrate_mbps": 40}
        reply = app_api.set_settings(self.L, "main", output)
        self.assertEqual(reply["settings"]["output"], output)
        self.assertEqual(reply["state"]["project"]["output"], output)
        for key, value in (("resolution", 720), ("codec", "bad"), ("bitrate_mbps", -1)):
            with self.assertRaises(ValueError):
                app_api.set_settings(self.L, "main", {key: value})
        self.assertEqual(app_api.get_settings(self.L)["output"], output)

    def test_delivered_videos_survive_rename_and_missing_renders(self):
        self.assertEqual(app_api.render_list(self.L, "main")["videos"], [])
        self.L.cut_file("alt-main").touch()
        for name in ("trip-main-v002.mp4", "previous-main-v006-nomusic.mp4",
                     "trip-alt-main-v010.mp4", "unrelated.mp4"):
            (self.L.exports / name).write_bytes(b"video")
        reply = app_api.render_list(self.L, "main")
        self.assertEqual([v["version"] for v in reply["videos"]], [6, 2])
        self.assertEqual(reply["videos"][0]["bytes"], 5)
        self.assertTrue(reply["videos"][0]["nomusic"])
        self.assertEqual(reply["next_version"], 7)
        draft = self.L.new_render_path("main", "draft")
        draft.parent.mkdir(exist_ok=True)
        draft.touch()
        reply = app_api.render_list(self.L, "main")
        self.assertEqual(len(reply["videos"]), 2)
        self.assertEqual(reply["next_version"], 8)

    def test_state_is_output_timeline(self):
        st = app_api.state(self.L, "main")
        r = st["plan"]["ranges"]
        self.assertEqual([x["label"] for x in r], ["hello", "view"])
        self.assertAlmostEqual(r[1]["dur"], 2.0, places=1)                  # 4 s at 2x
        self.assertAlmostEqual(r[1]["t"], r[0]["dur"], places=2)
        self.assertAlmostEqual(r[0]["subs"][0]["t0"], 0.2, places=1)         # source 1.2 → output 0.2
        # the app reloads when any file the film depends on changes, not only the cut list
        self.assertIn(str(self.L.cut_file("main")), st["inputs"])
        self.assertIn(str(self.L.project_toml), st["inputs"])
        self.assertEqual(r[0]["heard"], "你好")
        self.assertEqual(st["hints"], [])
        self.assertTrue(r[0]["path"].endswith("A_0001_D.mp4"))

    def test_save_keeps_history_and_flags_subtitle_mismatch(self):
        segs = [dict(self.segs[1]), {**self.segs[0], "subs": [[1.2, 2.0, "今天天气很好啊", "Nice weather"]]}]
        st = app_api.save(self.L, "main", {"segments": segs})
        self.assertEqual([r["label"] for r in st["plan"]["ranges"]], ["view", "hello"])
        self.assertTrue(self.L.edl("main").exists())
        self.assertEqual(len(list((self.L.tmp / "cut-history").glob("main-*.yaml"))), 1)
        self.assertEqual(st["hints"][0]["segment"], 1)
        saved = yaml.safe_load(self.L.cut_file("main").read_text())
        self.assertEqual(saved["grade"], "base")                            # other top-level keys survive

    def test_preview_does_not_write(self):
        before = self.L.cut_file("main").read_text()
        st = app_api.preview(self.L, "main", {"segments": [self.segs[0]]})
        self.assertEqual(len(st["plan"]["ranges"]), 1)
        self.assertEqual(self.L.cut_file("main").read_text(), before)

    def test_validation(self):
        for bad in ([{"src": "0001", "in": 2, "out": 1}], [{"in": 0, "out": 1}], "x"):
            with self.assertRaises(ValueError):
                app_api.save(self.L, "main", {"segments": bad})

    def test_overlays_planned_on_output_timeline(self):
        frames = self.L.work / "overlays" / "x" / "frame"
        frames.mkdir(parents=True)
        (frames / "0001.png").write_bytes(b"")
        segs = [self.segs[0], {**self.segs[1], "overlays": [{"file": "work/overlays/x/frame", "at": 0.5, "dur": 1}]}]
        st = app_api.preview(self.L, "main", {"segments": segs})
        ov = st["plan"]["film"]["overlays"][0]
        self.assertAlmostEqual(ov["start"], st["plan"]["ranges"][1]["t"] + 0.5, places=2)
        self.assertEqual(len(ov["frames"]), 1)

    def test_review_external_edit_then_resolve(self):
        app_api.state(self.L, "main")                         # first look: baseline = current list
        edited = [{**self.segs[1], "out": 3.0}, self.segs[0]]  # an agent edits the file: move + trim
        self.L.cut_file("main").write_text(yaml.safe_dump({"grade": "base", "segments": edited}))
        st = app_api.state(self.L, "main")
        rv = st["review"]
        self.assertTrue(rv["pending"])
        self.assertEqual(len(rv["base_segments"]), 2)
        ch = {c["label"]: c for c in rv["changes"]}
        self.assertIn("trimmed", ch["view"]["kinds"])
        self.assertIn("t", ch["view"])
        # reject the change to "view": it goes back to its old place and length
        st = app_api.resolve(self.L, "main", {"rejected": [ch["view"]["id"]]})
        self.assertFalse(st["review"]["pending"])
        self.assertEqual([s["label"] for s in st["segments"]], ["hello", "view"])
        self.assertEqual(st["segments"][1]["out"], 4.0)

    def test_own_edits_are_approved_and_context(self):
        app_api.save(self.L, "main", {"segments": [self.segs[1]]})
        self.assertFalse(app_api.state(self.L, "main")["review"]["pending"])
        r = app_api.write_context(self.L, "main", {"playhead": 1.5, "shot": {"index": 0}})
        ctx = json.loads(Path(r["path"]).read_text())
        self.assertEqual(ctx["playhead"], 1.5)
        self.assertEqual(ctx["cut_list"], "cuts/main.yaml")

    def test_history_and_restore(self):
        app_api.save(self.L, "main", {"segments": [self.segs[1]]})
        app_api.save(self.L, "main", {"segments": [self.segs[0]]})
        versions = app_api.history(self.L, "main")["versions"]
        self.assertEqual([v["shots"] for v in versions], [1, 2])          # newest first: the 1-shot list, the original
        st = app_api.restore(self.L, "main", {"id": versions[1]["id"]})
        self.assertEqual([s["label"] for s in st["segments"]], ["hello", "view"])
        with self.assertRaises(ValueError):
            app_api.restore(self.L, "main", {"id": "../../project.toml"})

    def test_create_project_assembles_every_video(self):
        import subprocess
        folder = Path(self.tmp.name) / "new-trip"
        folder.mkdir()
        for k in (2, 1):
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=d={k}:s=160x90", "-pix_fmt", "yuv420p",
                            str(folder / f"clip_{k}.mp4")], check=True)
        from localcut import project as P
        old = P.REGISTRY
        P.REGISTRY = Path(self.tmp.name) / "projects.json"
        try:
            info = app_api.inspect_folder(str(folder))
            self.assertEqual(info["videos"], 2)
            edit = Path(app_api.create_project({"folder": str(folder), "name": "Weekend Trip"})["edit_dir"])
        finally:
            P.REGISTRY = old
        segs = yaml.safe_load((edit / "cuts" / "main.yaml").read_text())["segments"]
        self.assertEqual(len(segs), 2)
        self.assertIn('name = "weekend-trip"', (edit / "project.toml").read_text())
        self.assertFalse(app_api.state(Layout(edit), "main")["review"]["pending"])   # the assembly is the baseline

    def test_display_name_independent_of_export_and_content(self):
        before = self.L.cut_file().read_bytes()
        prefix = self.L.project_name
        for name in ('Trip #1 "Arrival"', 'A Film #2'):
            result = app_api.set_settings(self.L, "main", {"display_name": name})
            self.assertEqual(result["settings"]["display_name"], name)
            self.assertEqual(result["state"]["project"]["title"], name)
            self.assertEqual(self.L.project_name, prefix)
        self.assertEqual(self.L.cut_file().read_bytes(), before)
        self.assertEqual(app_api.set_settings(self.L, "main", {"display_name": ""})["settings"]["display_name"], "trip")
        self.assertEqual(app_api.folder_title("2025-03-winter_road"), "Winter Road")
        with self.assertRaises(ValueError):
            app_api.set_settings(self.L, "main", {"display_name": "Bad\nName"})

    def test_reopen_only_uses_available_versions(self):
        self.L.cut_file("variant").write_bytes(self.L.cut_file().read_bytes())
        args = dict(edit_dir=str(self.edit), preferred_cut="variant")
        self.assertEqual(app_api._dispatch("state", args)["cut"], "variant")
        self.assertEqual(app_api._dispatch("state", dict(args, cut="main"))["cut"], "main")
        self.L.cut_file("variant").unlink()
        self.assertEqual(app_api._dispatch("state", args)["cut"], "main")

    def test_settings_roundtrip_keeps_comments(self):
        (self.edit / "project.toml").write_text('# my notes\n[project]\nvideos_dir = ".."  # footage\n'
                                                '[output]\nfps = "30000/1001"\norientation = "landscape"\n'
                                                '[rules]\nchronological = false\n')
        r = app_api.set_settings(self.L, "main", {"name": "Lake Weekend", "orientation": "portrait", "bed_db": -20})
        text = (self.edit / "project.toml").read_text()
        self.assertIn("# my notes", text)
        self.assertIn('videos_dir = ".."  # footage', text)
        self.assertEqual(r["settings"]["name"], "lake-weekend")
        self.assertEqual(r["settings"]["orientation"], "portrait")
        self.assertEqual(r["settings"]["music"]["bed_db"], -20.0)
        self.assertEqual(r["state"]["project"]["canvas"]["height"], 1920)          # portrait canvas
        with self.assertRaises(ValueError):
            app_api.set_settings(self.L, "main", {"style": "no-such-style"})

    def test_style_library(self):
        from localcut import config as C
        old, old_dirs = C.USER_STYLES, list(C.DEFAULTS["styles"]["dirs"])
        C.USER_STYLES = Path(self.tmp.name) / "user-styles"
        C.DEFAULTS["styles"]["dirs"] = [str(C.USER_STYLES), str(C.BUILTIN_STYLES)]
        try:
            lib = app_api.style_list()
            builtin = next(x for x in lib["styles"] if x["where"] == "built-in")
            self.assertTrue(builtin["card"])                          # the description is there to read
            with self.assertRaises(ValueError):
                app_api.style_save_card({"name": builtin["name"], "card": "x"})   # built-in: read-only
            r = app_api.style_duplicate({"name": builtin["name"], "new_name": "My Look"})
            self.assertEqual(r["created"], "my-look")
            app_api.style_save_card({"name": "my-look", "card": "# My look\nWarm and slow."})
            app_api.style_set({"name": "my-look", "bed_db": -18})
            mine = next(x for x in app_api.style_list()["styles"] if x["name"] == "my-look")
            self.assertEqual(mine["card"], "# My look\nWarm and slow.")
            self.assertEqual(mine["music"]["bed_db"], -18.0)
            self.assertTrue(mine["editable"])
        finally:
            C.USER_STYLES = old
            C.DEFAULTS["styles"]["dirs"] = old_dirs

    def test_serve_protocol(self):
        import io
        import sys
        reqs = "\n".join(json.dumps(r) for r in [
            {"id": 1, "method": "state", "args": {"edit_dir": str(self.edit), "cut": "main"}},
            {"id": 2, "method": "save", "args": {"edit_dir": str(self.edit), "cut": "main",
                                                 "body": {"segments": [self.segs[1]]}}},
            {"id": 3, "method": "nope", "args": {"edit_dir": str(self.edit)}},
        ]) + "\n"
        old_in, old_out = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO(reqs), io.StringIO()
        try:
            app_api.serve()
            lines = [json.loads(x) for x in sys.stdout.getvalue().splitlines()]
        finally:
            sys.stdin, sys.stdout = old_in, old_out
        self.assertEqual([x["id"] for x in lines], [1, 2, 3])
        self.assertEqual(len(lines[0]["result"]["plan"]["ranges"]), 2)
        self.assertEqual(len(lines[1]["result"]["plan"]["ranges"]), 1)
        self.assertIn("unknown method", lines[2]["error"])


if __name__ == "__main__":
    unittest.main()


class TestCovers(unittest.TestCase):
    def test_choose_copy_in_and_clear(self):
        import tempfile
        from localcut import app_api as A
        from localcut.layout import Layout
        with tempfile.TemporaryDirectory() as d:
            edit = Path(d) / "edit"; edit.mkdir()
            (edit / "project.toml").write_text('[project]\nname = "t"\n\n[output]\norientation = "landscape"\n')
            L = Layout(edit)
            img = Path(d) / "made-elsewhere.png"; img.write_bytes(b"\x89PNG\r\n\x1a\n")
            r = A.set_cover(L, {"path": str(img), "intro": True})
            self.assertTrue((edit / "covers" / "made-elsewhere.png").exists())          # copied into covers/
            self.assertIn('cover = "covers/made-elsewhere.png"', (edit / "project.toml").read_text())
            self.assertTrue(r["intro"]) ; self.assertEqual(len(r["covers"]), 1)
            r = A.set_cover(L, {"path": ""})
            self.assertEqual(r["chosen"], "")
