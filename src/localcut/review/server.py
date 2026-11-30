"""localcut review — a local web app for watching renders and giving feedback.

    localcut review [--edit-dir DIR] [--port 8765] [--no-open]

What it does
  - plays renders in edit/renders/<cut>/ next to the cut sheet (click a row → seek; the playing row is highlighted)
  - time-coded comments, stored in edit/review/feedback.json (the agent reads them: `localcut feedback`)
  - approval gates (plan / draft / final), stored in edit/review/review.json
  - verify reports, footage contact sheets, and the merged settings with their source layer

Security model (single-user local tool)
  - Listens on loopback only (127.0.0.1 / ::1). Other addresses are refused; to view from another machine,
    use an SSH local port-forward to this loopback port.
  - Host-header allowlist (blocks DNS rebinding) and same-origin checks on every state-changing request
    (blocks cross-site form posts from other pages in the browser).
  - Files are served only from fixed locations inside the project's edit dir; names are looked up in
    server-built listings, never joined from request paths.
  - Strict Content-Security-Policy (no inline script), nosniff, no framing. The UI renders all project data as
    text (textContent), never as HTML.
  - No accounts / tokens: the loopback bind is the boundary for this single-user tool.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import tempfile
import threading
import time
import uuid
import webbrowser
from pathlib import Path

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import config as C
from .. import project as P
from ..layout import DEFAULT_CUT, Layout, parse_render

STATIC = Path(__file__).parent / "static"
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png"}
GATES = ("plan", "draft", "final")
MAX_COMMENT = 2000
_lock = threading.Lock()

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


# ---------------------------------------------------------------- helpers


def _atomic_write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _renders(edit: Path) -> dict[str, Path]:
    """Name → path for every render in renders/<cut>/ (names are unique: <cut>-v<NNN>-<mode>.mp4)."""
    return {r.name: r.path for r in Layout(edit).all_renders()}


def _delivered(edit: Path) -> set[str]:
    """Render stems that have a copy in exports/ (exports/<project>-<cut>-v003.mp4 ← <cut>-v003-final.mp4)."""
    L = Layout(edit)
    if not L.exports.is_dir():
        return set()
    names = {p.stem for p in L.exports.iterdir() if p.suffix.lower() in (".mp4", ".mov")}
    out = set()
    for r in L.all_renders():
        stem = f"{L.project_name}-{r.cut}-v{r.version:03d}" + ("-nomusic" if r.nomusic else "")
        if r.mode == "final" and stem in names:
            out.add(r.name)
    return out


class Job:
    """A fixed sequence of `localcut` commands run in the background for one project (one job at a time).

    Commands are argv lists built by the server from validated values — never from a shell string."""

    def __init__(self, kind: str, steps: list[tuple[str, list[str]]], cwd: Path, log: Path, on_done=None):
        self.kind, self.steps, self.cwd, self.log = kind, steps, cwd, log
        self.step, self.rc, self.started, self.proc = 0, None, time.time(), None
        self.on_done = on_done
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("", encoding="utf-8")
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        import subprocess as sp
        exe = Path(__import__("sys").executable).with_name("localcut")
        cmd0 = str(exe) if exe.exists() else "localcut"
        rc = 0
        with open(self.log, "a", encoding="utf-8") as fh:
            for i, (_label, args) in enumerate(self.steps):
                self.step = i
                fh.write(f"$ localcut {' '.join(args)}\n")
                fh.flush()
                self.proc = sp.Popen([cmd0, *args], stdout=fh, stderr=sp.STDOUT, cwd=str(self.cwd),
                                     env={**os.environ, "PYTHONUNBUFFERED": "1"})
                rc = self.proc.wait()
                if rc != 0:
                    break
        self.rc = rc
        if rc == 0 and self.on_done:
            try:
                self.on_done()
            except Exception:                       # noqa: BLE001 — bookkeeping must not crash the thread
                pass

    @property
    def running(self) -> bool:
        return self.thread.is_alive()

    def status(self) -> dict:
        tail = self.log.read_text(encoding="utf-8", errors="replace").splitlines()[-12:] if self.log.exists() else []
        return {"kind": self.kind, "running": self.running, "rc": self.rc, "step": self.step + 1,
                "steps": [label for label, _ in self.steps], "elapsed": round(time.time() - self.started),
                "tail": tail}


def _thumb_index(edit: Path) -> dict[str, list[tuple[float, str]]]:
    """source stem → [(source time, image id)] for every representative frame from shot detection."""
    L = Layout(edit)
    out: dict[str, list[tuple[float, str]]] = {}
    if not L.scenes.is_dir():
        return out
    for j in L.scenes.glob("*.json"):
        d = _read_json(j, {})
        items = []
        for sh in d.get("shots", []):
            frames = [Path(f).name for f in sh.get("frames", [])]       # stored paths may be stale: use names
            times = sh.get("frame_times") or [sh["start"] + (sh["end"] - sh["start"]) * (k + 1) / (len(frames) + 1)
                                              for k in range(len(frames))]
            for t, name in zip(times, frames):
                if (L.scenes / j.stem / name).is_file():
                    items.append((float(t), f"work/scenes/{j.stem}/{name}"))
        out[j.stem] = sorted(items)
    return out


def _nearest(items: list[tuple[float, str]], t: float) -> str | None:
    return min(items, key=lambda x: abs(x[0] - t))[1] if items else None


_probe_cache: dict = {}


def _render_info(p: Path) -> dict:
    """Cheap, cached video facts for a render (size class decides browser vs QuickTime playback)."""
    key = (str(p), p.stat().st_mtime)
    if key not in _probe_cache:
        import subprocess as sp
        out = sp.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                      "stream=codec_name,width,height,r_frame_rate:format=duration", "-of", "json", str(p)],
                     capture_output=True, text=True).stdout
        try:
            j = json.loads(out)
            v = j["streams"][0]
            _probe_cache[key] = {"codec": v.get("codec_name"), "width": v.get("width"), "height": v.get("height"),
                                 "fps": v.get("r_frame_rate"), "duration": float(j["format"]["duration"])}
        except (KeyError, IndexError, ValueError, json.JSONDecodeError):
            _probe_cache[key] = {}
    return _probe_cache[key]


def _snapshot(p: Path) -> Path:
    return Layout(p.parent.parent.parent).snapshot(p)


def _images(edit: Path) -> dict[str, Path]:
    """Relative id → path for shot images (work/scenes) and verify images (renders/<cut>/.meta/<render>/verify)."""
    L = Layout(edit)
    out = {}
    for base, pattern in ((L.scenes, "**/*"), (L.renders, "*/.meta/*/verify/*")):
        if not base.is_dir():
            continue
        for p in base.glob(pattern):
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS and p.resolve().is_relative_to(edit.resolve()):
                out[p.relative_to(edit).as_posix()] = p
    return out


def _same_origin(request: Request) -> None:
    """Reject state-changing requests that don't come from this app's own page."""
    origin = request.headers.get("origin")
    host = request.headers.get("host", "")
    if origin is None:
        # browsers always send Origin on cross-site POST/PATCH; allow non-browser local clients (curl, agent)
        if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
            raise HTTPException(403, "cross-site request refused")
        return
    if origin not in (f"http://{host}",):
        raise HTTPException(403, "cross-origin request refused")


# ---------------------------------------------------------------- app


def create_app(edit: Path | None = None) -> Starlette:
    """edit: the project to open first (None = pick one in the UI)."""
    S = {"edit": edit.resolve() if edit else None, "jobs": {}}
    if S["edit"]:
        P.register(S["edit"])

    def E() -> Path:
        if S["edit"] is None:
            raise HTTPException(409, "no project selected")
        return S["edit"]

    def L() -> Layout:
        return Layout(E())

    def version_edl(name: str) -> Path:
        """long-v004-draft.mp4 → work/plans/long/edl.json (the current plan of that render's cut)."""
        r = parse_render(Path(name))
        return L().edl(r.cut if r else DEFAULT_CUT)

    def current_edl_path() -> Path:
        cuts = [c for c in L().cut_names() if L().edl(c).exists()]
        return L().edl(cuts[0] if cuts else DEFAULT_CUT)

    def render_list() -> list[dict]:
        out = []
        delivered = _delivered(E())
        for n, p in _renders(E()).items():
            snap = _snapshot(p)
            info = _render_info(p)
            if snap.exists():
                outdated = _read_json(snap, {}).get("ranges") != _read_json(version_edl(n), {}).get("ranges")
            else:
                outdated = None                      # unknown: rendered before snapshots existed
            big = (info.get("height") or 0) > 1080 or (p.stat().st_size > 1.5e9)
            meta = parse_render(p)
            from ..manage import verify_counts
            vc = verify_counts(L(), meta)
            out.append({"check": {"fail": vc[0], "warn": vc[1]} if vc else None, "name": n, "size": p.stat().st_size, "mtime": p.stat().st_mtime, "snapshot": snap.exists(),
                        "outdated": outdated, "big": big, "cut": meta.cut, "version": meta.version,
                        "mode": meta.mode, "nomusic": meta.nomusic, "delivered": n in delivered, **info})
        out.sort(key=lambda r: -r["mtime"])
        return out

    def edl_for(render: str) -> dict | None:
        p = _renders(E()).get(render) if render else None
        if p is not None and _snapshot(p).exists():
            return _read_json(_snapshot(p), None)
        if p is not None:
            return _read_json(version_edl(render), None)
        return _read_json(current_edl_path(), None)

    async def project(request: Request):
        cfg = C.load(E() if (E() / "project.toml").exists() else None)
        edl = _read_json(current_edl_path(), None)
        exports = sorted(p.name for p in L().exports.iterdir() if p.is_file() and not p.name.startswith(".")) \
            if L().exports.is_dir() else []
        return JSONResponse({
            "name": E().parent.name,
            "cuts": L().cut_names(),
            "exports": exports,
            "edit_dir": str(E()),
            "styles": cfg.get("_styles_loaded", []),
            "output": cfg.get("output", {}),
            "renders": render_list(),
            "has_edl": edl is not None,
            "segments": len(edl["ranges"]) if edl else 0,
            "duration": edl.get("total_duration_s") if edl else None,
        })

    async def edl(request: Request):
        render = request.query_params.get("render", "")
        if render and render not in _renders(E()):
            raise HTTPException(404)
        e = edl_for(render)
        if e is None:
            raise HTTPException(404, "no plan yet — run `localcut plan`")
        meta = parse_render(Path(render)) if render else None
        cut = meta.cut if meta else (e.get("cut") or DEFAULT_CUT)
        current = _read_json(L().edl(cut), {}) if L().edl(cut).exists() else {}
        editable = cut in L().cut_names() and current.get("ranges") == e["ranges"]
        thumbs = _thumb_index(E())
        segs = []
        for i, r in enumerate(e["ranges"]):
            d = (r["end"] - r["start"]) / r.get("speed", 1.0) + r.get("hold_end", 0.0)
            segs.append({"i": i, "t": r.get("_t", 0.0), "dur": round(d, 3), "label": r.get("beat", ""),
                         "source": r["source"], "in": r["start"], "out": r["end"],
                         "speed": r.get("speed", 1.0), "hold": r.get("hold_end", 0.0),
                         "fit": r.get("fit"), "mute": bool(r.get("mute")),
                         "thumb": _nearest(thumbs.get(r["source"], []), (r["start"] + r["end"]) / 2),
                         "subs": [{"t0": s[0], "t1": s[1], "zh": s[2], "en": s[3]} for s in r.get("subs", [])]})
        caps = [{"start": c["start"], "end": c["end"], "style": c["style"],
                 "text": c["text"].split("\\N")[0].split("{")[0]} for c in e.get("captions", [])]
        return JSONResponse({"segments": segs, "captions": caps, "total": e.get("total_duration_s"),
                             "cut": cut, "editable": editable,
                             "music": (e.get("music") or {}).get("file"),
                             "source": "snapshot" if render and _snapshot(_renders(E())[render]).exists() else "current"})

    async def verify(request: Request):
        name = request.path_params["render"]
        renders = _renders(E())
        if name not in renders:
            raise HTTPException(404)
        vdir = L().verify_dir(renders[name])
        rep = vdir / "report.md"
        if not rep.exists():
            return JSONResponse({"report": None, "images": []})
        imgs = [L().rel(vdir / n) for n in ("cuts.jpg", "captions.jpg") if (vdir / n).exists()]
        lines = rep.read_text(encoding="utf-8").splitlines()
        items = []
        for ln in lines:
            for lvl in ("OK", "WARN", "FAIL", "INFO"):
                if ln.startswith(f"- {lvl}"):
                    items.append({"level": lvl, "text": ln[len(lvl) + 2:].strip()})
        return JSONResponse({"report": items, "images": imgs, "mtime": rep.stat().st_mtime})

    async def scenes(request: Request):
        sheets = sorted(k for k in _images(E()) if k.startswith("work/scenes/") and k.endswith("_sheet.jpg"))
        return JSONResponse({"sheets": sheets})

    async def settings(request: Request):
        cfg = C.load(E() if (E() / "project.toml").exists() else None, explain=True)
        rows = [{"key": k, "value": v, "layer": l} for k, v, l in C.explain(cfg)]
        prefs = C.USER_PREFERENCES.read_text(encoding="utf-8") if C.USER_PREFERENCES.exists() else ""
        notes = L().project_md.read_text(encoding="utf-8") if L().project_md.exists() else ""
        return JSONResponse({"rows": rows, "preferences": prefs, "project_notes": notes,
                             "paths": {"user_area": str(C.USER_DIR), "project": str(E())}})

    async def feedback_list(request: Request):
        return JSONResponse(_read_json(L().feedback, []))

    async def feedback_add(request: Request):
        _same_origin(request)
        body = await request.json()
        text = str(body.get("text", "")).strip()
        if not text or len(text) > MAX_COMMENT:
            raise HTTPException(400, f"comment must be 1–{MAX_COMMENT} characters")
        try:
            t = round(float(body.get("t", 0.0)), 3)
        except (TypeError, ValueError):
            raise HTTPException(400, "bad time")
        render = str(body.get("render", ""))
        if render and render not in _renders(E()):
            raise HTTPException(400, "unknown render")
        e = edl_for(render) or {"ranges": []}
        seg = None
        for i, r in enumerate(e["ranges"]):
            d = (r["end"] - r["start"]) / r.get("speed", 1.0) + r.get("hold_end", 0.0)
            if r.get("_t", 0) <= t < r.get("_t", 0) + d:
                seg = {"i": i, "label": r.get("beat", ""), "source": r["source"],
                       "source_time": round(r["start"] + (t - r["_t"]) * r.get("speed", 1.0), 3)}
                break
        item = {"id": uuid.uuid4().hex[:10], "t": t, "render": render, "segment": seg, "text": text,
                "status": "open", "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
        with _lock:
            items = _read_json(L().feedback, [])
            items.append(item)
            _atomic_write(L().feedback, items)
        return JSONResponse(item, status_code=201)

    async def feedback_update(request: Request):
        _same_origin(request)
        fid = request.path_params["fid"]
        body = await request.json()
        status = body.get("status")
        if status not in ("open", "done", "wontfix"):
            raise HTTPException(400, "status must be open | done | wontfix")
        with _lock:
            items = _read_json(L().feedback, [])
            for it in items:
                if it["id"] == fid:
                    it["status"] = status
                    _atomic_write(L().feedback, items)
                    return JSONResponse(it)
        raise HTTPException(404)

    async def review_get(request: Request):
        return JSONResponse(_read_json(L().gates, {}))

    async def review_set(request: Request):
        _same_origin(request)
        body = await request.json()
        gate, status = body.get("gate"), body.get("status")
        if gate not in GATES or status not in ("approved", "changes_requested", "pending"):
            raise HTTPException(400, "gate: plan|draft|final, status: approved|changes_requested|pending")
        note = str(body.get("note", ""))[:MAX_COMMENT]
        render = str(body.get("render", ""))
        if render and render not in _renders(E()):
            raise HTTPException(400, "unknown render")
        with _lock:
            rv = _read_json(L().gates, {})
            rv[gate] = {"status": status, "note": note, "render": render,
                        "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            _atomic_write(L().gates, rv)
        return JSONResponse(rv)

    async def media_render(request: Request):
        p = _renders(E()).get(request.path_params["name"])
        if p is None:
            raise HTTPException(404)
        return FileResponse(p, media_type="video/mp4")

    async def media_image(request: Request):
        p = _images(E()).get(request.path_params["rel"])
        if p is None:
            raise HTTPException(404)
        return FileResponse(p)

    async def open_render(request: Request):
        """Open a render in QuickTime Player on this Mac (smooth playback for 4K / HEVC masters)."""
        _same_origin(request)
        body = await request.json()
        p = _renders(E()).get(str(body.get("name", "")))
        if p is None:
            raise HTTPException(404)
        import subprocess as sp
        sp.Popen(["open", "-a", "QuickTime Player", str(p)])
        return JSONResponse({"ok": True})

    async def cut_reorder(request: Request):
        """Reorder / drop segments of a cut list (from the story strip). Keeps a backup of the previous list."""
        _same_origin(request)
        body = await request.json()
        cut = str(body.get("cut", ""))
        if cut not in L().cut_names():
            raise HTTPException(400, "unknown cut")
        order = body.get("order")
        import yaml
        path = L().cut_file(cut)
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        segs = data.get("segments") or []
        if (not isinstance(order, list) or not order or len(order) > len(segs) or len(set(order)) != len(order)
                or not all(isinstance(i, int) and 0 <= i < len(segs) for i in order)):
            raise HTTPException(400, "order must list distinct segment numbers of this cut")
        if body.get("expect") != len(segs):
            raise HTTPException(409, "the cut list changed meanwhile — reload the page")
        with _lock:
            hist = L().tmp / "cut-history"
            hist.mkdir(parents=True, exist_ok=True)
            (hist / f"{cut}-{time.strftime('%Y%m%d-%H%M%S')}.yaml").write_text(path.read_text(encoding="utf-8"),
                                                                                 encoding="utf-8")
            data["segments"] = [segs[i] for i in order]
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(f"# Cut list '{cut}' — edited in the review app {time.strftime('%Y-%m-%d %H:%M')}\n")
                yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False, width=120)
            os.replace(tmp, path)
        return JSONResponse({"ok": True, "segments": len(order)})

    def current_job():
        j = S["jobs"].get(str(E()))
        return j if isinstance(j, Job) else None

    def set_gate(gate: str, render: str):
        with _lock:
            rv = _read_json(L().gates, {})
            rv[gate] = {"status": "approved", "note": "", "render": render, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            _atomic_write(L().gates, rv)

    async def job_start(request: Request):
        _same_origin(request)
        body = await request.json()
        action = body.get("action")
        j = current_job()
        if j and j.running:
            raise HTTPException(409, f"already busy: {j.kind}")
        cut = str(body.get("cut", ""))
        render = str(body.get("render", ""))
        e = str(E())
        if action in ("draft", "final"):
            if cut not in L().cut_names():
                raise HTTPException(400, "unknown cut")
            steps = [("Rendering", ["render", f"--{action}", "--cut", cut, "--edit-dir", e]),
                     ("Checking", ["verify", "--cut", cut, "--edit-dir", e])]
            if action == "final" and render:
                if render not in _renders(E()):
                    raise HTTPException(400, "unknown render")
                set_gate("draft", render)
        elif action == "check":
            if render not in _renders(E()):
                raise HTTPException(400, "unknown render")
            steps = [("Checking", ["verify", str(_renders(E())[render]), "--edit-dir", e])]
        elif action == "export":
            if render not in _renders(E()):
                raise HTTPException(400, "unknown render")
            steps = [("Exporting", ["deliver", "--render", render, "--edit-dir", e])]
        else:
            raise HTTPException(400, "action: draft | final | check | export")
        done = (lambda: set_gate("final", render)) if action == "export" else None
        S["jobs"][e] = Job(action, steps, E(), L().work / "job.log", on_done=done)
        return JSONResponse(S["jobs"][e].status(), status_code=202)

    async def job_status(request: Request):
        j = current_job()
        return JSONResponse(j.status() if j else {"running": False, "kind": None, "rc": None, "tail": []})

    async def reveal(request: Request):
        """Show a render or an exported file in Finder."""
        _same_origin(request)
        body = await request.json()
        name = str(body.get("name", ""))
        files = dict(_renders(E()))
        if L().exports.is_dir():
            files.update({p.name: p for p in L().exports.iterdir() if p.is_file() and not p.name.startswith(".")})
        p = files.get(name) if name else L().exports
        if p is None or not p.exists():
            raise HTTPException(404)
        import subprocess as sp
        sp.Popen(["open", "-R", str(p)] if p.is_file() else ["open", str(p)])
        return JSONResponse({"ok": True})

    async def index(request: Request):
        return FileResponse(STATIC / "index.html", media_type="text/html")

    # ---------------- projects (registry, switch, create, ingest)

    async def projects(request: Request):
        return JSONResponse({"current": str(S["edit"]) if S["edit"] else None, "projects": P.listing()})

    async def project_select(request: Request):
        _same_origin(request)
        body = await request.json()
        d = str(body.get("edit_dir", ""))
        if not P.is_registered(d) or not Path(d).is_dir():
            raise HTTPException(400, "unknown project")
        S["edit"] = Path(d)
        P.register(S["edit"])
        return JSONResponse({"current": d})

    async def project_forget(request: Request):
        _same_origin(request)
        body = await request.json()
        d = str(body.get("edit_dir", ""))
        P.forget(d)                                   # registry only — never deletes files
        if S["edit"] and str(S["edit"]) == d:
            S["edit"] = None
        return JSONResponse({"ok": True})

    async def project_new(request: Request):
        _same_origin(request)
        body = await request.json()
        raw = str(body.get("footage_dir", "")).strip()
        style = str(body.get("style", "")).strip()
        folder, problem = _folder_ok(raw)
        if folder is None:
            raise HTTPException(400, problem)
        n = P.count_videos(folder)
        if n == 0:
            raise HTTPException(400, "no video files directly in this folder (subfolders are not scanned)")
        if style and style not in [x[0] for x in C.list_styles(C.load(None))]:
            raise HTTPException(400, f"unknown style: {style}")
        edit_dir = P.init_project(folder, style, verbose=False)
        S["edit"] = edit_dir
        return JSONResponse({"current": str(edit_dir), "videos": n}, status_code=201)

    def _folder_ok(raw: str) -> tuple[Path | None, str]:
        """Validate a candidate footage folder; returns (path, problem)."""
        if not raw:
            return None, "choose a folder"
        folder = Path(raw).expanduser()
        if not folder.is_absolute():
            return None, "use an absolute path (or ~/…)"
        folder = folder.resolve()
        if not folder.is_relative_to(Path.home().resolve()):
            return None, f"the footage folder must be inside your home folder ({Path.home()})"
        if folder.is_relative_to(C.REPO_ROOT) or folder.is_relative_to(C.USER_DIR):
            return None, "pick a footage folder outside the localcut program and settings folders"
        if not folder.is_dir():
            return None, f"folder not found: {folder}"
        if folder.name == "edit":
            return None, "pick the footage folder itself, not its edit/ folder"
        return folder, ""

    async def folder_info(request: Request):
        folder, problem = _folder_ok(request.query_params.get("path", "").strip())
        if folder is None:
            return JSONResponse({"ok": False, "problem": problem})
        n = P.count_videos(folder)
        sub = sum(1 for d in folder.iterdir() if d.is_dir() and not d.name.startswith(".")
                  and d.name != "edit" and P.count_videos(d) > 0) if n == 0 else 0
        return JSONResponse({"ok": n > 0, "path": str(folder), "videos": n, "is_project": (folder / "edit" / "project.toml").exists(),
                             "subfolders_with_videos": sub,
                             "problem": "" if n else ("no video files directly in this folder" +
                                                      (f" — {sub} subfolder(s) contain videos; pick one of them" if sub else ""))})

    async def folder_suggestions(request: Request):
        """Folders (≤ 2 levels under common places in home) that directly contain videos."""
        home = Path.home()
        roots = [home / n for n in ("Movies", "Desktop", "Downloads", "Documents", "Developer", "Pictures")]
        found, seen = [], set()

        def scan(d: Path, depth: int):
            if len(found) >= 40 or depth > 2:
                return
            try:
                entries = [e for e in d.iterdir() if e.is_dir() and not e.name.startswith(".")
                           and e.name not in ("edit", "node_modules", "Library") and not e.is_symlink()]
            except (PermissionError, OSError):
                return
            for e in entries:
                if e.resolve().is_relative_to(C.REPO_ROOT) or e.resolve().is_relative_to(C.USER_DIR):
                    continue
                try:
                    n = P.count_videos(e)
                except (PermissionError, OSError):
                    continue
                if n and str(e) not in seen:
                    seen.add(str(e))
                    found.append({"path": str(e), "display": "~/" + str(e.relative_to(home)), "videos": n,
                                  "is_project": (e / "edit" / "project.toml").exists()})
                scan(e, depth + 1)

        for r in roots:
            if r.is_dir():
                scan(r, 1)
        found.sort(key=lambda x: (x["is_project"], -x["videos"]))
        return JSONResponse(found[:40])

    async def pick_folder(request: Request):
        """Open the macOS folder picker on this Mac and return the chosen POSIX path."""
        _same_origin(request)
        import subprocess as sp
        from starlette.concurrency import run_in_threadpool
        script = ('POSIX path of (choose folder with prompt "Choose the folder with the videos for one film" '
                  'default location (path to movies folder))')

        def run():
            return sp.run(["osascript", "-e", script], capture_output=True, text=True, timeout=600)
        try:
            r = await run_in_threadpool(run)
        except sp.TimeoutExpired:
            return JSONResponse({"cancelled": True})
        if r.returncode != 0:
            return JSONResponse({"cancelled": True})
        return JSONResponse({"cancelled": False, "path": r.stdout.strip().rstrip("/")})

    async def styles(request: Request):
        return JSONResponse([{"name": n, "where": w} for n, w, _ in C.list_styles(C.load(None))])

    async def ingest_start(request: Request):
        _same_origin(request)
        e = E()
        job = S["jobs"].get(str(e))
        if job and job["proc"].poll() is None:
            raise HTTPException(409, "ingest is already running for this project")
        log = Layout(e).ingest_log
        log.parent.mkdir(parents=True, exist_ok=True)
        exe = Path(__import__("sys").executable).with_name("localcut")
        cmd = [str(exe) if exe.exists() else "localcut", "ingest", "--edit-dir", str(e)]
        fh = open(log, "w", encoding="utf-8")
        proc = __import__("subprocess").Popen(cmd, stdout=fh, stderr=__import__("subprocess").STDOUT,
                                              cwd=str(e), env={**os.environ, "PYTHONUNBUFFERED": "1"})
        S["jobs"][str(e)] = {"proc": proc, "log": log, "started": time.time(), "fh": fh}
        return JSONResponse({"running": True}, status_code=202)

    async def ingest_status(request: Request):
        e = E()
        job = S["jobs"].get(str(e))
        log = Layout(e).ingest_log
        tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-12:] if log.exists() else []
        if not job:
            return JSONResponse({"running": False, "rc": None, "tail": tail})
        rc = job["proc"].poll()
        if rc is not None and not job["fh"].closed:
            job["fh"].close()
        return JSONResponse({"running": rc is None, "rc": rc, "elapsed": round(time.time() - job["started"]),
                             "tail": tail})

    routes = [
        Route("/", index),
        Route("/api/projects", projects, methods=["GET"]),
        Route("/api/projects/select", project_select, methods=["POST"]),
        Route("/api/projects/forget", project_forget, methods=["POST"]),
        Route("/api/projects/new", project_new, methods=["POST"]),
        Route("/api/styles", styles),
        Route("/api/folder-info", folder_info),
        Route("/api/folder-suggestions", folder_suggestions),
        Route("/api/pick-folder", pick_folder, methods=["POST"]),
        Route("/api/ingest", ingest_status, methods=["GET"]),
        Route("/api/ingest", ingest_start, methods=["POST"]),
        Route("/api/project", project),
        Route("/api/edl", edl),
        Route("/api/verify/{render}", verify),
        Route("/api/scenes", scenes),
        Route("/api/settings", settings),
        Route("/api/feedback", feedback_list, methods=["GET"]),
        Route("/api/feedback", feedback_add, methods=["POST"]),
        Route("/api/feedback/{fid}", feedback_update, methods=["PATCH"]),
        Route("/api/review", review_get, methods=["GET"]),
        Route("/api/review", review_set, methods=["POST"]),
        Route("/api/cut/reorder", cut_reorder, methods=["POST"]),
        Route("/api/job", job_status, methods=["GET"]),
        Route("/api/job", job_start, methods=["POST"]),
        Route("/api/reveal", reveal, methods=["POST"]),
        Route("/media/render/{name}", media_render),
        Route("/api/open-render", open_render, methods=["POST"]),
        Route("/media/image/{rel:path}", media_image),
        Mount("/static", StaticFiles(directory=STATIC), name="static"),
    ]
    return Starlette(routes=routes, middleware=[
        Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"]),
        Middleware(SecurityHeaders),
    ])


class SecurityHeaders:
    """Pure ASGI middleware: strict CSP and hardening headers on every response."""

    HEADERS = [
        (b"content-security-policy", CSP.encode()),
        (b"x-content-type-options", b"nosniff"),
        (b"referrer-policy", b"no-referrer"),
        (b"cross-origin-opener-policy", b"same-origin"),
        (b"cross-origin-resource-policy", b"same-origin"),
    ]

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        is_api = scope.get("path", "").startswith("/api/")

        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", [])) + self.HEADERS
                if is_api:
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, wrapped)


def _check_loopback(host: str) -> None:
    if host in LOOPBACK:
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise SystemExit(f"refusing to listen on {host!r}: localcut review only binds to loopback "
                     "(127.0.0.1 / ::1). To view it from another machine, use an SSH tunnel: "
                     "ssh -L 8765:127.0.0.1:8765 <this-mac>")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="localcut review", description="Local review app (loopback only)")
    ap.add_argument("--edit-dir", type=Path, default=None,
                    help="project to open (default: current dir if it is an edit dir, else pick in the UI)")
    ap.add_argument("--host", default="127.0.0.1", help="loopback only: 127.0.0.1 (default) or ::1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true", help="don't open the browser")
    args = ap.parse_args(argv)
    _check_loopback(args.host)
    edit = args.edit_dir.resolve() if args.edit_dir else None
    if edit is None and (Path.cwd() / "project.toml").exists():
        edit = Path.cwd()
    if edit is not None and not edit.is_dir():
        raise SystemExit(f"not a directory: {edit}")
    import uvicorn
    url = f"http://{'localhost' if args.host in ('127.0.0.1', 'localhost') else '[::1]'}:{args.port}/"
    print(f"localcut review → {url}  (project: {edit or 'choose in the app'}; Ctrl-C to stop)")
    if not args.no_open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(edit), host=args.host, port=args.port, log_level="warning",
                server_header=False, proxy_headers=False)


if __name__ == "__main__":
    main()
