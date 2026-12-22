"""The edit-dir layout — the single place that knows where every project file lives.

    <footage>/edit/
    ├── README.md          what each folder is (written by `localcut init`)
    ├── project.toml       settings for this film                          ✎ you / the agent
    ├── project.md         notes and decisions for this film               ✎
    ├── cuts/<cut>.yaml    cut lists, one per version of the film (main, short, …)   ✎
    ├── music/             tracks + LICENSE.md                             ✎
    ├── covers/            cover images to choose from (the agent makes them; you pick one)   ✎
    ├── exports/           ★ deliverables only — what you publish / hand to Resolve
    ├── renders/<cut>/     every render, numbered, never overwritten: <cut>-v003-draft.mp4
    │   └── .meta/<render>/   its EDL snapshot, verify report + images, cut sheet
    └── work/              analysis and local state: transcripts, shots, plans, temp;
                           work/overlays/<name>/ graphics (PNG frames), work/animations/slot_<id>/ animation
                           projects, work/app/ the Mac app's state (context, accepted cuts, prep-queue.json, reflection.json)
                           (`localcut clean` removes the heavy, cheap-to-rebuild parts)

Rule of thumb: you edit the top level, you publish from exports/, you compare in renders/, and you never need to
look inside work/.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CUT = "main"
MODES = ("draft", "final")
RENDER_RE = re.compile(r"^(?P<cut>[A-Za-z0-9][A-Za-z0-9_-]*?)-v(?P<v>\d{3,})-(?P<mode>draft|final)(?P<nomusic>-nomusic)?$")
CUT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

README = """# What is in this folder

This is a localcut project. Your footage (the folder above) is never modified; everything is written here.

| Path | What it is | Who touches it |
|---|---|---|
| `project.toml` | Settings for this film (format, music, style, rules) | you / the agent |
| `project.md` | Notes and decisions for this film | you / the agent |
| `cuts/<cut>.yaml` | Cut lists — one per version of the film (`main`, `short`, …) | the agent (you may edit) |
| `music/` | Music tracks and `LICENSE.md` | you / the agent |
| `covers/` | Cover images to choose from; the chosen one is set in `project.toml` (`[output] cover`) | the agent / you |
| **`exports/`** | **Finished deliverables only** — approved masters, Resolve timelines, covers | `localcut deliver` |
| `renders/<cut>/` | Every render, numbered and never overwritten: `<cut>-v003-draft.mp4` | `localcut render` |
| `renders/<cut>/.meta/` | Per render: the exact cut it was made from, the self-check report, the cut sheet | automatic |
| `work/` | Transcripts, shot detection, plans, temp files — `work/evidence/` contains disposable media extracts. `work/app/` includes the preparation queue, review notes, feedback, observations, story outlines and preferences (keep this state) | automatic |

- Looking for the finished video? → `exports/`.
- Comparing versions? → `renders/<cut>/` (higher number = newer; `localcut status` shows which are outdated).
- Running out of disk? → `localcut clean` (removes the cheap-to-rebuild parts of `work/`).
- Editing? → open this folder in the localcut Mac app (`localcut open`), or ask your agent (Claude Code / Codex).
"""


@dataclass(frozen=True)
class Render:
    path: Path
    cut: str
    version: int
    mode: str
    nomusic: bool

    @property
    def name(self) -> str:
        return self.path.name


def parse_render(path: Path) -> Render | None:
    m = RENDER_RE.match(path.stem)
    if not m or path.suffix.lower() not in (".mp4", ".mov"):
        return None
    return Render(path, m["cut"], int(m["v"]), m["mode"], bool(m["nomusic"]))


def slug(text: str) -> str:
    """ASCII file-name slug: lowercase letters, digits, '.' and '-' only."""
    return re.sub(r"-{2,}", "-", re.sub(r"[^A-Za-z0-9.-]+", "-", text)).strip("-.").lower()


def find_edit_dir(start: Path) -> Path:
    """The edit dir that contains `start` (walks up to the folder holding project.toml)."""
    p = start.resolve()
    for d in (p, *p.parents):
        if (d / "project.toml").is_file():
            return d
    return p if p.is_dir() else p.parent


def check_cut_name(name: str) -> str:
    if not CUT_NAME_RE.match(name):
        raise SystemExit(f"bad cut name {name!r}: use letters, digits, '-' or '_' (e.g. main, short, long)")
    return name


def folder_title(raw: str) -> str:
    """Human-readable fallback only. Explicit project titles are never reformatted."""
    if "-" not in raw and "_" not in raw:
        return raw
    text = re.sub(r"^\d{4}[-_]\d{2}[-_](?:\d{2}[-_])?", "", raw)
    return " ".join(w[:1].upper() + w[1:] for w in re.split("[-_]+", text) if w) or raw


class Layout:
    def __init__(self, edit: Path):
        self.edit = Path(edit).resolve()

    @property
    def display_name(self) -> str:
        """User-facing project identity, independent of exports, versions and film content."""
        import tomllib
        try:
            title = tomllib.loads(self.project_toml.read_text(encoding="utf-8")).get("project", {}).get("display_name")
            if isinstance(title, str) and title.strip():
                return title.strip()
        except (OSError, ValueError):
            pass
        return folder_title(self.edit.parent.name)

    @property
    def project_name(self) -> str:
        """ASCII name used in generated file names: [project] name in project.toml, else the footage folder's
        name reduced to ASCII, else "project". Generated names are always English/ASCII; content may be any language."""
        name = ""
        try:
            import tomllib
            name = str(tomllib.loads(self.project_toml.read_text(encoding="utf-8")).get("project", {}).get("name", ""))
        except (FileNotFoundError, ValueError):
            pass
        return slug(name) or slug(self.edit.parent.name) or "project"

    # ---- inputs (edited by people / the agent)
    @property
    def project_toml(self) -> Path:
        return self.edit / "project.toml"

    @property
    def project_md(self) -> Path:
        return self.edit / "project.md"

    @property
    def readme(self) -> Path:
        return self.edit / "README.md"

    @property
    def cuts(self) -> Path:
        return self.edit / "cuts"

    def cut_file(self, cut: str = DEFAULT_CUT) -> Path:
        return self.cuts / f"{check_cut_name(cut)}.yaml"

    def cut_names(self) -> list[str]:
        if not self.cuts.is_dir():
            return []
        names = sorted(p.stem for p in self.cuts.glob("*.yaml") if CUT_NAME_RE.match(p.stem))
        return sorted(names, key=lambda n: n != DEFAULT_CUT)

    @property
    def music(self) -> Path:
        return self.edit / "music"

    # ---- outputs
    @property
    def covers(self) -> Path:
        """Cover images to choose from (made by the agent or by you): PNG / JPG, any size."""
        return self.edit / "covers"

    @property
    def exports(self) -> Path:
        return self.edit / "exports"

    @property
    def renders(self) -> Path:
        return self.edit / "renders"

    def render_dir(self, cut: str) -> Path:
        return self.renders / check_cut_name(cut)

    def meta_dir(self, render: Path) -> Path:
        """Sidecar folder for one render: renders/<cut>/.meta/<render stem>/."""
        return render.parent / ".meta" / render.stem

    def snapshot(self, render: Path) -> Path:
        return self.meta_dir(render) / "edl.json"

    def verify_dir(self, render: Path) -> Path:
        return self.meta_dir(render) / "verify"

    def all_renders(self) -> list[Render]:
        out = []
        if self.renders.is_dir():
            for p in sorted(self.renders.glob("*/*")):
                r = parse_render(p) if p.is_file() else None
                if r is not None and r.cut == p.parent.name:
                    out.append(r)
        return sorted(out, key=lambda r: (r.cut, r.version, r.nomusic))

    def delivered_videos(self, cut: str) -> list[tuple[Path, int, bool]]:
        """Read finished videos even after a project rename or removal of a render."""
        cuts = sorted(set(self.cut_names()) | {cut}, key=len, reverse=True)
        prefix = self.project_name + "-"
        videos = []
        for path in self.exports.glob("*.mp4"):
            match = re.fullmatch(r"(.+)-v(\d{3,})(-nomusic)?", path.stem)
            if not match or not path.is_file():
                continue
            stem = match[1]
            owner = stem[len(prefix):] if stem.startswith(prefix) else None
            if owner not in cuts:
                owner = next((c for c in cuts if stem.endswith("-" + c)), None)
            if owner == cut:
                videos.append((path, int(match[2]), bool(match[3])))
        return videos

    def next_version(self, cut: str) -> int:
        vs = [r.version for r in self.all_renders() if r.cut == cut]
        vs.extend(v for _, v, _ in self.delivered_videos(cut))
        return max(vs, default=0) + 1

    def new_render_path(self, cut: str, mode: str, nomusic: bool = False) -> Path:
        assert mode in MODES
        v = self.next_version(cut)
        return self.render_dir(cut) / f"{cut}-v{v:03d}-{mode}{'-nomusic' if nomusic else ''}.mp4"

    # ---- derived / regenerable
    @property
    def work(self) -> Path:
        return self.edit / "work"

    @property
    def analysis_root(self) -> Path:
        """Base dir for transcripts/, scenes/, proxies/ (the analysis modules append those names)."""
        return self.work

    @property
    def transcripts(self) -> Path:
        return self.work / "transcripts"

    @property
    def scenes(self) -> Path:
        return self.work / "scenes"

    @property
    def proxies(self) -> Path:
        return self.work / "proxies"

    @property
    def takes_packed(self) -> Path:
        return self.work / "takes_packed.md"

    @property
    def scenes_packed(self) -> Path:
        return self.work / "scenes_packed.md"

    @property
    def beats(self) -> Path:
        return self.work / "beats"

    def beats_json(self, music_file: str | Path) -> Path:
        return self.beats / f"{Path(music_file).stem}_beats.json"

    def plan_dir(self, cut: str = DEFAULT_CUT) -> Path:
        return self.work / "plans" / check_cut_name(cut)

    def edl(self, cut: str = DEFAULT_CUT) -> Path:
        return self.plan_dir(cut) / "edl.json"

    def subs(self, cut: str = DEFAULT_CUT) -> Path:
        return self.plan_dir(cut) / "subs.ass"


    @property
    def tmp(self) -> Path:
        return self.work / "tmp"

    @property
    def evidence(self) -> Path:
        return self.work / "evidence"

    @property
    def sound_maps(self) -> Path:
        return self.work / "sound_maps"

    @property
    def insights_db(self) -> Path:
        return self.app_state / "insights.sqlite3"

    @property
    def stories(self) -> Path:
        return self.app_state / "stories"

    @property
    def taste_db(self) -> Path:
        return self.app_state / "taste.sqlite3"

    @property
    def feedback_db(self) -> Path:
        return self.app_state / "feedback.sqlite3"

    @property
    def app_state(self) -> Path:
        """The Mac app's state: context.json, accepted-<cut>.json, prep.json, waveforms/, drawings/ …"""
        return self.work / "app"

    @property
    def overlays(self) -> Path:
        """Graphics attached to segments (cut-list `overlays`): one folder of PNG frames per graphic."""
        return self.work / "overlays"

    # heavy and cheap to rebuild → removed by `localcut clean`
    def cleanable(self) -> list[Path]:
        return [self.work / "clips", self.tmp, self.proxies, self.evidence, self.sound_maps]   # work/clips/: segments from renders before 0.5

    def rel(self, p: Path) -> str:
        try:
            return p.resolve().relative_to(self.edit).as_posix()
        except ValueError:
            return str(p)

    def ensure(self) -> None:
        for d in (self.cuts, self.music, self.covers, self.exports, self.renders, self.work):
            d.mkdir(parents=True, exist_ok=True)
        if not self.readme.exists():
            self.readme.write_text(README, encoding="utf-8")
