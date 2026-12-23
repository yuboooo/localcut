"""localcut — local-first, conversation-driven video editing toolkit.

    localcut update [--status | --check [--json] | --install SHA | --rollback | --downgrade X.Y.Z]   manage source releases (DMG: use Software Update)
    localcut doctor                      check ffmpeg / models / fonts / GPU
    localcut init <videos_dir>           create <videos_dir>/edit (project.toml, project.md, cuts/main.yaml, README.md)
    localcut ingest [--edit-dir DIR]     transcribe + shots + sound maps + pack (cached)
    localcut transcribe <video>          one file (local Qwen3-ASR, zh/en/mixed)
    localcut scenes <video|dir>          shot detection + frames + contact sheets
    localcut pack                        transcripts → work/takes_packed.md
    localcut beats <music>               tempo / beats / bars / sections
    localcut plan [--cut C]              cuts/<C>.yaml → work/plans/<C>/edl.json   (C defaults to "main")
    localcut subs [--cut C]              plan → subtitles (.ass)
    localcut render --draft|--final [--cut C]
                                         → renders/<C>/<C>-v<NNN>-<draft|final>.mp4 (numbered, never overwritten);
                                           drawn by the film engine — the same frames the Mac app previews
    localcut verify [<render>]           self-check report + images (default: the newest render)
    localcut sheet [--cut C]             plan → cut sheet (markdown)
    localcut export fcpxml [--cut C]     plan → DaVinci Resolve / FCP timeline
    localcut status                      cuts, renders (current / outdated / verified / exported), comments, disk use
    localcut status --brief              a compact project map for the agent, including confirmed preferences
    localcut deliver [--cut C]           newest verified final (or --render NAME) → exports/<project>-<C>-v<NNN>.mp4 + .fcpxml
    localcut clean [--renders] [--yes]   free disk (regenerable clips, proxies, temp; superseded drafts)
    localcut cover <video> --at T ...    a cover option → covers/ (pick it in the app; deliver embeds it)
    localcut moments [--cut C | --audio]  find visual coverage gaps or inspect sound changes
    localcut evidence SOURCE --start T --end T   sample a source window as frames + WAV
    localcut insights list|inspect|put|search|remove   source observations with evidence and interpretation
    localcut story list|show|put|remove        named outlines, put accepts --cut C or --shared
    localcut taste active|list|propose|confirm|edit|reject|forget   review contextual preferences
    localcut feedback [--cut C]          recent review decisions and edit history (JSON)
    localcut feedback --history          version comparisons and decisions awaiting review
    localcut feedback --reviewed ID      acknowledge a reviewed history fingerprint
    localcut reflect --show              read current background analysis (optional, untrusted)
    localcut timeline <video> <t0> <t1>  filmstrip + waveform for a range
    localcut config show [--explain]     merged settings (and which layer set each one)
    localcut config paths                where defaults / user area / styles / project live
    localcut config init-user            create the user area (~/.config/localcut) with starter files
    localcut style list                  built-in and user styles
    localcut style new <name> [--from <reference videos…>]   create / learn a user style
    localcut grade <in> -o <out>         apply a grade to a clip
    localcut open [folder]               open the localcut Mac app on a project
    localcut app setup                   check local tools without downloading models
    localcut app serve                   the Mac app's backend (JSON lines; see app_api.py for every method)

Most commands take --edit-dir (default: current directory).
"""

from __future__ import annotations

import argparse
import os
import importlib
import warnings

warnings.filterwarnings("ignore", category=SyntaxWarning)   # jieba's legacy regex escapes
import subprocess
import sys
from pathlib import Path

from . import config as C
from .layout import DEFAULT_CUT, Layout, check_cut_name, find_edit_dir

PASSTHROUGH = {
    "transcribe": "transcribe", "scenes": "scenes", "pack": "pack", "beats": "beats",
    "plan": "planner", "verify": "verify", "sheet": "sheet", "cover": "cover",
    "timeline": "timeline_view", "grade": "grade", 
    "insights": "insights", "story": "story", "taste": "taste",
    "app": "app_api", "evidence": "evidence", "moments": "moments", "feedback": "feedback", "reflect": "reflection",
}


def _edit_dir_from(argv: list[str]) -> Path:
    if "--edit-dir" in argv:
        return Path(argv[argv.index("--edit-dir") + 1]).resolve()
    cwd = Path.cwd()
    if (cwd / "edit" / "project.toml").exists():
        return cwd / "edit"
    return find_edit_dir(cwd)            # also works from inside renders/, work/, …


def _module(name: str):
    return importlib.import_module(f"localcut.{name}")


# ---------------------------------------------------------------- doctor


def doctor(_argv: list[str]) -> None:
    cfg = C.load(None)
    C.activate_tools(cfg)
    ok = True

    def line(good: bool, msg: str):
        nonlocal ok
        ok &= good
        print(f"  [{'ok' if good else '!!'}] {msg}")

    print("localcut doctor")
    import platform
    mac = platform.mac_ver()[0]
    line(platform.machine() == "arm64", f"Apple Silicon ({platform.machine()})")
    line(bool(mac) and int(mac.split(".")[0]) >= 26, f"macOS 26 or later (this Mac: {mac or 'not macOS'})")
    fdir = C.ffmpeg_dir(cfg)
    line(bool(fdir), f"ffmpeg: {fdir or 'not found (brew install ffmpeg-full)'}")
    if fdir:
        filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        encs = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
        line(" subtitles " in filters and " ass " in filters, "libass (subtitles and titles)")
        line(" zscale " in filters, "zimg/zscale (HDR footage in contact sheets)")
        line("h264_videotoolbox" in encs and "hevc_videotoolbox" in encs, "VideoToolbox encoders (cover openings)")
    eng = C.engine_path(cfg)
    line(bool(eng), f"film engine: {eng}" if eng else
         "film engine not built — needs Xcode; run: app/build.sh --install "
         "(or: cd app && swift build -c release --product localcut-engine)")
    try:
        import mlx.core as mx
        line(True, f"MLX device: {mx.default_device()}")
    except Exception as e:
        line(False, f"MLX not importable: {e}")
    try:
        from huggingface_hub import try_to_load_from_cache
        for repo in (cfg["asr"]["model"], cfg["asr"]["aligner"]):
            hit = try_to_load_from_cache(repo, "config.json")
            if "--update" in _argv and not isinstance(hit, str):
                print(f"  [optional] {repo} will download on first use")
                continue
            line(isinstance(hit, str), f"model cached: {repo}" + ("" if isinstance(hit, str) else
                 " — downloads on first transcribe (or: hf download " + repo + ")"))
    except Exception as e:
        line(False, f"huggingface_hub: {e}")
    for mod in ("scenedetect", "cv2", "librosa", "jieba", "yaml"):
        try:
            importlib.import_module(mod)
            line(True, f"python: {mod}")
        except Exception as e:
            line(False, f"python: {mod} ({e})")
    for font in ("/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/Supplemental/Songti.ttc"):
        line(Path(font).exists(), f"font: {font}")
    print("  styles dirs:", ", ".join(str(p) for p in C.style_paths(cfg)))
    print("all good" if ok else "some checks failed (see !! lines)")
    sys.exit(0 if ok else 1)


# ---------------------------------------------------------------- init

def init(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="localcut init")
    ap.add_argument("videos_dir", type=Path)
    ap.add_argument("--style", default="")
    args = ap.parse_args(argv)
    from .project import init_project
    try:
        edit = init_project(args.videos_dir, args.style)
    except ValueError as e:
        sys.exit(str(e))
    print(f"project ready: {edit}  (Mac app: localcut open {edit})")


# ---------------------------------------------------------------- ingest


def ingest(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="localcut ingest", description="transcribe + shots + sound maps + pack (cached)")
    ap.add_argument("--edit-dir", type=Path, default=None)
    ap.add_argument("--skip-scenes", action="store_true")
    ap.add_argument("--skip-audio", action="store_true", help="skip optional sound maps, keeping speech transcription")
    args, rest = ap.parse_known_args(argv)
    edit = (args.edit_dir or _edit_dir_from(argv)).resolve()
    cfg = C.load(edit)
    vd = C.videos_dir(cfg, edit)
    from .app_api import preparation_lock
    with preparation_lock(Layout(edit)):
        from . import planner
        sources = planner.index_sources(vd)
        if len({v.stem.casefold() for v in sources}) != len(sources):
            ap.error("two clips share a base name; use distinct names in your working copy")
        _module("transcribe").configure(cfg["asr"])
        _module("transcribe_batch").main([str(vd), "--edit-dir", str(edit), *rest])
        if not args.skip_scenes:
            _module("scenes").main([str(vd), "--edit-dir", str(edit)])
        _module("pack").main(["--edit-dir", str(edit)])
        if not args.skip_audio:
            from . import moments
            for source in sources:
                _, warning = moments.prepare_audio(Layout(edit), source)
                if warning:
                    print(warning, file=sys.stderr)


# ---------------------------------------------------------------- render / subs / export


def _pop(argv: list[str], flag: str, default=None) -> tuple[str | None, list[str]]:
    if flag in argv:
        i = argv.index(flag)
        return argv[i + 1], argv[:i] + argv[i + 2:]
    return default, argv


def _strip_edit_dir(argv: list[str]) -> list[str]:
    _, argv = _pop(argv, "--edit-dir")
    return argv


def _plan_for(edit: Path, argv: list[str]) -> tuple[Path, str, list[str]]:
    """--cut NAME (default main) or --edl PATH → (edl path, cut name, remaining argv). Re-plans a stale cut."""
    L = Layout(edit)
    edl_arg, argv = _pop(argv, "--edl")
    cut, argv = _pop(argv, "--cut", DEFAULT_CUT)
    check_cut_name(cut)
    if edl_arg:
        p = Path(edl_arg)
        return (p if p.is_absolute() else edit / p), cut, argv
    edl, cut_file = L.edl(cut), L.cut_file(cut)
    if cut_file.exists() and (not edl.exists() or cut_file.stat().st_mtime > edl.stat().st_mtime):
        print(f"cut list {L.rel(cut_file)} changed — re-planning")
        _module("planner").main(["--edit-dir", str(edit), "--cut", cut])
    if not edl.exists():
        sys.exit(f"no plan for cut {cut!r} — write {L.rel(cut_file)} and run: localcut plan --cut {cut}")
    return edl, cut, argv


def render(argv: list[str]) -> None:
    if "-h" in argv or "--help" in argv:
        _module("render").main(["--help"]); return
    edit = _edit_dir_from(argv)
    L = Layout(edit)
    cfg = C.load(edit)
    rmod = _module("render")
    rmod.LOUDNORM_I = cfg["loudness"]["integrated_lufs"]
    rmod.LOUDNORM_TP = cfg["loudness"]["true_peak_db"]
    rmod.LOUDNORM_LRA = cfg["loudness"]["lra"]
    o = cfg["output"]
    argv = _strip_edit_dir([a for a in argv if a != "--final"])
    edl, cut, argv = _plan_for(edit, argv)
    draft = "--draft" in argv
    out = []
    if "-o" not in argv:
        target = L.new_render_path(cut, "draft" if draft else "final", nomusic="--no-music" in argv)
        out = ["-o", str(target)]
        print(f"render → {L.rel(target)}")
    extra = []
    if not draft:
        if "--res" not in argv:
            extra += ["--res", str(o["resolution"])]
        if "--codec" not in argv:
            extra += ["--codec", o["codec"]]
        if "--bitrate" not in argv and o.get("bitrate_mbps"):
            extra += ["--bitrate", str(o["bitrate_mbps"])]
    if "--fps" not in argv:
        fps = o["fps"]
        if draft and str(fps) in ("60000/1001", "60", "59.94"):
            fps = "30000/1001"
        extra += ["--fps", str(fps)]
    import json as _json
    ass = edit / _json.loads(edl.read_text()).get("subtitles", L.rel(L.subs(cut)))
    if not ass.exists() or ass.stat().st_mtime < edl.stat().st_mtime:
        _module("subtitles").main([str(edl)])
    rmod.main([str(edl), *out, *extra, *argv])


def subs(argv: list[str]) -> None:
    edit = _edit_dir_from(argv)
    edl, _, argv = _plan_for(edit, _strip_edit_dir(argv))
    _module("subtitles").main([str(edl), *argv])


def _fcpxml(edit: Path, edl: Path, out: Path, argv: list[str] | None = None) -> None:
    cfg = C.load(edit)
    argv = list(argv or [])
    extra = ["-o", str(out)]
    if "--fps" not in argv:
        extra += ["--fps", str(cfg["output"]["fps"])]
    if "--width" not in argv:
        short = int(cfg["output"]["resolution"])
        long_ = short * 16 // 9
        w, h = (long_, short) if cfg["output"]["orientation"] == "landscape" else (short, long_)
        extra += ["--width", str(w), "--height", str(h)]
    _module("export_fcpxml").main([str(edl), *extra, *argv])


def export(argv: list[str]) -> None:
    if not argv or argv[0] != "fcpxml":
        sys.exit("usage: localcut export fcpxml [--cut NAME | --render FILE] [-o out.fcpxml] [--name NAME]")
    argv = argv[1:]
    edit = _edit_dir_from(argv)
    L = Layout(edit)
    argv = _strip_edit_dir(argv)
    render_name, argv = _pop(argv, "--render")
    out_arg, argv = _pop(argv, "-o")
    if render_name:
        r = next((x for x in L.all_renders() if x.name == render_name), None)
        if r is None or not L.snapshot(r.path).exists():
            sys.exit(f"unknown render or no EDL snapshot: {render_name}")
        edl, stem = L.snapshot(r.path), r.path.stem
        out = Path(out_arg) if out_arg else L.meta_dir(r.path) / f"{stem}.fcpxml"
    else:
        edl, cut, argv = _plan_for(edit, argv)
        out = Path(out_arg) if out_arg else L.plan_dir(cut) / f"{L.project_name}-{cut}.fcpxml"
    _fcpxml(edit, edl, out, argv)


def open_app(argv: list[str]) -> None:
    """Open the Mac app on a project (default: the current one)."""
    target = Path(argv[0]).expanduser().resolve() if argv and not argv[0].startswith("-") else _edit_dir_from(argv)
    apps = (Path.home() / "Applications/localcut.app", C.REPO_ROOT / "app/build/localcut.app")
    if os.environ.get("LOCALCUT_PACKAGED") == "1":
        apps = (C.REPO_ROOT.parents[1],)
    for app in apps:
        if app.exists():
            subprocess.run(["open", str(app), "--args", str(target)], check=False)
            print(f"opening {target} in {app}")
            return
    sys.exit("the localcut Mac app is not built yet — run: app/build.sh --install")


def manage(cmd: str):
    def run(argv: list[str]) -> None:
        edit = _edit_dir_from(argv)
        _module("manage").main(cmd, argv, edit,
                               fcpxml_args=lambda snap, out: _fcpxml(Layout(edit).edit, snap, out))
    return run


def config_cmd(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="localcut config")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sh = sub.add_parser("show")
    sh.add_argument("--explain", action="store_true", help="show which layer set each value")
    sh.add_argument("--edit-dir", type=Path, default=None)
    sh.add_argument("--json", action="store_true", help="machine-readable (for a settings UI)")
    sub.add_parser("paths")
    sub.add_parser("init-user", help="create the user area with starter files (never overwrites)")
    args = ap.parse_args(argv)
    if args.cmd == "init-user":
        C.USER_STYLES.mkdir(parents=True, exist_ok=True)
        C.USER_REFERENCES.mkdir(parents=True, exist_ok=True)
        starters = {
            C.GLOBAL_CONFIG: "# localcut user config — standing settings for all your projects.\n"
                             "# Every key is optional; see README \"Configuration\". Examples:\n"
                             "# [rules]\n# chronological = true\n# [output]\n# resolution = 2160\n",
            C.USER_PREFERENCES: "# User preferences (cross-project)\n\n"
                                "Your editing taste in plain language. The agent reads this on start and adds to it\n"
                                "when you state a general preference. Project-specific notes go in <edit>/project.md.\n\n",
        }
        for path, text in starters.items():
            if path.exists():
                print(f"  exists, kept: {path}")
            else:
                path.write_text(text)
                print(f"  created: {path}")
        print(f"  user styles: {C.USER_STYLES}")
        return
    if args.cmd == "paths":
        print(f"  built-in styles : {C.BUILTIN_STYLES}")
        print(f"  user area       : {C.USER_DIR}")
        print(f"  user config     : {C.GLOBAL_CONFIG}")
        print(f"  user styles     : {C.USER_STYLES}")
        print(f"  user references : {C.USER_REFERENCES}")
        print(f"  user preferences: {C.USER_PREFERENCES}")
        return
    edit = args.edit_dir.resolve() if args.edit_dir else _edit_dir_from([])
    cfg = C.load(edit if (edit / "project.toml").exists() else None, explain=True)
    rows = C.explain(cfg)
    if args.json:
        import json
        print(json.dumps([{"key": k, "value": v, "layer": l} for k, v, l in rows], ensure_ascii=False, indent=1))
        return
    if cfg["_styles_loaded"]:
        print(f"  styles: {' + '.join(cfg['_styles_loaded'])}")
    for k, v, layer in rows:
        if k.startswith("grades.") and isinstance(v, str) and len(v) > 60:
            v = v[:57] + "..."
        print(f"  {k:32s} = {v!r:40}" + (f"  ← {layer}" if args.explain else ""))


def style_cmd(argv: list[str]) -> None:
    _module("styles").main(argv)


COMMANDS = {"update": lambda argv: _module("update").main(argv),
            "config": config_cmd, "style": style_cmd, "doctor": doctor, "init": init, "ingest": ingest,
            "render": render, "subs": subs, "export": export,
            "status": manage("status"), "deliver": manage("deliver"), "clean": manage("clean"),
            "open": open_app}


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] not in ("update", "doctor", "open", "-h", "--help", "help"):
        from .update import activity
        with activity():
            dispatch()
    else:
        dispatch()


def dispatch() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return
    cmd, argv = sys.argv[1], sys.argv[2:]
    if cmd in COMMANDS:
        if cmd not in ("update", "doctor", "init", "config", "style", "status", "clean", "open"):
            C.activate_tools(C.load(_edit_dir_from(argv)))
        COMMANDS[cmd](argv)
        return
    if cmd in PASSTHROUGH:
        edit = _edit_dir_from(argv)
        # A project cannot select the executable used by an unattended job.
        auto = cmd == "app" and "ingest" in argv and ("--auto" in argv or "--check" in argv)
        if cmd != "reflect":
            cfg = C.load(edit if not auto and (edit / "project.toml").exists() else None)
            C.activate_tools(cfg)
            if cmd == "transcribe":
                _module("transcribe").configure(cfg["asr"])
        if cmd in ("plan", "verify", "sheet", "cover", "pack", "evidence", "moments", "feedback", "reflect", "insights", "story", "taste") and "--edit-dir" not in argv:
            argv = [*argv, "--edit-dir", str(edit)]
        _module(PASSTHROUGH[cmd]).main(argv)
        return
    print(f"unknown command: {cmd}\n")
    print(__doc__)
    sys.exit(2)


if __name__ == "__main__":
    main()
