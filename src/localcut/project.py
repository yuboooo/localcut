"""Projects: create (init) and the per-user project registry.

The registry (~/.config/localcut/projects.json) lists edit dirs the user has worked on, so the review app
can switch between them. It only stores paths — forgetting a project never deletes files.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from . import config as C
from .layout import DEFAULT_CUT, Layout, slug

REGISTRY = C.USER_DIR / "projects.json"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".m4v", ".avi", ".mts", ".mxf"}

PROJECT_TEMPLATE = """# localcut project config — see README "Configuration"
[project]
name = "{name}"            # ASCII name used in exported file names (exports/<name>-<cut>-v003.mp4)
style = "{style}"          # one or more styles joined with "+", e.g. "xiaohongshu-vlog+my-style"
videos_dir = ".."          # source footage, relative to this edit dir (never modified)

[output]
orientation = "landscape"  # landscape | portrait
resolution = 1080          # 1080 | 2160
fps = "30000/1001"
codec = "h264"             # h264 | hevc (10-bit)

[rules]
chronological = false
no_repeat_shots = true

[music]
file = ""                  # e.g. "music/track.mp3" (keep its license in music/LICENSE.md)

[credits]
# filmed_by = ["…"]
# edited_by = ["…"]
"""

CUT_TEMPLATE = """# localcut cut list — run `localcut plan --cut <name>` after editing. Field reference: README "Cut lists".
grade: base
segments: []
#  - src: "0042"            # file stem or shooting-counter suffix
#    in: 213.6
#    out: 215.3
#    type: dialogue         # dialogue | broll | fixed
#    label: "intro — greeting"
#    subs: [[214.0, 214.8, "大家好！", "Hi everyone!"]]
"""

NOTES_TEMPLATE = "# Project notes\n\n## Preferences\n<!-- one line per user preference for this film -->\n"


def count_videos(folder: Path) -> int:
    return sum(1 for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS)


def init_project(videos_dir: Path, style: str = "", verbose: bool = True) -> Path:
    """Create <videos_dir>/edit with starter files (never overwrites) and register it."""
    vd = videos_dir.resolve()
    if not vd.is_dir():
        raise ValueError(f"not a directory: {vd}")
    edit = vd / "edit"
    edit.mkdir(exist_ok=True)
    L = Layout(edit)
    legacy = (edit / "cut.yaml").exists() and not L.cuts.is_dir()
    L.ensure()
    for p, text in ((L.project_toml, PROJECT_TEMPLATE.format(style=style, name=slug(vd.name) or "my-film")),
                    (L.cut_file(DEFAULT_CUT), CUT_TEMPLATE), (L.project_md, NOTES_TEMPLATE)):
        if p.exists():
            if verbose:
                print(f"  exists, kept: {p}")
        elif p.parent == L.cuts and legacy:
            pass                                   # old layout: `localcut migrate` moves cut.yaml here
        else:
            p.write_text(text, encoding="utf-8")
            if verbose:
                print(f"  created: {p}")
    if legacy and verbose:
        print("  this project uses the old layout — run: localcut migrate")
    register(edit)
    return edit


# ---------------------------------------------------------------- registry


def _load() -> list[dict]:
    try:
        return json.loads(REGISTRY.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save(items: list[dict]) -> None:
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=REGISTRY.parent, prefix=".projects.")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)
    os.replace(tmp, REGISTRY)


def register(edit: Path) -> None:
    edit = edit.resolve()
    items = [p for p in _load() if p["edit_dir"] != str(edit)]
    items.insert(0, {"edit_dir": str(edit), "name": edit.parent.name,
                     "last_opened": time.strftime("%Y-%m-%dT%H:%M:%S")})
    _save(items)


def forget(edit_dir: str) -> None:
    _save([p for p in _load() if p["edit_dir"] != edit_dir])


def listing() -> list[dict]:
    out = []
    for p in _load():
        e = Path(p["edit_dir"])
        L = Layout(e)
        fb = L.feedback
        try:
            open_comments = sum(1 for x in json.loads(fb.read_text(encoding="utf-8")) if x.get("status") == "open")
        except (FileNotFoundError, json.JSONDecodeError):
            open_comments = 0
        out.append({**p, "exists": e.is_dir(), "has_edl": any(L.edl(c).exists() for c in L.cut_names()),
                    "transcribed": L.transcripts.is_dir(), "open_comments": open_comments,
                    "legacy_layout": (e / "cut.yaml").exists() or (e / "edl.json").exists()})
    return out


def is_registered(edit_dir: str) -> bool:
    return any(p["edit_dir"] == edit_dir for p in _load())
