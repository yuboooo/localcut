"""The film as one engine renders it — for the app's preview and for every export.

`film_plan(L, edl, size)` turns a planned cut (EDL) into everything the native engine (`localcut-engine`, Swift:
AVFoundation + Core Image) needs to draw each frame and mix the sound: the ranges in order with their speed, freeze,
fit, zoom, window, colour (a 3D LUT baked from the style's grade) and grain; graphics overlays; subtitles and captions
as libass images; the music bed and when to duck it. The app previews exactly this plan, and `localcut render`
exports exactly this plan with the same engine — so what you see is what you get.

Colour: the grade is an ffmpeg filter chain. Its per-pixel part (eq, colorbalance, curves, …) is applied by ffmpeg
itself to an identity Hald CLUT once and saved as a PNG (`work/app/luts/<hash>.png`); the engine applies that LUT.
Spatial filters that a LUT can't hold are handled separately: `noise` → grain; denoise (hqdn3d, nlmeans, …),
sharpen (unsharp, cas), blur (gblur, boxblur) and vignette → Core Image equivalents in the engine ("spatial", applied
per frame at the output resolution; denoise is spatial only). Anything else is skipped and listed in
"skipped_filters".
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

from .layout import Layout

HALD_LEVEL = 8                                         # 512×512 image = 64³ LUT
LUT_VERSION = "2"                                      # bump when the baking changes (cache key)
# The grade sees the LUT's colours the way it sees real footage — BT.709 limited-range YUV — so YUV filters
# (eq, …) behave exactly as on the source; the engine decodes footage to RGB with the same matrix.
_AS_VIDEO = "scale=out_color_matrix=bt709:out_range=tv,format=yuv444p"
_FROM_VIDEO = "scale=in_color_matrix=bt709:in_range=tv:out_range=pc,format=rgb24"
NOT_POINTWISE = ("noise", "hqdn3d", "nlmeans", "unsharp", "gblur", "boxblur", "smartblur", "deband", "vignette",
                 "cas", "atadenoise", "bm3d", "deflicker", "fps", "scale", "crop", "pad")


def _split_chain(chain: str) -> list[str]:
    """Split an ffmpeg filter chain on top-level commas (quoted arguments may hold anything)."""
    out, cur, q = [], "", None
    for ch in chain:
        if q:
            cur += ch
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch; cur += ch
        elif ch == ",":
            out.append(cur.strip()); cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def split_grade(chain: str) -> tuple[str, float, list[str]]:
    """→ (per-pixel chain for the LUT, grain strength 0–100, filters that were dropped)."""
    keep, grain, dropped = [], 0.0, []
    for f in _split_chain(chain or ""):
        name = f.split("=", 1)[0].strip()
        if name == "noise":
            m = re.search(r"(?:alls|c0s|all_strength)=(\d+(?:\.\d+)?)", f)
            grain = max(grain, float(m.group(1)) if m else 4.0)
        elif name in NOT_POINTWISE:
            dropped.append(name)
        elif name:
            keep.append(f)
    return ",".join(keep), grain, dropped


def _args(f: str) -> tuple[list[str], dict[str, str]]:
    """'unsharp=5:5:0.8' → (['5', '5', '0.8'], {}); 'gblur=sigma=2' → ([], {'sigma': '2'})."""
    body = f.split("=", 1)[1] if "=" in f else ""
    pos, kw = [], {}
    for part in filter(None, body.split(":")):
        k, eq, v = part.partition("=")
        (kw.__setitem__(k.strip(), v.strip()) if eq else pos.append(k.strip()))
    return pos, kw


def _num(pos: list[str], kw: dict, i: int, names: tuple[str, ...], default: float) -> float:
    for n in names:
        if n in kw:
            return float(kw[n])
    return float(pos[i]) if i < len(pos) else default


def spatial_ops(chain: str) -> tuple[list[list], list[str]]:
    """The grade's spatial filters as engine ops, in chain order, and the names of those the engine can't do.

    ["denoise", luma strength (hqdn3d units)] · ["sharpen", radius px, amount] · ["blur", sigma px] ·
    ["vignette", angle rad]. Pixel sizes are at 1920 wide; the engine scales them to the canvas."""
    ops, unsupported = [], []
    for f in _split_chain(chain or ""):
        name = f.split("=", 1)[0].strip()
        if name not in NOT_POINTWISE or name in ("noise", "fps", "scale", "crop", "pad"):
            continue
        pos, kw = _args(f)
        if name == "hqdn3d":
            ops.append(["denoise", _num(pos, kw, 0, ("luma_spatial",), 4.0)])
        elif name in ("nlmeans", "atadenoise", "bm3d"):
            ops.append(["denoise", _num(pos, kw, 0, ("s", "sigma"), 4.0) if name != "atadenoise" else 4.0])
        elif name == "unsharp":
            ops.append(["sharpen", _num(pos, kw, 0, ("lx", "luma_msize_x"), 5.0) / 2,
                        _num(pos, kw, 2, ("la", "luma_amount"), 1.0)])
        elif name == "cas":
            ops.append(["sharpen", 1.0, _num(pos, kw, 0, ("strength",), 0.0) * 2])
        elif name == "gblur":
            ops.append(["blur", _num(pos, kw, 0, ("sigma",), 0.5)])
        elif name == "boxblur":
            ops.append(["blur", _num(pos, kw, 0, ("luma_radius", "lr"), 2.0) / 2])
        elif name == "vignette":
            a = kw.get("angle", kw.get("a", pos[0] if pos else "PI/5"))
            try:
                ang = float(eval(a.replace("PI", "3.141592653589793"), {"__builtins__": {}}))
            except Exception:                                  # noqa: BLE001 — expressions we can't evaluate
                ang = 3.141592653589793 / 5
            ops.append(["vignette", ang])
        else:
            unsupported.append(name)
    return ops, unsupported


def lut_for(L: Layout, chain: str) -> str | None:
    """The per-pixel part of a grade as a Hald CLUT PNG (cached by content); None when it does nothing."""
    pointwise, _, _ = split_grade(chain)
    if not pointwise or pointwise in ("null", "eq=contrast=1.0"):
        return None
    d = L.app_state / "luts"
    out = d / (hashlib.sha1((LUT_VERSION + pointwise).encode()).hexdigest()[:16] + ".png")
    if not out.exists():
        d.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp.png")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"haldclutsrc={HALD_LEVEL}",
                        "-vf", f"format=rgb24,{_AS_VIDEO},{pointwise},{_FROM_VIDEO}", "-frames:v", "1", str(tmp)],
                       check=True, capture_output=True)
        tmp.replace(out)
    return str(out)


def resolve_grade(grade: str | None, video: str | None, start: float, end: float) -> str:
    """A cut-list / style grade → an ffmpeg filter chain: a raw chain as is, a preset name (`localcut grade
    --list-presets`) as its chain, "auto" as a subtle per-shot correction measured on this range."""
    g = (grade or "").strip()
    if not g or g == "none":
        return ""
    if g == "auto":
        if not video:
            return ""
        from .grade import auto_grade_for_clip
        return auto_grade_for_clip(Path(video), start=start, duration=max(0.1, end - start))[0]
    if re.fullmatch(r"[A-Za-z0-9_\-]+", g):
        from .grade import PRESETS
        if g in PRESETS:
            return PRESETS[g]
    return g


def _window(edit: Path, folder) -> dict | None:
    import json
    if not folder:
        return None
    d = Path(folder) if Path(folder).is_absolute() else (edit / folder)
    try:
        rect = json.loads((d / "window.json").read_text())["rect"]
    except (OSError, ValueError, KeyError):
        return None
    return {"frame": str((d / "frame.png").resolve()), "rect": [float(v) for v in rect]}


def intro_for(L: Layout, cfg: dict) -> dict | None:
    """[output] cover_intro with a chosen cover → the film opens on it (drawn by the engine, so the preview shows it)."""
    from . import covers
    if not (cfg.get("output") or {}).get("cover_intro"):
        return None
    c = covers.chosen(L, cfg)
    return {"cover": str(c), "lead": covers.INTRO_HOLD, "fade": covers.INTRO_FADE} if c else None


def film_plan(L: Layout, edl: dict, size: tuple[int, int], fps: str = "30000/1001", music: bool = True,
              subtitles: bool = True, strict: bool = False, intro: dict | None = None) -> dict:
    """strict: raise when subtitles can't be drawn (renders); otherwise the film plays without them (the preview)."""
    from . import caption_images
    ranges, skipped, spans = [], set(), []

    def picture(r, out_t):
        sp = float(r.get("speed", 1.0))
        src = edl["sources"].get(r["source"])
        path = str(Path(src) if Path(src).is_absolute() else (L.edit / src).resolve()) if src else None
        grade = resolve_grade(r.get("grade") if "grade" in r else edl.get("grade", ""), path,
                              float(r["start"]), float(r["end"]))
        _, grain, _ = split_grade(grade)
        spatial, unsupported = spatial_ops(grade)
        skipped.update(unsupported)
        return {
            "path": path,
            "start": float(r["start"]), "end": float(r["end"]), "speed": sp,
            "hold": float(r.get("hold_end", 0.0)), "t": out_t,
            "fit": r.get("fit"), "zoom": r.get("zoom"), "window": _window(L.edit, r.get("window")),
            "mute": bool(r.get("mute")), "gain_db": float(r.get("gain_db", 0.0)),
            "quiet": bool(r.get("_quiet")), "lut": lut_for(L, grade), "grain": grain,
            "spatial": spatial,
        }

    for r in edl["ranges"]:
        sp = float(r.get("speed", 1.0))
        out_t = float(r["_t"])
        for s in r.get("subs", []):                        # speech → duck the music under it
            spans.append([round(out_t + (float(s[0]) - r["start"]) / sp, 3),
                          round(out_t + (float(s[1]) - r["start"]) / sp, 3)])
        shot = picture(r, out_t)
        if r.get("cutaways"):
            shot["cutaways"] = [picture({**c, "mute": True}, c["at"]) for c in r["cutaways"]]
        ranges.append(shot)
    overlays = []
    for o in edl.get("overlays", []):
        f = Path(o["file"])
        f = f if f.is_absolute() else (L.edit / f)
        frames = sorted(str(p) for p in f.glob("[0-9]*.png")) if f.is_dir() else ([str(f)] if f.exists() else [])
        overlays.append({"frames": frames, "start": float(o["start_in_output"]), "duration": float(o["duration"]),
                         "fps": float(o.get("fps", 30))})
    m = edl.get("music") if music else None
    mus = None
    if m and m.get("file"):
        mf = Path(m["file"])
        mus = {"path": str(mf if mf.is_absolute() else (L.edit / mf).resolve()),
               "start": float(m.get("start", 0.0) or 0.0), "gain_db": float(m.get("gain_db", -14.0)),
               "duck_db": float(m.get("duck_db", -26.0)), "quiet_db": float(m.get("quiet_db", -38.0)),
               "fade_in": float(m.get("fade_in", 0.3) or 0.0), "fade_out": float(m.get("fade_out", 3.0) or 0.0),
               "end_at": float(m["end_at"]) if m.get("end_at") else None,
               "quiet": [[float(v) for v in q[:3]] for q in (m.get("quiet") or []) if len(q) >= 2]}  # [t0, t1(, dB)]
    try:
        captions = caption_images.render(L, edl, size=(int(size[0]), int(size[1]))) if subtitles else []
    except Exception as e:                                     # noqa: BLE001 — e.g. ffmpeg without libass
        if strict:
            raise
        import sys
        print(f"captions: {e} — the film plays without subtitles (localcut doctor)", file=sys.stderr)
        captions = []
    return {
        "canvas": [int(size[0]), int(size[1])], "fps": str(fps), "total": float(edl["total_duration_s"]),
        "ranges": ranges, "overlays": overlays, "captions": captions,
        "music": mus, "speech": spans, "skipped_filters": sorted(skipped), "intro": intro,
    }
