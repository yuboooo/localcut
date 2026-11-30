"""Review app: functionality and the local security boundary."""

import json
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from localcut import project as P
from localcut.layout import Layout
from localcut.review.server import _check_loopback, create_app

EDL = {"ranges": [
    {"source": "a", "start": 0.0, "end": 2.0, "_t": 0.0, "beat": "intro", "subs": [[0.2, 1.0, "你好", "Hi"]]},
    {"source": "b", "start": 5.0, "end": 9.0, "_t": 2.0, "beat": "<img src=x onerror=alert(1)>", "speed": 2.0},
], "captions": [], "total_duration_s": 4.0}


class Review(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._reg = P.REGISTRY
        P.REGISTRY = Path(self.tmp.name) / "projects.json"     # never touch the real user registry
        self.edit = Path(self.tmp.name) / "proj" / "edit"
        self.edit.mkdir(parents=True)
        (self.edit / "project.toml").write_text("[project]\n")
        self.L = Layout(self.edit)
        self.L.edl("main").parent.mkdir(parents=True)
        self.L.edl("main").write_text(json.dumps(EDL))
        self.draft = self.L.render_dir("main") / "main-v002-draft.mp4"
        self.draft.parent.mkdir(parents=True)
        self.draft.write_bytes(b"\x00" * 1000)
        self.L.verify_dir(self.draft).mkdir(parents=True)
        (self.L.verify_dir(self.draft) / "cuts.jpg").write_bytes(b"\xff\xd8\xff")
        (Path(self.tmp.name) / "secret.txt").write_text("nope")
        self.c = TestClient(create_app(self.edit), base_url="http://127.0.0.1:8765")

    def tearDown(self):
        P.REGISTRY = self._reg
        self.tmp.cleanup()

    def test_edl_and_render_listing(self):
        p = self.c.get("/api/project").json()
        self.assertEqual([r["name"] for r in p["renders"]], ["main-v002-draft.mp4"])
        self.assertEqual(p["renders"][0]["mode"], "draft")
        self.assertEqual(p["cuts"], [])
        segs = self.c.get("/api/edl").json()["segments"]
        self.assertEqual(segs[1]["dur"], 2.0)           # 4 s at 2x

    def test_render_snapshot_cut_sheet_and_outdated(self):
        old = {"ranges": [{"source": "a", "start": 0.0, "end": 9.0, "_t": 0.0, "beat": "old cut", "subs": []}],
               "captions": [], "total_duration_s": 9.0}
        old_r = self.L.render_dir("main") / "main-v001-draft.mp4"
        old_r.write_bytes(b"\x00" * 10)
        for r, e in ((old_r, old), (self.draft, EDL)):
            self.L.snapshot(r).parent.mkdir(parents=True, exist_ok=True)
            self.L.snapshot(r).write_text(json.dumps(e))
        renders = {r["name"]: r for r in self.c.get("/api/project").json()["renders"]}
        self.assertTrue(renders["main-v001-draft.mp4"]["outdated"])
        self.assertFalse(renders["main-v002-draft.mp4"]["outdated"])
        segs = self.c.get("/api/edl", params={"render": "main-v001-draft.mp4"}).json()["segments"]
        self.assertEqual([s["label"] for s in segs], ["old cut"])          # sheet matches the render
        self.assertEqual(self.c.get("/api/edl", params={"render": "../x"}).status_code, 404)

    def test_video_supports_range(self):
        r = self.c.get("/media/render/main-v002-draft.mp4", headers={"Range": "bytes=0-99"})
        self.assertEqual(r.status_code, 206)
        self.assertEqual(len(r.content), 100)

    def test_feedback_roundtrip_maps_segment(self):
        r = self.c.post("/api/feedback", json={"t": 3.0, "text": "too long", "render": "main-v002-draft.mp4"},
                        headers={"Origin": "http://127.0.0.1:8765"})
        self.assertEqual(r.status_code, 201)
        it = r.json()
        self.assertEqual(it["segment"]["i"], 1)
        self.assertEqual(it["segment"]["source_time"], 7.0)   # 5 + (3-2)*2
        r = self.c.patch(f"/api/feedback/{it['id']}", json={"status": "done"}, headers={"Origin": "http://127.0.0.1:8765"})
        self.assertEqual(r.json()["status"], "done")
        self.assertEqual(json.loads(self.L.feedback.read_text())[0]["status"], "done")

    def test_gates(self):
        r = self.c.post("/api/review", json={"gate": "draft", "status": "approved", "render": "main-v002-draft.mp4"},
                        headers={"Origin": "http://127.0.0.1:8765"})
        self.assertEqual(r.json()["draft"]["status"], "approved")
        self.assertEqual(self.c.post("/api/review", json={"gate": "x", "status": "approved"}).status_code, 400)

    # ---- projects
    def test_new_project_validation_and_create(self):
        O = {"Origin": "http://127.0.0.1:8765"}
        home = Path.home()
        self.assertEqual(self.c.post("/api/projects/new", json={"footage_dir": "/etc"}, headers=O).status_code, 400)
        self.assertEqual(self.c.post("/api/projects/new", json={"footage_dir": "relative/x"}, headers=O).status_code, 400)
        with tempfile.TemporaryDirectory(dir=home) as d:
            d = Path(d)
            self.assertEqual(self.c.post("/api/projects/new", json={"footage_dir": str(d)}, headers=O).status_code, 400)
            (d / "clip_0001.mp4").write_bytes(b"")
            r = self.c.post("/api/projects/new", json={"footage_dir": str(d)}, headers=O)
            self.assertEqual(r.status_code, 201, r.text)
            self.assertTrue((d / "edit" / "project.toml").exists())
            names = [p["edit_dir"] for p in self.c.get("/api/projects").json()["projects"]]
            self.assertIn(str((d / "edit").resolve()), names)
            # switching back to the first project works; unknown projects are refused
            self.assertEqual(self.c.post("/api/projects/select", json={"edit_dir": "/nope"}, headers=O).status_code, 400)
            self.c.post("/api/projects/forget", json={"edit_dir": str((d / "edit").resolve())}, headers=O)
            self.assertTrue((d / "edit" / "project.toml").exists())      # forget never deletes files

    def test_folder_info_and_picker_guard(self):
        bad = self.c.get("/api/folder-info", params={"path": "/etc"}).json()
        self.assertFalse(bad["ok"])
        self.assertIn("home folder", bad["problem"])
        with tempfile.TemporaryDirectory(dir=Path.home()) as d:
            d = Path(d)
            (d / "day1").mkdir()
            (d / "day1" / "a_0001.mp4").write_bytes(b"")
            info = self.c.get("/api/folder-info", params={"path": str(d)}).json()
            self.assertFalse(info["ok"])
            self.assertEqual(info["subfolders_with_videos"], 1)      # explains "pick a subfolder"
            ok = self.c.get("/api/folder-info", params={"path": str(d / "day1")}).json()
            self.assertTrue(ok["ok"])
            self.assertEqual(ok["videos"], 1)
        self.assertEqual(self.c.post("/api/pick-folder", headers={"Origin": "https://evil.example"}).status_code, 403)

    def test_project_writes_need_same_origin(self):
        r = self.c.post("/api/projects/new", json={"footage_dir": "~"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)

    # ---- security boundary
    def test_rejects_foreign_host_header(self):          # DNS rebinding
        c = TestClient(create_app(self.edit), base_url="http://evil.example:8765")
        self.assertEqual(c.get("/api/project").status_code, 400)

    def test_rejects_cross_origin_writes(self):
        r = self.c.post("/api/feedback", json={"t": 1, "text": "x"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        r = self.c.post("/api/review", json={"gate": "plan", "status": "approved"},
                        headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(r.status_code, 403)

    def test_no_path_traversal(self):
        for path in ("/media/render/..%2F..%2Fsecret.txt", "/media/render/edl.json", "/media/render/project.toml",
                     "/media/image/../../secret.txt", "/media/image/work/../project.toml",
                     "/media/image/%2e%2e/%2e%2e/secret.txt"):
            self.assertIn(self.c.get(path).status_code, (404, 400), path)
        self.assertEqual(self.c.get("/media/image/renders/main/.meta/main-v002-draft/verify/cuts.jpg").status_code, 200)

    def test_security_headers(self):
        r = self.c.get("/")
        self.assertIn("script-src 'self'", r.headers["content-security-policy"])
        self.assertNotIn("unsafe-inline", r.headers["content-security-policy"])
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")

    def test_loopback_only(self):
        _check_loopback("127.0.0.1")
        _check_loopback("::1")
        for bad in ("0.0.0.0", "::", "192.168.1.5", "example.com"):
            with self.assertRaises(SystemExit):
                _check_loopback(bad)

    def test_ui_javascript_parses(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        js = Path(__file__).parents[1] / "src/localcut/review/static/app.js"
        r = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_ui_never_uses_innerhtml(self):
        js = (Path(__file__).parents[1] / "src/localcut/review/static/app.js").read_text()
        code = "\n".join(l for l in js.splitlines() if not l.strip().startswith("//"))
        self.assertNotIn("innerHTML", code)
        self.assertNotIn("insertAdjacentHTML", code)


if __name__ == "__main__":
    unittest.main()


class StoryEditing(unittest.TestCase):
    """Story strip: reorder / remove segments of a cut list; background jobs; Finder reveal."""

    O = {"Origin": "http://127.0.0.1:8765"}

    def setUp(self):
        import yaml
        self.tmp = tempfile.TemporaryDirectory()
        self._reg = P.REGISTRY
        P.REGISTRY = Path(self.tmp.name) / "projects.json"
        self.edit = Path(self.tmp.name) / "proj" / "edit"
        self.edit.mkdir(parents=True)
        (self.edit / "project.toml").write_text("[project]\n")
        self.L = Layout(self.edit)
        self.L.cuts.mkdir()
        self.segs = [{"src": "a", "in": 0, "out": 2, "label": "one"}, {"src": "b", "in": 5, "out": 9, "label": "two"},
                     {"src": "a", "in": 3, "out": 4, "label": "three"}]
        self.L.cut_file("main").write_text(yaml.safe_dump({"grade": "base", "segments": self.segs}))
        self.L.edl("main").parent.mkdir(parents=True)
        self.L.edl("main").write_text(json.dumps({**EDL, "cut": "main"}))
        (self.L.scenes / "a").mkdir(parents=True)
        (self.L.scenes / "a" / "shot_001_a.jpg").write_bytes(b"\xff\xd8\xff")
        (self.L.scenes / "a.json").write_text(json.dumps({"shots": [
            {"index": 1, "start": 0, "end": 4, "frames": ["/stale/path/shot_001_a.jpg"], "frame_times": [1.0]}]}))
        self.c = TestClient(create_app(self.edit), base_url="http://127.0.0.1:8765")

    def tearDown(self):
        P.REGISTRY = self._reg
        self.tmp.cleanup()

    def test_edl_has_thumbs_and_is_editable(self):
        e = self.c.get("/api/edl").json()
        self.assertTrue(e["editable"])
        self.assertEqual(e["segments"][0]["thumb"], "work/scenes/a/shot_001_a.jpg")   # stale stored path resolved by name
        self.assertEqual(self.c.get("/media/image/" + e["segments"][0]["thumb"]).status_code, 200)
        self.assertIsNone(e["segments"][1]["thumb"])

    def test_reorder_and_remove(self):
        import yaml
        r = self.c.post("/api/cut/reorder", json={"cut": "main", "order": [2, 0], "expect": 3}, headers=self.O)
        self.assertEqual(r.status_code, 200, r.text)
        segs = yaml.safe_load(self.L.cut_file("main").read_text())["segments"]
        self.assertEqual([s["label"] for s in segs], ["three", "one"])
        self.assertEqual(len(list((self.L.tmp / "cut-history").glob("main-*.yaml"))), 1)   # backup kept

    def test_reorder_validation(self):
        bad = [{"cut": "nope", "order": [0], "expect": 3}, {"cut": "main", "order": [0, 0], "expect": 3},
               {"cut": "main", "order": [5], "expect": 3}, {"cut": "main", "order": [], "expect": 3},
               {"cut": "../x", "order": [0], "expect": 3}, {"cut": "main", "order": ["0"], "expect": 3}]
        for body in bad:
            self.assertEqual(self.c.post("/api/cut/reorder", json=body, headers=self.O).status_code, 400, body)
        self.assertEqual(self.c.post("/api/cut/reorder", json={"cut": "main", "order": [0], "expect": 9},
                                     headers=self.O).status_code, 409)
        self.assertEqual(self.c.post("/api/cut/reorder", json={"cut": "main", "order": [0], "expect": 3},
                                     headers={"Origin": "https://evil.example"}).status_code, 403)

    def test_jobs_and_reveal_validate_input(self):
        for body in ({"action": "rm -rf"}, {"action": "draft", "cut": "../x"}, {"action": "export", "render": "x.mp4"},
                     {"action": "check", "render": "../../secret"}):
            self.assertEqual(self.c.post("/api/job", json=body, headers=self.O).status_code, 400, body)
        self.assertEqual(self.c.post("/api/job", json={"action": "draft", "cut": "main"},
                                     headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertFalse(self.c.get("/api/job").json()["running"])
        self.assertEqual(self.c.post("/api/reveal", json={"name": "../project.toml"}, headers=self.O).status_code, 404)
        self.assertEqual(self.c.post("/api/reveal", json={"name": "x"}, headers={"Origin": "https://evil.example"}).status_code, 403)
