"""Centralised configuration.

Three layers, later ones win:

1. Built-in defaults (DEFAULTS below)
2. Global user config      ~/.config/localcut/config.toml
3. Style preset            <styles dir>/<name>.toml   (selected by project.style)
4. Project config          <edit dir>/project.toml

`load(edit_dir)` returns one merged dict. Every tool reads its settings from
here instead of hard-coding paths, models, encoders or fonts.
"""

from __future__ import annotations

import copy
import os
import shutil
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# LOCALCUT_REPO: how to refer to the repository (e.g. a symlink path) — the same files, a different name shown
# to agents and in messages; defaults to the real location.
BUILTIN_STYLES = Path(os.environ.get("LOCALCUT_REPO") or REPO_ROOT) / "styles"
# The user area: everything personal lives here, never in the repository.
USER_DIR = Path(os.environ.get("LOCALCUT_HOME", Path.home() / ".config" / "localcut"))
GLOBAL_CONFIG = USER_DIR / "config.toml"
USER_STYLES = USER_DIR / "styles"            # the user's own styles (e.g. learned from reference creators)
USER_REFERENCES = USER_DIR / "references"    # analyses of reference videos
USER_PREFERENCES = USER_DIR / "preferences.md"

DEFAULTS: dict = {
    "tools": {
        # "auto" uses bundled tools in the Mac package, Homebrew then PATH in source installs
        "ffmpeg_dir": "auto",
        # the film engine (Swift, AVFoundation + Core Image; macOS 26) that draws the Mac app's preview and renders.
        # "auto": the app bundle's copy, then the repo build (app/.build/release), then PATH
        "engine": "auto",
    },
    "asr": {
        "model": "Qwen/Qwen3-ASR-1.7B",
        "aligner": "Qwen/Qwen3-ForcedAligner-0.6B",
        "dtype": "float16",
        "language": "auto",          # auto-detect per utterance; or "zh", "en", ...
        "piece_max_s": 28.0,         # per ASR call (aligner hard limit is 300 s)
        "min_silence_s": 0.45,       # pauses this long split pieces (needed for mixed zh/en)
    },
    "styles": {
        # searched in order: user styles shadow built-in ones of the same name
        "dirs": [str(USER_STYLES), str(BUILTIN_STYLES)],
    },
    # ---- project-level (usually set in project.toml / style toml) ----
    "project": {
        "display_name": "",          # user-owned project title, defaults to the folder label
        "name": "",                  # ASCII name for exported files (default: the footage folder name)
        "style": "",
        "videos_dir": "..",          # relative to the edit dir
    },
    "output": {
        "orientation": "landscape",  # landscape | portrait
        "resolution": 1080,          # 1080 | 2160 (short side)
        "fps": "30000/1001",
        "codec": "h264",             # h264 | hevc (HEVC Main10, 10-bit)
        "bitrate_mbps": 0,           # 0 = auto (≈30 Mbps at 1080p, 100 Mbps at 4K for hevc)
        "cover": "",                 # cover image (e.g. "covers/cover-1.png"): embedded in the exported video
        "cover_intro": False,        # also open the film on it (0.5 s, then a 0.3 s dissolve) — for apps that
                                     # thumbnail the first frame instead of reading the embedded cover (chat apps)
    },
    "rules": {
        "chronological": False,      # warn if segments are not in shooting order
        "no_repeat_shots": True,     # error if two segments overlap in the same source
    },
    "grades": {},                    # name -> ffmpeg filter (style presets)
    "subtitles": {"styles": {}},     # ASS style overrides by name
    "music": {
        "file": "",
        "start": "first_downbeat",   # seconds into the song, or "first_downbeat"
        "bpm": 0,                    # measured tempo: overrides the detected beat grid when set (with first_downbeat)
        "first_downbeat": 0,         # seconds into the song of a real bar start (used with bpm)
        "downbeat_shift": 0,         # beats to move the detected bar start by (0–3), when the bars sound off by N beats
        "bed_db": -14.0,
        "duck_db": -26.0,
        "attack": 0.25,
        "release": 0.7,
        "fade_in": 0.3,
        "fade_out": 4.0,
        "quiet_db": -38.0,           # level for segments marked quiet_music
    },
    "loudness": {"integrated_lufs": -14.0, "true_peak_db": -1.0, "lra": 11.0},
    "credits": {},
}


def _merge(base: dict, over: dict, prov: dict | None = None, layer: str = "", prefix: str = "") -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v, prov, layer, key + ".")
        else:
            out[k] = copy.deepcopy(v)
            if prov is not None:
                prov[key] = layer
    return out


def _leaves(d: dict, prefix: str = ""):
    for k, v in d.items():
        if isinstance(v, dict) and v:
            yield from _leaves(v, f"{prefix}{k}.")
        else:
            yield f"{prefix}{k}", v


def _read(path: Path) -> dict:
    if path.exists():
        with open(path, "rb") as f:
            return tomllib.load(f)
    return {}


def style_paths(cfg: dict) -> list[Path]:
    return [Path(d).expanduser() for d in cfg["styles"]["dirs"]]


def find_style(cfg: dict, name: str) -> Path | None:
    for d in style_paths(cfg):
        p = d / f"{name}.toml"
        if p.exists():
            return p
    return None


def load(edit_dir: Path | None = None, explain: bool = False) -> dict:
    """Merge: defaults → styles (built-in or user) → user config → project.

    The user config sits ABOVE styles on purpose: a user's standing preferences
    (e.g. rules.chronological) beat a style's suggestions; a project beats both.
    With explain=True, cfg["_provenance"] maps every key to the layer that set it.
    """
    prov: dict = {k: "default" for k, _ in _leaves(DEFAULTS)}
    user = _read(GLOBAL_CONFIG)
    proj = _read(edit_dir / "project.toml") if edit_dir else {}
    base = _merge(DEFAULTS, {"styles": user.get("styles", {})})   # style search dirs may be user-set
    style_names = [s for s in str(proj.get("project", {}).get("style", "")).split("+") if s]
    cfg = copy.deepcopy(DEFAULTS)
    for name in style_names:
        sp = find_style(base, name)
        if sp is None:
            raise SystemExit(f"style '{name}' not found in {[str(p) for p in style_paths(base)]}")
        where = "user style" if USER_STYLES in sp.parents else "built-in style"
        cfg = _merge(cfg, _read(sp), prov, f"{where} {name}")
    cfg = _merge(cfg, user, prov, f"user config {GLOBAL_CONFIG}")
    cfg = _merge(cfg, proj, prov, "project.toml")
    cfg["_edit_dir"] = str(edit_dir) if edit_dir else ""
    cfg["_styles_loaded"] = style_names
    if explain:
        cfg["_provenance"] = prov
    return cfg


def explain(cfg: dict) -> list[tuple[str, object, str]]:
    """[(key, value, layer)] for every leaf setting — what a settings UI would show."""
    prov = cfg.get("_provenance", {})
    clean = {k: v for k, v in cfg.items() if not k.startswith("_")}

    def layer(key: str) -> str:
        # a whole sub-table may have been set at once: use the longest recorded prefix
        parts = key.split(".")
        for n in range(len(parts), 0, -1):
            hit = prov.get(".".join(parts[:n]))
            if hit:
                return hit
        return "default"
    return [(k, v, layer(k)) for k, v in _leaves(clean)]


def list_styles(cfg: dict) -> list[tuple[str, str, Path]]:
    seen, out = set(), []
    for d in style_paths(cfg):
        if not d.exists():
            continue
        for p in sorted(d.glob("*.toml")):
            if p.stem.startswith("_") or p.stem in seen:
                continue
            seen.add(p.stem)
            out.append((p.stem, "user" if d == USER_STYLES else "built-in", p))
    return out


def ffmpeg_dir(cfg: dict) -> str | None:
    d = cfg["tools"]["ffmpeg_dir"]
    if d and d != "auto":
        return str(Path(d).expanduser())
    if os.environ.get("LOCALCUT_PACKAGED") == "1":
        folder = REPO_ROOT.parent / "MacOS"
        if all((folder / tool).is_file() and os.access(folder / tool, os.X_OK)
               for tool in ("ffmpeg", "ffprobe")):
            return str(folder)
        return None
    for cand in ("/opt/homebrew/opt/ffmpeg-full/bin", "/usr/local/opt/ffmpeg-full/bin"):
        if Path(cand, "ffmpeg").exists():
            return cand
    found = shutil.which("ffmpeg")
    return str(Path(found).parent) if found else None


def engine_path(cfg: dict) -> str | None:
    """The localcut-engine binary, or None when it isn't built (macOS 26 + Swift)."""
    e = (cfg.get("tools") or {}).get("engine", "auto")
    if e and e != "auto":
        p = Path(e).expanduser()
        return str(p) if p.exists() else None
    for cand in (os.environ.get("LOCALCUT_ENGINE"),
                 str(Path.home() / "Applications/localcut.app/Contents/MacOS/localcut-engine"),
                 "/Applications/localcut.app/Contents/MacOS/localcut-engine",
                 str(REPO_ROOT / "app/.build/release/localcut-engine")):
        if cand and Path(cand).exists():
            return cand
    return shutil.which("localcut-engine")


def activate_tools(cfg: dict) -> None:
    """Put the configured ffmpeg first on PATH for every subprocess call."""
    d = ffmpeg_dir(cfg)
    if d:
        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def videos_dir(cfg: dict, edit_dir: Path) -> Path:
    return (edit_dir / cfg["project"]["videos_dir"]).resolve()
