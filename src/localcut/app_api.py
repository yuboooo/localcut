"""JSON interface for the native Mac app (`localcut app …`). Everything here prints one JSON object to stdout.

    localcut app setup                            offline dependency report for the setup panel
    localcut app projects                         registered projects
    localcut app state   [--cut C]                project and output defaults, cut list, its plan (output timeline + `film`: the film
                                                  plan the engine previews / exports, see film.py), thumbnails, hints
    localcut app save    [--cut C]   < {segments}  write cuts/<C>.yaml (previous version kept), re-plan, → state
    localcut app preview [--cut C]   < {segments}  plan without writing (live trims), → state
    localcut app renders                          renders, delivered videos for this cut and next version
    localcut app resolve [--cut C]   < {rejected, kept?}  finish a review: undo the rejected changes, accept the rest
    localcut app context [--cut C]   < {…}         write work/app/context.json (what the user is looking at)
    localcut app waveform --source FILE           audio peaks for the timeline (cached in work/app/waveforms/)
    (serve also: covers / set_cover — the cover images in covers/ and the chosen one, see covers.py)
    localcut app serve                            stay running: one JSON request per line on stdin → one reply
                                                  per line on stdout ({"id", "result"} or {"id", "error"}).
                                                  The app keeps one of these alive, so edits don't pay for
                                                  starting Python, imports and media probes every time.
                                                  It also answers: history, restore, settings, set_settings (including output defaults),
                                                  inspect / create (new project from a folder), styles,
                                                  style_preview / style_set / style_save_card / style_duplicate.
    localcut app ingest [--check | --auto | --cancel] --edit-dir D             prepare the footage, progress in work/app/prep.json (the app
                                                  starts this as a detached process, so it survives quitting)

Review: the app keeps the last cut list the user approved (work/app/accepted-<cut>.json). Anything that changes
the cut list outside the app — e.g. the agent (Claude Code / Codex) editing cuts/<cut>.yaml — shows up in `state` as `review.changes`
(`state.inputs` lists every file the film depends on; the app reloads when any of them changes)
(added / removed / trimmed / edited / moved, per shot) until the user accepts or rejects each one.

The app never writes cut lists itself: it sends the whole segment list and this module validates, keeps
history, plans, and answers with the new state. All times in "plan" are on the output timeline.
save (optional origin: edit/undo/redo), restore and resolve record best-effort project-local
feedback. Resolve distinguishes explicitly kept changes from passive retention. A plain save carries no information about intent.
State accepts preferred_cut on reopen, falling back to main or the first available cut.
Settings keep display_name separate from the ASCII export name.
Notebook methods: insights (query, offset or current id), stories (optional name), taste (actions in taste.handle and the latest idle review for Preferences).
"""

from __future__ import annotations

import argparse
import contextlib
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

from . import config as C
from . import cutdiff, feedback
from . import planner
from .layout import DEFAULT_CUT, Layout, check_cut_name, find_edit_dir, folder_title

SEG_REQUIRED = ("src", "in", "out")


def _out(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.stdout.write("\n")
    sys.stdout.flush()


def _fail(msg: str, code: int = 1):
    _out({"error": msg})
    sys.exit(code)


# ---------------------------------------------------------------- reading


def _load_cut(L: Layout, cut: str) -> dict:
    p = L.cut_file(cut)
    if not p.exists():
        return {"grade": "base", "segments": []}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {"segments": []}


def _norm(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text.lower())


def _words(L: Layout, stem: str) -> list[dict]:
    p = L.transcripts / f"{stem}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("words", [])
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _heard(words: list[dict], t0: float, t1: float) -> str:
    ws = [w for w in words if w.get("type", "word") == "word" and w["start"] < t1 and w["end"] > t0]
    out = ""
    for w in ws:
        txt = w.get("text", "")
        if out and re.match(r"[A-Za-z0-9]", txt) and re.search(r"[A-Za-z0-9]$", out):
            out += " "
        out += txt
    return out.strip()


def _thumbs(L: Layout) -> dict[str, list[tuple[float, str]]]:
    out: dict[str, list[tuple[float, str]]] = {}
    if not L.scenes.is_dir():
        return out
    for j in L.scenes.glob("*.json"):
        try:
            d = json.loads(j.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        items = []
        for sh in d.get("shots", []):
            frames = [Path(f).name for f in sh.get("frames", [])]
            times = sh.get("frame_times") or [sh["start"] + (sh["end"] - sh["start"]) * (k + 1) / (len(frames) + 1)
                                              for k in range(len(frames))]
            for t, name in zip(times, frames):
                f = L.scenes / j.stem / name
                if f.is_file():
                    items.append((float(t), str(f)))
        out[j.stem] = sorted(items)
    return out


def _canvas(cfg: dict) -> dict:
    o = cfg["output"]
    short = 1080
    long_ = 1920
    w, h = (long_, short) if o.get("orientation", "landscape") == "landscape" else (short, long_)
    return {"width": w, "height": h, "fps": str(o.get("fps", "30000/1001"))}


def _plan(L: Layout, cut: str, data: dict, write: bool) -> tuple[dict | None, list[str]]:
    cfg = C.load(L.edit)
    C.activate_tools(cfg)
    if not data.get("segments"):
        return None, []
    try:
        edl = planner.plan(data, cfg, L.edit, subtitles_name=L.rel(L.subs(cut)), cut_name=cut)
    except SystemExit as e:                 # planner reports user errors (unknown source, missing beats) this way
        return None, [str(e)]
    except (KeyError, ValueError, TypeError) as e:
        return None, [f"cut list problem: {e}"]
    problems = planner.check(edl, cfg)
    if write:
        L.edl(cut).parent.mkdir(parents=True, exist_ok=True)
        L.edl(cut).write_text(json.dumps(edl, indent=1, ensure_ascii=False), encoding="utf-8")
    return edl, problems


def write_summary(L: Layout, cut: str, plan: dict) -> None:
    """work/app/summary.json — what a project picker shows without opening the project."""
    p = L.app_state / "summary.json"
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        old = {}
    poster = next((r["thumb"] for r in plan["ranges"] if r.get("thumb")), None)
    cuts = dict(old.get("cuts") or {})
    cuts[cut] = {"length": plan["total"], "shots": len(plan["ranges"])}
    summary = {"title": L.display_name, "name": L.project_name, "edit_dir": str(L.edit), "poster": poster,
               "cuts": cuts, "last_cut": cut, "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "exports": sum(1 for x in L.exports.glob("*.mp4")) if L.exports.is_dir() else 0}
    if summary != {**old, "updated": summary["updated"]}:
        _projects_cache["value"] = None                        # the gallery shows this summary
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")


_projects_cache: dict = {"at": 0.0, "value": None}
_projects_lock = __import__("threading").Lock()


def projects(max_age: float = 30.0) -> list[dict]:
    """Registered projects plus any found under ~/Movies — cached briefly (scanning a big Movies folder is slow,
    and several views ask at once); concurrent callers share one scan."""
    with _projects_lock:
        if _projects_cache["value"] is not None and time.time() - _projects_cache["at"] < max_age:
            return _projects_cache["value"]
        value = _projects_scan()
        _projects_cache.update(at=time.time(), value=value)
        return value


def _projects_scan() -> list[dict]:
    """Registered projects plus any localcut project found under ~/Movies (edit/project.toml), newest first."""
    from . import project as P
    seen: dict[str, dict] = {}
    for item in P.listing():
        if item.get("exists"):
            seen[item["edit_dir"]] = {"edit_dir": item["edit_dir"], "name": item["name"],
                                      "last_opened": item.get("last_opened")}
    root = Path(os.environ.get("LOCALCUT_SCAN_ROOT") or (Path.home() / "Movies"))   # demo / tests: a different root
    if root.is_dir():
        for toml in list(root.glob("*/edit/project.toml")) + list(root.glob("localcut-projects/*/edit/project.toml")):
            e = str(toml.parent.resolve())
            seen.setdefault(e, {"edit_dir": e, "name": toml.parent.parent.name, "last_opened": None})
    out = []
    for e, item in seen.items():
        sp = Path(e) / "work" / "app" / "summary.json"
        try:
            summ = json.loads(sp.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            summ = {}
        cuts = summ.get("cuts") or {}
        main = cuts.get(summ.get("last_cut") or "") or next(iter(cuts.values()), {})
        out.append({**item, "title": Layout(Path(e)).display_name, "poster": summ.get("poster"),
                    "length": main.get("length"), "cuts": len(cuts) or None, "updated": summ.get("updated"),
                    "exports": summ.get("exports")})
    out.sort(key=lambda x: (x.get("last_opened") or x.get("updated") or ""), reverse=True)
    return out


WAVE_RATE = 50          # peaks per second of source


def waveform(L: Layout, source: str) -> dict:
    """Peak levels (0–255, WAVE_RATE per second) of a source's audio, cached next to the project."""
    src = Path(source)
    out = L.app_state / "waveforms" / f"{src.stem}.json"
    if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
        return {"path": str(out)}
    import numpy as np
    sr = WAVE_RATE * 20
    cfg = C.load(L.edit)
    C.activate_tools(cfg)
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
                       capture_output=True)
    a = np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0 if r.stdout else np.zeros(0, np.float32)
    n = len(a) // 20
    peaks = np.abs(a[: n * 20]).reshape(n, 20).max(axis=1) if n else np.zeros(0)
    # perceptual scale: dB from −48 to 0 → 0–255
    db = 20 * np.log10(np.maximum(peaks, 1e-5))
    level = np.clip((db + 48) / 48, 0, 1) * 255
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"rate": WAVE_RATE, "peaks": [int(x) for x in level]}), encoding="utf-8")
    return {"path": str(out)}


def _baseline_path(L: Layout, cut: str) -> Path:
    return L.app_state / f"accepted-{cut}.json"


def baseline(L: Layout, cut: str, current: list | None = None) -> list:
    """The last segment list the user approved (created from the current cut list the first time)."""
    p = _baseline_path(L, cut)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        segs = current if current is not None else (_load_cut(L, cut).get("segments") or [])
        set_baseline(L, cut, segs)
        return segs


def set_baseline(L: Layout, cut: str, segments: list) -> None:
    p = _baseline_path(L, cut)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(segments, ensure_ascii=False, indent=1), encoding="utf-8")


def review(L: Layout, cut: str, segments: list, plan: dict | None) -> dict:
    base = baseline(L, cut, segments)
    changes = cutdiff.diff(base, segments)
    ranges = (plan or {}).get("ranges") or []
    total = (plan or {}).get("total") or 0.0
    for c in changes:
        j = c["new_index"]
        if j is not None and j < len(ranges):
            c["t"], c["dur"] = ranges[j]["t"], ranges[j]["dur"]
        else:                                     # removed: where it used to be, i.e. before the next kept shot
            nxt = next((x for x in changes if x["new_index"] is not None and (x.get("base_index") or 0) > c["base_index"]), None)
            c["t"], c["dur"] = (ranges[nxt["new_index"]]["t"] if nxt and nxt["new_index"] < len(ranges) else total), 0.0
    return {"changes": changes, "pending": bool(changes), "base_segments": base if changes else None}


def _inputs(L: Layout, cut: str, cfg: dict, plan: dict | None) -> list[str]:
    """Every file the film on screen depends on — the app reloads when any of them changes (the agent may edit the
    cut list, project.toml, a style, the music or graphics frames)."""
    paths = [L.cut_file(cut), L.project_toml, C.GLOBAL_CONFIG]
    paths += [p for p in (C.find_style(cfg, n) for n in cfg.get("_styles_loaded", [])) if p]
    film = (plan or {}).get("film") or {}
    m = film.get("music")
    if m:
        paths += [Path(m["path"]), L.beats_json(cfg["music"].get("file") or m["path"])]
    for o in film.get("overlays", []):
        paths += [Path(f) for f in o.get("frames", [])]
    if film.get("intro"):
        paths.append(Path(film["intro"]["cover"]))
    for r in film.get("ranges", []):
        paths.extend(Path(c["path"]) for c in r.get("cutaways", []))
        if r.get("window"):
            paths.append(Path(r["window"]["frame"]))
    out, seen = [], set()
    for p in paths:
        s = str(p)
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def state(L: Layout, cut: str, data: dict | None = None, write_plan: bool = False) -> dict:
    cfg = C.load(L.edit)
    on_disk = data is None or write_plan          # live previews (trims in progress) are not reviewed
    data = data if data is not None else _load_cut(L, cut)
    edl, problems = _plan(L, cut, data, write_plan)
    thumbs = _thumbs(L)
    segs = data.get("segments") or []
    plan = None
    hints = []
    if edl:
        ranges = []
        for i, r in enumerate(edl["ranges"]):
            sp = float(r.get("speed", 1.0))
            dur = (r["end"] - r["start"]) / sp + float(r.get("hold_end", 0.0))
            words = _words(L, r["source"])
            src_seg = segs[i] if i < len(segs) else {}
            subs = []
            for k, s in enumerate(r.get("subs", [])):
                t0 = r["_t"] + (float(s[0]) - r["start"]) / sp
                t1 = r["_t"] + (float(s[1]) - r["start"]) / sp
                subs.append({"t0": round(t0, 3), "t1": round(t1, 3), "zh": s[2], "en": s[3],
                             "src0": s[0], "src1": s[1]})
                said = _heard(words, float(s[0]), float(s[1]))
                typed = s[2] or s[3]
                score = max((difflib.SequenceMatcher(None, _norm(x), _norm(said)).ratio() for x in (s[2], s[3]) if x),
                            default=1.0)
                if said and typed and score < 0.45:
                    hints.append({"segment": i, "line": k, "kind": "subtitle_vs_audio",
                                  "text": f"The subtitle says “{typed}”, the audio sounds like “{said}”."})
            items = thumbs.get(r["source"], [])
            mid = (r["start"] + r["end"]) / 2
            thumb = min(items, key=lambda x: abs(x[0] - mid))[1] if items else None
            # frames for the timeline filmstrip: everything inside the range, plus the nearest one on each side
            inside = [(t, f) for t, f in items if r["start"] <= t <= r["end"]]
            before = [x for x in items if x[0] < r["start"]][-1:]
            after = [x for x in items if x[0] > r["end"]][:1]
            frames = [[round(t, 2), f] for t, f in before + inside + after]
            ranges.append({
                "i": i, "source": r["source"], "path": edl["sources"].get(r["source"]),
                "start": r["start"], "end": r["end"], "speed": sp, "hold": float(r.get("hold_end", 0.0)),
                "t": r["_t"], "dur": round(dur, 4), "fit": r.get("fit"),
                "mute": bool(r.get("mute")),
                "gain_db": float(r.get("gain_db", 0.0)), "label": r.get("beat", ""),
                "type": src_seg.get("type", "dialogue"), "subs": subs, "thumb": thumb, "frames": frames,
                "heard": _heard(words, r["start"], r["end"]),
            })
        music = None
        if edl.get("music"):
            m = edl["music"]
            mf = Path(m["file"])
            music = {**m, "path": str(mf if mf.is_absolute() else (L.edit / mf).resolve())}
        # shots for the script / timeline; the picture and sound themselves are in plan["film"]
        plan = {"ranges": ranges, "music": music, "total": edl["total_duration_s"]}
        # the film as the engine draws it — the app previews this, `localcut render` exports this (film.py)
        from . import film
        cv = _canvas(cfg)
        try:
            plan["film"] = film.film_plan(L, edl, (int(cv["width"]), int(cv["height"])),
                                          fps=str(cfg["output"].get("fps", "30000/1001")),
                                          intro=film.intro_for(L, cfg))
        except Exception as e:                                  # noqa: BLE001 — never block editing on the preview
            plan["film"] = None
            print(f"film plan: {e}", file=sys.stderr)
    if on_disk and plan:
        write_summary(L, cut, plan)
    rv = review(L, cut, segs, plan) if on_disk else {"changes": [], "pending": False,
                                                                         "base_segments": None}
    return {
        "review": rv,
        "project": {"name": L.project_name, "title": L.display_name, "edit_dir": str(L.edit),
                    "output": output_defaults(cfg),
                    "cuts": L.cut_names(), "canvas": _canvas(cfg), "exports": str(L.exports)},
        "cut": cut, "segments": segs, "plan": plan, "problems": problems, "hints": hints,
        "cut_mtime": L.cut_file(cut).stat().st_mtime if L.cut_file(cut).exists() else None,
        "inputs": _inputs(L, cut, cfg, plan),
    }


# ---------------------------------------------------------------- writing


def _validate(segments) -> list[dict]:
    if not isinstance(segments, list):
        raise ValueError("segments must be a list")
    out = []
    for k, s in enumerate(segments):
        if not isinstance(s, dict) or any(f not in s for f in SEG_REQUIRED):
            raise ValueError(f"segment {k + 1}: needs src, in, out")
        s = dict(s)
        s["in"], s["out"] = float(s["in"]), float(s["out"])
        if s["out"] <= s["in"]:
            raise ValueError(f"segment {k + 1}: out must be after in")
        out.append(s)
    return out


def write_cut(L: Layout, cut: str, data: dict, note: str = "edited in the localcut app") -> None:
    path = L.cut_file(cut)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        hist = L.tmp / "cut-history"
        hist.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        dst, k = hist / f"{cut}-{stamp}.yaml", 1
        while dst.exists():                                  # never overwrite an earlier version
            dst, k = hist / f"{cut}-{stamp}{k}.yaml", k + 1
        shutil.copy2(path, dst)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"# Cut list '{cut}' — {note} {time.strftime('%Y-%m-%d %H:%M')}\n")
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False, width=120)
    os.replace(tmp, path)


def save(L: Layout, cut: str, body: dict) -> dict:
    """The user's own edit in the app: write it and treat it as approved."""
    data = _load_cut(L, cut)
    previous = data.get("segments") or []
    data["segments"] = _validate(body.get("segments"))
    write_cut(L, cut, data)
    if not body.get("keep_review"):
        set_baseline(L, cut, data["segments"])
        feedback.record(L, cut, previous, data["segments"], origin=body.get("origin", "save"))
    return state(L, cut, data, write_plan=True)


def resolve(L: Layout, cut: str, body: dict) -> dict:
    """Finish a review: undo the rejected changes, accept the rest; the result becomes the new baseline."""
    data = _load_cut(L, cut)
    segs = data.get("segments") or []
    base = baseline(L, cut, segs)
    rejected = body.get("rejected") or []
    result = cutdiff.resolve(base, segs, rejected)
    data["segments"] = _validate(result)
    if result != segs:
        write_cut(L, cut, data, note="review finished in the localcut app")
    set_baseline(L, cut, data["segments"])
    feedback.record(L, cut, base, segs, rejected=rejected, kept=body.get("kept"), result=data["segments"])
    return state(L, cut, data, write_plan=True)


def history(L: Layout, cut: str, limit: int = 30) -> dict:
    """Earlier saved versions of a cut list (every save keeps the previous one), newest first."""
    out = []
    hist = L.tmp / "cut-history"
    for f in sorted(hist.glob(f"{cut}-*.yaml"), key=lambda p: (p.stat().st_mtime, p.name), reverse=True)[:limit]:
        try:
            segs = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("segments") or []
        except yaml.YAMLError:
            continue
        length = sum(max(0.0, (float(x.get("out", 0)) - float(x.get("in", 0))) / float(x.get("speed", 1) or 1)) for x in segs
                     if isinstance(x, dict))
        out.append({"id": f.name, "saved": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(f.stat().st_mtime)),
                    "shots": len(segs), "length": round(length, 1)})
    return {"versions": out}


def restore(L: Layout, cut: str, body: dict) -> dict:
    """Bring back an earlier saved version (itself saved as a new edit, so it can be undone)."""
    name = str(body.get("id", ""))
    if not re.match(r"^[A-Za-z0-9_-]+-\d{8}-\d{6}(-\d+)?\.yaml$", name):
        raise ValueError("bad version id")
    f = L.tmp / "cut-history" / name
    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    return save(L, cut, {"segments": data.get("segments") or [], "origin": "restore"})


def write_context(L: Layout, cut: str, body: dict) -> dict:
    """What the user is looking at, for an agent working alongside the app (work/app/context.json)."""
    ctx = {k: body.get(k) for k in ("playhead", "shot", "drawing", "selection", "note")}
    ctx.update({"cut": cut, "cut_list": L.rel(L.cut_file(cut)), "edit_dir": str(L.edit),
                "updated": time.strftime("%Y-%m-%dT%H:%M:%S")})
    p = L.app_state / "context.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ctx, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "path": str(p)}


def preview(L: Layout, cut: str, body: dict) -> dict:
    data = _load_cut(L, cut)
    data["segments"] = _validate(body.get("segments"))
    return state(L, cut, data, write_plan=False)


# ---------------------------------------------------------------- new project


_probe_cache: dict[tuple, dict] = {}


def _probe(video: Path) -> dict:
    """Duration and orientation of a video (cached by path + size + mtime for the life of the process)."""
    try:
        st = video.stat()
        key = (str(video), st.st_size, st.st_mtime)
    except OSError:
        key = (str(video), 0, 0)
    if key in _probe_cache:
        return _probe_cache[key]
    _probe_cache[key] = _probe_uncached(video)
    return _probe_cache[key]


def _probe_many(videos: list[Path]) -> list[dict]:
    """Probe in parallel — a 100-clip folder takes about a second instead of six."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as ex:
        return list(ex.map(_probe, videos))


def _probe_uncached(video: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height:stream_side_data=rotation:format=duration", "-of", "json", str(video)],
                       capture_output=True, text=True)
    try:
        d = json.loads(r.stdout or "{}")
        st = (d.get("streams") or [{}])[0]
        w, h = int(st.get("width", 0)), int(st.get("height", 0))
        rot = abs(int(float(((st.get("side_data_list") or [{}])[0]).get("rotation", 0) or 0)))
        if rot in (90, 270):
            w, h = h, w
        return {"duration": float(d.get("format", {}).get("duration", 0) or 0), "portrait": h > w}
    except (ValueError, KeyError, IndexError, TypeError):
        return {"duration": 0.0, "portrait": False}


def inspect_folder(folder: str) -> dict:
    """What a footage folder holds, before making it a project."""
    from . import project as P
    from .layout import slug
    f = Path(folder).expanduser().resolve()
    if f.name == "edit" and (f / "project.toml").exists():
        f = f.parent
    if not f.is_dir():
        raise ValueError(f"not a folder: {f}")
    if (f / "edit" / "project.toml").exists():
        return {"folder": str(f), "is_project": True, "edit_dir": str(f / "edit")}
    cfg = C.load(None)
    C.activate_tools(cfg)
    videos = sorted(p for p in f.iterdir() if p.is_file() and p.suffix.lower() in P.VIDEO_EXTS)
    probes = _probe_many(videos)
    sub_with_videos = [d.name for d in sorted(f.iterdir()) if d.is_dir() and not d.name.startswith(".")
                       and d.name != "edit" and P.count_videos(d) > 0] if not videos else []
    portrait = sum(1 for x in probes if x["portrait"])
    return {"folder": str(f), "is_project": False, "videos": len(videos),
            "duration": round(sum(x["duration"] for x in probes), 1),
            "orientation": "portrait" if portrait > len(videos) / 2 else "landscape",
            "name": slug(f.name) or "my-film", "title": folder_title(f.name),
            "styles": [n for n, _, _ in C.list_styles(cfg)], "subfolders_with_videos": sub_with_videos}


def _invalidate_projects() -> None:
    _projects_cache["value"] = None


def create_project(body: dict) -> dict:
    """localcut init, from the app: edit/ with settings, an empty cut list, registered."""
    from . import project as P
    from .layout import slug
    folder = Path(str(body.get("folder", ""))).expanduser().resolve()
    style = str(body.get("style", "") or "")
    display = _display_name(body.get("display_name", ""))
    edit = P.init_project(folder, style, verbose=False)
    if os.environ.get("LOCALCUT_SELFTEST"):                  # app self-tests never show up in the user's projects
        P.forget(str(edit.resolve()))
    _invalidate_projects()
    toml = edit / "project.toml"
    text = toml.read_text(encoding="utf-8")
    name = slug(str(body.get("name", "") or "")) or slug(folder.name) or "my-film"
    text = re.sub(r'^name = ".*?"', f'name = "{name}"', text, count=1, flags=re.M)
    if body.get("orientation") in ("landscape", "portrait"):
        text = re.sub(r'^orientation = ".*?"', f'orientation = "{body["orientation"]}"', text, count=1, flags=re.M)
    if display:
        text = toml_set(text, "project", "display_name", display)
    toml.write_text(text, encoding="utf-8")
    # starting point: every video, whole, in shooting order (a rough assembly) — never overwrite an existing cut
    L = Layout(edit)
    cut_file = L.cut_file(DEFAULT_CUT)
    existing = (yaml.safe_load(cut_file.read_text(encoding="utf-8")) or {}).get("segments") if cut_file.exists() else None
    if not existing:
        cfg = C.load(edit)
        C.activate_tools(cfg)
        videos = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in P.VIDEO_EXTS)
        def when(v):
            st = planner.shooting_time(v)
            return (st.timestamp() if st else v.stat().st_mtime, v.name)
        _probe_many(videos)                                    # warm (usually already cached by inspect)
        segs = []
        for v in sorted(videos, key=when):
            d = _probe(v)["duration"]
            if d > 0.2:
                segs.append({"src": v.stem, "in": 0.0, "out": round(d - 0.05, 3), "type": "fixed", "label": v.stem})
        if segs:
            write_cut(L, DEFAULT_CUT, {"grade": "base", "segments": segs}, note="every video in shooting order (starting point)")
            set_baseline(L, DEFAULT_CUT, segs)
            (L.app_state).mkdir(parents=True, exist_ok=True)       # lets `status --brief` tell "untouched assembly"
            (L.app_state / "assembly.json").write_text(json.dumps(segs, ensure_ascii=False), encoding="utf-8")
    if body.get("prepare") is False and not (L.app_state / "prep.json").exists():
        L.app_state.mkdir(parents=True, exist_ok=True)
        _write_prep(L, dict(stage="skipped", state="skipped", done=0, total=0, fraction=0, eta_s=0))
    return {"edit_dir": str(edit)}


@contextlib.contextmanager
def preparation_lock(L: Layout):
    """One active app or CLI ingest per project. The OS releases this on exit."""
    import fcntl
    if not L.project_toml.is_file() or L.app_state.resolve() != L.app_state:
        raise SystemExit("expected a project with local app state")
    L.app_state.mkdir(parents=True, exist_ok=True)
    fd = os.open(L.app_state / "prep.lock", os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Preparation already running for this project")
        yield
    finally:
        os.close(fd)


def _write_prep(L: Layout, status: dict) -> None:
    with tempfile.TemporaryDirectory(dir=L.app_state) as folder:
        tmp = Path(folder) / "prep.json"
        tmp.write_text(json.dumps({**status, "updated": time.time()}), encoding="utf-8")
        os.replace(tmp, L.app_state / "prep.json")


def request_cancel(L: Layout, expected_run: str | None = None) -> bool:
    """Signal only a run-specific marker. Never send a signal to a PID from a project file."""
    if L.app_state.resolve() != L.app_state:
        return False
    try:
        status = json.loads((L.app_state / "prep.json").read_text())
    except (OSError, ValueError):
        return False
    if not isinstance(status, dict):
        return False
    run = status.get("run")
    if expected_run is not None and expected_run != run:
        return False
    if status.get("state") != "running" or not isinstance(run, str) or not re.fullmatch("[0-9a-f]{32}", run):
        return False
    with contextlib.suppress(FileExistsError):
        (L.app_state / f"cancel-{run}").touch(exist_ok=False)
    return True


def check_preparation(L: Layout) -> dict:
    """Reconcile queued local work without starting a decoder or a model."""
    from . import maintenance
    try:
        with preparation_lock(L):
            return maintenance.check_locked(L)
    except SystemExit as exc:
        return dict(action="running" if "already running" in str(exc) else "unavailable", pending=0)
    except (OSError, ValueError, TypeError):
        return dict(action="unavailable", pending=0)


def supervise_ingest(L: Layout, *, automatic=False) -> None:
    """Own the worker group so cancellation stops its decoders too, even during long probes."""
    import signal
    import uuid
    with preparation_lock(L):
        if automatic:
            from . import maintenance
            if maintenance.check_locked(L)["action"] != "prepare":
                return
        run = uuid.uuid4().hex
        marker = L.app_state / f"cancel-{run}"
        status = dict(stage="start", state="running", run=run, pid=os.getpid(), fraction=0,
                      eta_s=0, file=None, done=0, total=0, note=None, warnings=[], audio_failed=0)
        _write_prep(L, status)
        cmd = [sys.executable, "-P", "-m", "localcut.cli", "app", "ingest", "--edit-dir", str(L.edit)]
        env = {**os.environ, "LOCALCUT_PREP_RUN": run}
        if automatic:
            cmd.append("--auto")
            env["HF_HUB_OFFLINE"] = "1"
        with subprocess.Popen(cmd, start_new_session=True, env=env) as worker:
            while True:
                try:
                    code = worker.wait(timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    if marker.exists():
                        # The worker is our unreaped child. Its own session excludes the GUI and caller.
                        with contextlib.suppress(ProcessLookupError):
                            os.killpg(worker.pid, signal.SIGTERM)
                        try:
                            code = worker.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            os.killpg(worker.pid, signal.SIGKILL)
                            code = worker.wait()
                        break
        if code:
            state = "cancelled" if marker.exists() else "incomplete"
            _write_prep(L, {**status, "stage": state, "state": state, "note": f"Preparation {state}"})
        marker.unlink(missing_ok=True)
        if code:
            raise SystemExit(1)


def ingest_with_progress(L: Layout, *, automatic=False) -> None:
    """Prepare footage (speech → text, shots → frames, sound maps, reading views), printing one JSON progress line per step:
    {"stage", "file", "done", "total", "fraction", "eta_s"}. Cached work is skipped, so it can be re-run."""
    from . import maintenance, moments, scenes, transcribe
    from . import project as P
    cfg = C.load(L.edit)
    tools = C.load(None) if automatic else cfg
    C.activate_tools(tools)
    transcribe.configure(tools["asr"])
    vd = C.videos_dir(cfg, L.edit)
    videos = sorted(p for p in vd.iterdir() if p.is_file() and p.suffix.lower() in P.VIDEO_EXTS)
    L.app_state.mkdir(parents=True, exist_ok=True)
    queue = maintenance.reconcile(L, retry_audio=not automatic)
    jobs = queue.get("jobs", {})
    todo = [v for v in videos if v.name in jobs]
    failed_audio = []

    def defer_until_changed():
        _write_prep(L, dict(stage="incomplete", state="incomplete", run=os.environ.get("LOCALCUT_PREP_RUN"),
                            fraction=0, done=0, total=len(todo), eta_s=0, warnings=[],
                            waiting_for=maintenance.fingerprint(queue),
                            note="Waiting for readable footage. Retry manually or finish copying the files."))

    try:
        probes = _probe_many(todo)
        if automatic and any(info["duration"] <= 0 or not v.stat().st_size for v, info in zip(todo, probes)):
            return defer_until_changed()
        maintenance.reconcile(L, expected=queue, retry_audio=not automatic)
    except (FileNotFoundError, maintenance.FootageChanging):
        if automatic:
            return defer_until_changed()
        raise
    durs = {v: max(1.0, x["duration"]) for v, x in zip(todo, probes)}
    total_media = sum(durs.values())
    # Measured on Apple Silicon. Only charge the stages that need actual work.
    weights = {"speech": 4 / 60, "shots": 1 / 3, "audio": 1 / 60}
    budget = sum(durs[v] * weights[job] for v in todo for job in jobs[v.name]) + 5
    done_s = 0.0
    started = time.time()

    smooth = {"eta": None}

    warnings = []
    audio_failed = 0

    def emit(stage, file=None, done=0, total=0, note=None):
        frac = min(0.999, done_s / budget) if stage != "done" else 1.0
        elapsed = time.time() - started
        left = max(0.0, budget - done_s)
        raw = left * (elapsed / done_s) if done_s > 1 else left
        prev = smooth["eta"]
        # smoothed, and never jumping up by much: a countdown people can trust
        eta = 0 if stage in ("done", "incomplete") else (raw if prev is None else min(prev + 5, 0.6 * prev + 0.4 * raw))
        smooth["eta"] = eta
        line = {"stage": stage, "file": file, "done": done, "total": total, "fraction": round(frac, 4),
                "eta_s": round(max(0, eta)), "note": note}
        print(json.dumps(line, ensure_ascii=False), flush=True)
        if stage == "warning":
            warnings.append(f"{file}: {note}" if file else note)
        else:
            state = stage if stage in ("done", "incomplete") else "running"
            _write_prep(L, {**line, "state": state, "pid": os.getpid(), "videos": len(videos),
                            "warnings": warnings[:10], "audio_failed": audio_failed,
                            "run": os.environ.get("LOCALCUT_PREP_RUN")})

    base = L.analysis_root
    emit("start", total=len(todo), note=f"{len(todo)} videos to update, {total_media / 60:.0f} min of footage")
    if len({v.stem.casefold() for v in videos}) != len(videos):
        emit("incomplete", note="Two clips share a base name. Use distinct names in your working copy before preparing.")
        return
    for stage, weight in weights.items():
        batch = [v for v in todo if stage in jobs[v.name]]
        for k, v in enumerate(batch):
            emit(stage, v.name, k, len(batch))
            try:
                if stage == "speech":
                    transcribe.transcribe_one(v, base, verbose=False)
                elif stage == "shots":
                    scenes.process_video(v, base, "adaptive", None, 0.6, 3)
                else:
                    _, warning = moments.prepare_audio(L, v)
                    if warning:
                        failed_audio.append(v.name)
                        audio_failed += 1
                        emit("warning", None, k, len(batch), note=warning)
            except Exception as e:  # noqa: BLE001 — one bad file mustn't stop the rest
                emit("warning", v.name, k, len(batch), note=f"{stage}: {e}")
            done_s += durs[v] * weight
        emit(stage, None, len(batch), len(batch))
    packed = False
    if queue.get("reading") or not automatic:
        emit("reading", None, 0, 1)
        try:
            maintenance.pack_active(L, videos)
            packed = True
        except SystemExit as exc:
            emit("warning", note=str(exc))
    remaining = maintenance.reconcile(L, failed_audio=failed_audio, packed=packed)
    if automatic and remaining.get("revisions") != queue.get("revisions"):
        return defer_until_changed()
    if remaining["action"] != "ready" or len(warnings) > audio_failed:
        emit("incomplete", note="Some footage could not be prepared. Check the log and retry.")
        return
    emit("done", None, 1, 1, note=f"Ready, {audio_failed} sound scans unavailable" if audio_failed else "ready")
    if os.environ.get("LOCALCUT_NOTIFY"):               # the app may be closed: tell the user with a system notice
        title = json.dumps(L.display_name, ensure_ascii=False)
        subprocess.run(["osascript", "-e", f'display notification "Footage is ready to edit." with title "localcut" '
                                           f'subtitle {title} sound name "Glass"'], capture_output=True)


# ---------------------------------------------------------------- project settings


def _display_name(value: str) -> str:
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("use one line for the project name")
    return value.strip()


def _toml_literal(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(float(v)) if isinstance(v, float) else str(v)
    return json.dumps(str(v), ensure_ascii=False)


def toml_set(text: str, section: str, key: str, value) -> str:
    """Set `key = value` in `[section]`, keeping every comment and other line (adds the section/key if missing)."""
    lines = text.splitlines()
    start = next((k for k, ln in enumerate(lines) if ln.strip() == f"[{section}]"), None)
    if start is None:
        return text.rstrip("\n") + f"\n\n[{section}]\n{key} = {_toml_literal(value)}\n"
    end = next((k for k in range(start + 1, len(lines)) if lines[k].lstrip().startswith("[")), len(lines))
    pat = re.compile(rf'^(\s*){re.escape(key)}\s*=\s*("(?:[^"\\]|\\.)*"|[^#]*?)(\s*#.*)?$')
    for k in range(start + 1, end):
        m = pat.match(lines[k])
        if m:
            lines[k] = f"{m.group(1)}{key} = {_toml_literal(value)}{m.group(3) or ''}"
            return "\n".join(lines) + "\n"
    lines.insert(start + 1, f"{key} = {_toml_literal(value)}")
    return "\n".join(lines) + "\n"


def output_defaults(cfg: dict) -> dict:
    return {k: cfg["output"][k] for k in ("resolution", "codec", "bitrate_mbps")}


def get_settings(L: Layout) -> dict:
    import tomllib
    cfg = C.load(L.edit)
    raw = tomllib.loads(L.project_toml.read_text(encoding="utf-8"))
    music_files = sorted(p.name for p in L.music.glob("*") if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".aac", ".flac", ".aiff"))\
        if L.music.is_dir() else []
    m = cfg["music"]
    return {"display_name": L.display_name, "output": output_defaults(cfg), "name": L.project_name, "style": raw.get("project", {}).get("style", ""),
            "orientation": cfg["output"].get("orientation", "landscape"),
            "music": {"file": Path(m.get("file") or "").name or None, "bed_db": float(m.get("bed_db", -14)),
                      "duck_db": float(m.get("duck_db", -26))},
            "music_files": music_files, "styles": [n for n, _, _ in C.list_styles(cfg)]}


def set_settings(L: Layout, cut: str, body: dict) -> dict:
    """Change project settings from the app; returns the new state (re-planned: music and shape affect the plan).
    Keys: display_name, name, style, no_repeat_shots, orientation, resolution, codec, bitrate_mbps, music_import, music_file, …"""
    from .layout import slug
    text = L.project_toml.read_text(encoding="utf-8")
    if "display_name" in body:
        text = toml_set(text, "project", "display_name", _display_name(body["display_name"]))
    if "name" in body:
        text = toml_set(text, "project", "name", slug(str(body["name"])) or L.project_name)
    if "style" in body:
        styles = {n for n, _, _ in C.list_styles(C.load(L.edit))}
        parts = [x for x in str(body["style"] or "").split("+") if x]
        if any(x not in styles for x in parts):
            raise ValueError(f"unknown style: {body['style']}")
        text = toml_set(text, "project", "style", "+".join(parts))
    if "no_repeat_shots" in body:                       # reusing shots on purpose (recaps, launch films)
        text = toml_set(text, "rules", "no_repeat_shots", bool(body["no_repeat_shots"]))
    if body.get("orientation") in ("landscape", "portrait"):
        text = toml_set(text, "output", "orientation", body["orientation"])
    for key, choices in (("resolution", (1080, 2160)), ("codec", ("h264", "hevc"))):
        if key in body:
            if body[key] not in choices:
                raise ValueError(f"invalid {key}")
            text = toml_set(text, "output", key, int(body[key]) if key == "resolution" else body[key])
    if "bitrate_mbps" in body:
        rate = body["bitrate_mbps"]
        if type(rate) not in (int, float) or not 0 <= rate <= 500 or int(rate) != rate:
            raise ValueError("Choose a whole bitrate from 0 to 500 Mbps")
        text = toml_set(text, "output", "bitrate_mbps", int(rate))
    if "music_import" in body:                          # copy a track into music/ (never move the user's file)
        src = Path(str(body["music_import"])).expanduser()
        if not src.is_file():
            raise ValueError(f"not a file: {src}")
        L.music.mkdir(parents=True, exist_ok=True)
        dst = L.music / src.name
        if not dst.exists():
            shutil.copy2(src, dst)
        body = {**body, "music_file": dst.name}
    if "music_file" in body:
        name = body["music_file"]
        if name:
            f = L.music / Path(str(name)).name
            if not f.is_file():
                raise ValueError(f"no such track in music/: {name}")
            if not L.beats_json(f).exists():               # the planner cuts to the beat: analyse once
                from . import beats
                with contextlib.redirect_stdout(sys.stderr):
                    beats.main([str(f), "--edit-dir", str(L.edit)])
            text = toml_set(text, "music", "file", f"music/{f.name}")
        else:
            text = toml_set(text, "music", "file", "")
    for key in ("bed_db", "duck_db"):
        if key in body:
            text = toml_set(text, "music", key, round(float(body[key]), 1))
    import tomllib
    tomllib.loads(text)
    L.project_toml.write_text(text, encoding="utf-8")
    _invalidate_projects()
    return {"settings": get_settings(L), "state": state(L, cut, write_plan=True)}


# ---------------------------------------------------------------- style library


def _style_used_by() -> dict[str, list[dict]]:
    import tomllib
    used: dict[str, list[dict]] = {}
    for pr in projects():
        try:
            raw = tomllib.loads((Path(pr["edit_dir"]) / "project.toml").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for name in [x for x in str(raw.get("project", {}).get("style", "")).split("+") if x]:
            used.setdefault(name, []).append({"title": pr.get("title") or pr["name"], "edit_dir": pr["edit_dir"]})
    return used


def _style_summary(raw: dict) -> list[dict]:
    """The settings of a style, in words."""
    out = []
    g = raw.get("grades") or {}
    if g:
        looks = ", ".join(k for k in g if g[k]) or "none"
        out.append({"label": "Colour looks", "value": looks})
    subs = (raw.get("subtitles") or {}).get("styles") or {}
    for k, v in subs.items():
        bits = [str(v[x]) for x in ("Fontname", "Fontsize") if x in v]
        if bits:
            out.append({"label": f"Subtitles ({k})", "value": " · ".join(bits)})
    m = raw.get("music") or {}
    if "bed_db" in m or "duck_db" in m:
        out.append({"label": "Music", "value": f"{m.get('bed_db', '–')} dB, {m.get('duck_db', '–')} dB under speech"})
    ld = raw.get("loudness") or {}
    if "integrated_lufs" in ld:
        out.append({"label": "Loudness", "value": f"{ld['integrated_lufs']} LUFS"})
    return out


def style_list() -> dict:
    import tomllib
    cfg = C.load(None)
    used = _style_used_by()
    out = []
    for name, where, path in C.list_styles(cfg):
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            raw = {}
        card = path.with_suffix(".md")
        m = raw.get("music") or {}
        out.append({"name": name, "where": where, "path": str(path), "card": card.read_text(encoding="utf-8") if card.exists() else "",
                    "card_path": str(card), "summary": _style_summary(raw), "used_by": used.get(name, []),
                    "music": {"bed_db": m.get("bed_db"), "duck_db": m.get("duck_db")},
                    "editable": where == "user", "updated": path.stat().st_mtime})
    out.sort(key=lambda x: (x["where"] != "user", x["name"]))
    return {"styles": out, "user_dir": str(C.USER_STYLES), "builtin_dir": str(C.BUILTIN_STYLES)}


def _user_style(name: str) -> Path:
    from .layout import CUT_NAME_RE
    if not CUT_NAME_RE.match(name):
        raise ValueError(f"bad style name {name!r}")
    p = C.USER_STYLES / f"{name}.toml"
    if not p.exists():
        raise ValueError(f"{name} is not one of your styles (built-in styles are read-only — duplicate it first)")
    return p


def style_save_card(body: dict) -> dict:
    p = _user_style(str(body.get("name", "")))
    p.with_suffix(".md").write_text(str(body.get("card", "")), encoding="utf-8")
    return style_list()


def style_set(body: dict) -> dict:
    p = _user_style(str(body.get("name", "")))
    text = p.read_text(encoding="utf-8")
    for key in ("bed_db", "duck_db"):
        if key in body:
            text = toml_set(text, "music", key, round(float(body[key]), 1))
    p.write_text(text, encoding="utf-8")
    return style_list()


def style_duplicate(body: dict) -> dict:
    from .layout import slug
    src_name, new = str(body.get("name", "")), slug(str(body.get("new_name", "")))
    if not new:
        raise ValueError("give the new style a name")
    src = C.find_style(C.load(None), src_name)
    if src is None:
        raise ValueError(f"no style {src_name!r}")
    C.USER_STYLES.mkdir(parents=True, exist_ok=True)
    dst = C.USER_STYLES / f"{new}.toml"
    if dst.exists():
        raise ValueError(f"you already have a style called {new}")
    shutil.copy2(src, dst)
    if src.with_suffix(".md").exists():
        card = src.with_suffix(".md").read_text(encoding="utf-8")
        dst.with_suffix(".md").write_text(f"<!-- copied from {src_name} -->\n" + card, encoding="utf-8")
    return {**style_list(), "created": new}


def style_preview(L: Layout, cut: str, body: dict) -> dict:
    """A real frame from this project, before and after the style's colour look (grades.base)."""
    import hashlib
    import tomllib
    name = str(body.get("name", ""))
    sp = C.find_style(C.load(L.edit), name)
    if sp is None:
        raise ValueError(f"no style {name!r}")
    grade = str((tomllib.loads(sp.read_text(encoding="utf-8")).get("grades") or {}).get("base", "") or "")
    src = Path(str(body.get("source", "")))
    t = float(body.get("source_time", 0.0))
    if not src.is_file():
        edl = json.loads(L.edl(cut).read_text(encoding="utf-8")) if L.edl(cut).exists() else None
        if not edl or not edl["ranges"]:
            raise ValueError("no shot to preview yet")
        r = edl["ranges"][min(len(edl["ranges"]) - 1, len(edl["ranges"]) // 3)]
        src, t = Path(edl["sources"][r["source"]]), (r["start"] + r["end"]) / 2
    cfg = C.load(L.edit)
    C.activate_tools(cfg)
    out = L.app_state / "style-preview"
    out.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f"{src}|{t:.2f}|{grade}".encode()).hexdigest()[:12]
    before, after = out / f"{src.stem}-{t:.2f}.jpg", out / f"{name}-{key}.jpg"
    base = ["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(src), "-frames:v", "1", "-q:v", "3"]
    if not before.exists():
        subprocess.run(base + ["-vf", "scale=960:-2,format=yuv420p", str(before)], check=False)
    if not after.exists():
        vf = "scale=960:-2" + (f",{grade}" if grade else "") + ",format=yuv420p"
        subprocess.run(base + ["-vf", vf, str(after)], check=False)
    return {"before": str(before) if before.exists() else None, "after": str(after) if after.exists() else None,
            "grade": grade, "source": str(src), "source_time": t}


# ---------------------------------------------------------------- covers


def covers_state(L: Layout) -> dict:
    """Cover images in covers/ (newest first), which one is chosen, and whether it opens the film."""
    from . import covers
    cfg = C.load(L.edit)
    ch = covers.chosen(L, cfg)
    return {"covers": covers.listing(L), "chosen": str(ch.resolve()) if ch else "",
            "intro": bool(cfg["output"].get("cover_intro")), "dir": str(L.covers)}


def set_cover(L: Layout, body: dict) -> dict:
    """body: {"path": image | "" (no cover)} and/or {"intro": bool}. An image outside covers/ is copied in."""
    text = L.project_toml.read_text(encoding="utf-8")
    if "path" in body:
        p = str(body["path"] or "")
        if p:
            src = Path(p).expanduser()
            if not src.exists():
                raise ValueError(f"cover not found: {p}")
            L.covers.mkdir(parents=True, exist_ok=True)
            if src.resolve().parent != L.covers.resolve():
                dst = L.covers / src.name
                shutil.copy2(src, dst)
                src = dst
            p = str(src.resolve().relative_to(L.edit.resolve()))
        text = toml_set(text, "output", "cover", p)
    if "intro" in body:
        text = toml_set(text, "output", "cover_intro", bool(body["intro"]))
    L.project_toml.write_text(text, encoding="utf-8")
    return covers_state(L)


# ---------------------------------------------------------------- resident server


def render_list(L: Layout, cut: str) -> dict:
    from .manage import export_stem, is_outdated, verify_counts
    out = []
    for r in L.all_renders():
        vc = verify_counts(L, r)
        exported = (L.exports / f"{export_stem(L, r)}{r.path.suffix}").exists() and r.mode == "final"
        out.append({"name": r.name, "path": str(r.path), "cut": r.cut, "version": r.version, "mode": r.mode,
                    "nomusic": r.nomusic, "outdated": is_outdated(L, r), "exported": exported,
                    "check": {"fail": vc[0], "warn": vc[1]} if vc else None, "mtime": r.path.stat().st_mtime})
    videos = []
    for path, version, nomusic in L.delivered_videos(cut):
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        videos.append({"path": str(path), "version": version, "nomusic": nomusic,
                       "bytes": stat.st_size, "mtime": stat.st_mtime})
    videos.sort(key=lambda item: (item["version"], item["mtime"]), reverse=True)
    return {"renders": out, "exports": str(L.exports), "videos": videos, "next_version": L.next_version(cut)}


def _dispatch(method: str, a: dict):
    if method == "projects":
        return {"projects": projects()}
    if method == "ping":
        return {"ok": True}
    if method == "styles":
        return style_list()
    if method == "style_save_card":
        return style_save_card(a.get("body") or {})
    if method == "style_set":
        return style_set(a.get("body") or {})
    if method == "style_duplicate":
        return style_duplicate(a.get("body") or {})
    if method == "inspect":
        return inspect_folder(a["folder"])
    if method == "create":
        return create_project(a.get("body") or {})
    L = Layout(Path(a["edit_dir"]).resolve())
    if not L.project_toml.exists():
        raise ValueError(f"not a localcut project: {L.edit}")
    if a.get("cut"):
        cut = check_cut_name(a["cut"])
    else:
        available = L.cut_names() or [DEFAULT_CUT]
        preferred = a.get("preferred_cut") if method == "state" else None
        cut = preferred if preferred in available else available[0]
    body = a.get("body") or {}
    if method == "taste":
        from . import reflection, taste
        result = taste.handle(L, body)
        if result.get("recording"):
            result["review"] = reflection.notebook(L)
        return result
    if method == "stories":
        from . import story
        return story.show(L, body["name"]) if body.get("name") else story.list_stories(L)
    if method == "insights":
        from . import insights
        if body.get("id"):
            row = insights.lookup(L, [body["id"]]).get(body["id"])
            if not row or row["stale"]:
                raise ValueError("This observation or source changed. Refresh the notebook.")
            return row
        return insights.search(L, query=body.get("query", ""), limit=40, offset=int(body.get("offset", 0)),
                               include_stale=True)
    if method == "state":
        return state(L, cut)
    if method == "save":
        return save(L, cut, body)
    if method == "preview":
        return preview(L, cut, body)
    if method == "resolve":
        return resolve(L, cut, body)
    if method == "context":
        return write_context(L, cut, body)
    if method == "settings":
        return get_settings(L)
    if method == "covers":
        return covers_state(L)
    if method == "set_cover":
        return set_cover(L, body)
    if method == "style_preview":
        return style_preview(L, cut, body)
    if method == "set_settings":
        return set_settings(L, cut, body)
    if method == "history":
        return history(L, cut)
    if method == "restore":
        return restore(L, cut, body)
    if method == "waveform":
        return waveform(L, a["source"])
    if method == "renders":
        return render_list(L, cut)
    raise ValueError(f"unknown method {method!r}")


HEAVY = {"taste", "insights", "stories", "waveform", "inspect", "style_preview"}      # decode media: their own lane
LIGHT = {"projects", "renders", "styles"}             # quick look-ups: never queue behind heavy work      # may touch many files / decode audio: never block edits


def serve() -> None:
    """Resident mode for the app. Edits (state/save/preview/resolve/context) run in order on this thread;
    slow look-ups run on worker threads so a long scan or a file-permission prompt can't stall editing."""
    import contextlib
    import threading
    from concurrent.futures import ThreadPoolExecutor
    out = sys.stdout
    lock = threading.Lock()
    heavy = ThreadPoolExecutor(max_workers=2)
    light = ThreadPoolExecutor(max_workers=2)
    parent = os.getppid()

    def watchdog():                      # exit with the app, even if it was killed and stdin never closed
        while True:
            time.sleep(2)
            if os.getppid() != parent:
                os._exit(0)
    threading.Thread(target=watchdog, daemon=True).start()

    def reply(rid, method, args):
        t0 = time.time()
        try:
            with contextlib.redirect_stdout(sys.stderr) if threading.current_thread() is threading.main_thread() \
                    else contextlib.nullcontext():               # stray prints must not corrupt the protocol
                result = _dispatch(method, args)
            msg = {"id": rid, "result": result}
        except SystemExit as e:
            msg = {"id": rid, "error": str(e) or "failed"}
        except Exception as e:                                  # noqa: BLE001 — report, keep serving
            msg = {"id": rid, "error": f"{type(e).__name__}: {e}"}
        sys.stderr.write(f"{time.strftime('%H:%M:%S')} {method} #{rid} {(time.time() - t0) * 1000:.0f} ms"
                         f"{' ERROR ' + msg['error'] if 'error' in msg else ''}\n")
        sys.stderr.flush()
        data = json.dumps(msg, ensure_ascii=False) + "\n"
        with lock:
            out.write(data)
            out.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        method, args, rid = req.get("method", ""), req.get("args") or {}, req.get("id")
        if method in HEAVY:
            heavy.submit(reply, rid, method, args)
        elif method in LIGHT:
            light.submit(reply, rid, method, args)
        else:
            reply(rid, method, args)
    heavy.shutdown(wait=True)
    light.shutdown(wait=True)


# ---------------------------------------------------------------- CLI


def setup_status() -> dict:
    """Offline checks only. Never launch an agent or download weights here."""
    cfg = C.load(None)
    folder = C.ffmpeg_dir(cfg)
    media_error = None
    missing = []
    if not folder or not all(shutil.which(tool, path=folder) for tool in ("ffmpeg", "ffprobe")):
        missing.append("ffmpeg and ffprobe")
    else:
        try:
            def capabilities(tool, flag):
                # macOS may spend several seconds validating libraries on first launch.
                return subprocess.run([str(Path(folder) / tool), "-hide_banner", flag],
                                      capture_output=True, text=True, check=True, timeout=20).stdout.split()
            filters = capabilities("ffmpeg", "-filters")
            encoders = capabilities("ffmpeg", "-encoders")
            capabilities("ffprobe", "-version")
            missing.extend(f for f in ("subtitles", "ass", "zscale") if f not in filters)
            missing.extend(e for e in ("h264_videotoolbox", "hevc_videotoolbox") if e not in encoders)
        except subprocess.TimeoutExpired:
            media_error = "Media tool check timed out. Choose Check Again."
        except (OSError, subprocess.SubprocessError) as exc:
            detail = getattr(exc, "stderr", "") or ""
            if "dyld" in detail or "Library not loaded" in detail:
                media_error = "macOS could not load a media library. Check for a LocalCut update."
            else:
                media_error = "Media tools were found but could not run."
    engine = C.engine_path(cfg)
    from .speech_cache import model_status
    speech = {k: model_status(cfg["asr"][k]) for k in ("model", "aligner")}
    return {"engine": bool(engine and os.access(engine, os.X_OK)),
            "mediaError": media_error, "missing": missing, "speech": speech, "cached": all(v == "ready" for v in speech.values()),
            "agents": [name for cmd, name in (("claude", "Claude Code"), ("codex", "Codex"))
                       if shutil.which(cmd)]}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="localcut app")
    ap.add_argument("cmd", choices=["setup", "projects", "state", "save", "preview", "renders",
                                    "resolve", "context", "waveform", "serve", "ingest"])
    ap.add_argument("--edit-dir", type=Path, default=None)
    ap.add_argument("--cut", default=None)
    ap.add_argument("--source", default=None)
    ap.add_argument("--run", help="only stop this preparation run (from prep.json)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="reconcile the local preparation queue without decoding")
    mode.add_argument("--auto", action="store_true", help="only prepare missing work, respecting pause and skip")
    mode.add_argument("--cancel", action="store_true", help="request cancellation of this project’s app ingest")
    args = ap.parse_args(argv)
    if args.run and not args.cancel:
        ap.error("--run requires --cancel")
    if (args.auto or args.check or args.cancel) and args.cmd != "ingest":
        ap.error("--auto, --check and --cancel require ingest")
    if args.cmd == "setup":
        return _out(setup_status())
    if args.cmd == "serve":
        return serve()
    if args.cmd == "ingest":
        import contextlib
        L = Layout(args.edit_dir.resolve() if args.edit_dir else find_edit_dir(Path.cwd()))
        if args.check:
            return _out(check_preparation(L))
        if args.cancel:
            return _out({"requested": request_cancel(L, args.run)})
        if not os.environ.get("LOCALCUT_PREP_RUN"):
            return supervise_ingest(L, automatic=args.auto)
        real = sys.stdout
        # progress lines go to stdout; anything the analysis tools print goes to stderr
        class Progress:
            def write(self, s): return sys.stderr.write(s)
            def flush(self): sys.stderr.flush()
        import builtins
        _print = builtins.print
        def progress_print(*a, **k):
            if k.get("file") is None and a and isinstance(a[0], str) and a[0].startswith("{\"stage\""):
                return _print(*a, file=real, flush=True)
            k.setdefault("file", sys.stderr)
            return _print(*a, **k)
        builtins.print = progress_print
        try:
            with contextlib.redirect_stdout(Progress()):
                ingest_with_progress(L, automatic=args.auto)
        finally:
            builtins.print = _print
        return
    try:
        if args.cmd == "projects":
            return _out({"projects": projects()})
        L = Layout(args.edit_dir.resolve() if args.edit_dir else find_edit_dir(Path.cwd()))
        if not L.project_toml.exists():
            _fail(f"not a localcut project: {L.edit}")
        cut = check_cut_name(args.cut) if args.cut else (L.cut_names() or [DEFAULT_CUT])[0]
        if args.cmd == "state":
            _out(state(L, cut))
        elif args.cmd in ("save", "preview"):
            body = json.loads(sys.stdin.read() or "{}")
            _out(save(L, cut, body) if args.cmd == "save" else preview(L, cut, body))
        elif args.cmd == "resolve":
            _out(resolve(L, cut, json.loads(sys.stdin.read() or "{}")))
        elif args.cmd == "waveform":
            if not args.source:
                _fail("--source is required")
            _out(waveform(L, args.source))
        elif args.cmd == "context":
            _out(write_context(L, cut, json.loads(sys.stdin.read() or "{}")))
        elif args.cmd == "renders":
            _out(render_list(L, cut))
    except (ValueError, RuntimeError, subprocess.TimeoutExpired, FileNotFoundError) as e:
        _fail(str(e))


if __name__ == "__main__":
    main()
