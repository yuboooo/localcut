"""Edit-dir layout: versioned render names, ASCII names, deliver / clean."""

import json
import tempfile
import unittest
from pathlib import Path

from localcut import manage
from localcut.layout import Layout, find_edit_dir, parse_render, slug


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.edit = Path(self.tmp.name) / "My Trip 2025" / "edit"
        self.edit.mkdir(parents=True)
        (self.edit / "project.toml").write_text("[project]\n")
        self.L = Layout(self.edit)

    def tearDown(self):
        self.tmp.cleanup()

    def test_render_names_are_numbered_per_cut(self):
        p1 = self.L.new_render_path("main", "draft")
        self.assertEqual(self.L.rel(p1), "renders/main/main-v001-draft.mp4")
        p1.parent.mkdir(parents=True)
        p1.write_bytes(b"")
        self.assertEqual(self.L.new_render_path("main", "final").name, "main-v002-final.mp4")
        self.assertEqual(self.L.new_render_path("short", "final", nomusic=True).name, "short-v001-final-nomusic.mp4")
        r = parse_render(Path("long-v012-final-nomusic.mp4"))
        self.assertEqual((r.cut, r.version, r.mode, r.nomusic), ("long", 12, "final", True))
        self.assertIsNone(parse_render(Path("draft_v3.mp4")))

    def test_generated_names_are_ascii(self):
        self.assertEqual(self.L.project_name, "my-trip-2025")
        (self.edit / "project.toml").write_text('[project]\nname = "Lake Weekend"\n')
        self.assertEqual(self.L.project_name, "lake-weekend")
        zh = Layout(Path(self.tmp.name) / "周末旅行" / "edit")
        self.assertEqual(zh.project_name, "project")
        self.assertEqual(slug("周末 vlog_2"), "vlog-2")

    def test_find_edit_dir_walks_up(self):
        d = self.edit / "renders" / "main"
        d.mkdir(parents=True)
        self.assertEqual(find_edit_dir(d), self.edit.resolve())

    def test_deliver_and_clean(self):
        final = self.L.render_dir("main") / "main-v003-final.mp4"
        final.parent.mkdir(parents=True)
        final.write_bytes(b"video")
        self.L.snapshot(final).parent.mkdir(parents=True)
        self.L.snapshot(final).write_text(json.dumps({"ranges": []}))
        made = []
        with self.assertRaises(SystemExit):                                  # not verified yet
            manage.deliver(self.L, "main", None, False, lambda *a: None)
        self.L.verify_dir(final).mkdir(parents=True)
        (self.L.verify_dir(final) / "report.md").write_text("**0 FAIL, 2 WARN** — look")
        out = manage.deliver(self.L, "main", None, False, lambda snap, o: made.append(o))
        self.assertEqual(self.L.rel(out), "exports/my-trip-2025-main-v003.mp4")
        self.assertEqual(out.read_bytes(), b"video")
        self.assertEqual(made[0].name, "my-trip-2025-main-v003.fcpxml")
        draft = self.L.render_dir("main") / "main-v004-draft.mp4"
        draft.write_bytes(b"")
        with self.assertRaises(SystemExit):
            manage.deliver(self.L, None, draft.name, False, lambda *a: None)
        (self.L.clips("main", "draft")).mkdir(parents=True)
        (self.L.clips("main", "draft") / "seg_00.mp4").write_bytes(b"x" * 10)
        manage.clean(self.L, renders=False, yes=False)
        self.assertTrue(self.L.clips("main", "draft").exists())              # dry run
        manage.clean(self.L, renders=False, yes=True)
        self.assertFalse((self.L.work / "clips").exists())
        self.assertTrue(final.exists())


if __name__ == "__main__":
    unittest.main()
