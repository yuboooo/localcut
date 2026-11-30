"""localcut — local-first, conversation-driven video editing toolkit.

    localcut doctor                      check ffmpeg / models / fonts / GPU
    localcut init <videos_dir>           create <videos_dir>/edit with project.toml + cut.yaml
    localcut ingest [--edit-dir DIR]     transcribe + shots + pack (cached)
    localcut transcribe <video>          one file (local Qwen3-ASR, zh/en/mixed)
    localcut scenes <video|dir>          shot detection + frames + contact sheets
    localcut pack                        transcripts → takes_packed.md
    localcut beats <music>               tempo / beats / bars / sections
    localcut plan                        cut.yaml → edl.json
    localcut subs                        edl.json → master.ass
    localcut render --draft|--final      edl.json → video (settings from project.toml)
    localcut verify <render>             self-check report + images
    localcut sheet                       edl.json → cut_sheet.md
    localcut export fcpxml               edl.json → DaVinci Resolve / FCP timeline
    localcut cover <video> --at T ...    3:4 cover image
    localcut timeline <video> <t0> <t1>  filmstrip + waveform for a range
    localcut config show [--explain]     merged settings (and which layer set each one)
    localcut config paths                where defaults / user area / styles / project live
    localcut config init-user            create the user area (~/.config/localcut) with starter files
    localcut style list                  built-in and user styles
    localcut style new <name> [--from <reference videos…>]   create / learn a user style
    localcut grade <in> -o <out>         apply a grade to a clip
    localcut review                      local review app (loopback only): player + cut sheet + comments + approvals
    localcut feedback [--done ID…]       read / resolve comments and approvals left in the review app

Most commands take --edit-dir (default: current directory).
"""

from __future__ import annotations

import argparse
import importlib
import warnings

warnings.filterwarnings("ignore", category=SyntaxWarning)   # jieba's legacy regex escapes
import shutil
import subprocess
import sys
from pathlib import Path

from . import config as C

PASSTHROUGH = {
    "transcribe": "transcribe", "scenes": "scenes", "pack": "pack", "beats": "beats",
    "plan": "planner", "verify": "verify", "sheet": "sheet", "cover": "cover",
    "timeline": "timeline_view", "grade": "grade", "review": "review.server", "feedback": "feedback",
}


def _edit_dir_from(argv: list[str]) -> Path:
    if "--edit-dir" in argv:
        return Path(argv[argv.index("--edit-dir") + 1]).resolve()
    cwd = Path.cwd()
    if (cwd / "project.toml").exists():
        return cwd
    if (cwd / "edit" / "project.toml").exists():
        return cwd / "edit"
    return cwd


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
    fdir = C.ffmpeg_dir(cfg)
    line(bool(fdir), f"ffmpeg: {fdir or 'not found (brew install ffmpeg-full)'}")
    if fdir:
        filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        encs = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
        line(" subtitles " in filters and " ass " in filters, "libass (burned subtitles)")
        line(" zscale " in filters, "zimg/zscale (HDR → SDR tone mapping)")
        line("h264_videotoolbox" in encs, "VideoToolbox H.264 encoder")
        line("hevc_videotoolbox" in encs, "VideoToolbox HEVC encoder (4K / 10-bit masters)")
    try:
        import mlx.core as mx
        line(True, f"MLX device: {mx.default_device()}")
    except Exception as e:
        line(False, f"MLX not importable: {e}")
    try:
        from huggingface_hub import try_to_load_from_cache
        for repo in (cfg["asr"]["model"], cfg["asr"]["aligner"]):
            hit = try_to_load_from_cache(repo, "config.json")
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
    print(f"project registered: {edit}  (open it with: localcut review)")


# ---------------------------------------------------------------- ingest


def ingest(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="localcut ingest", description="transcribe + shots + pack (all cached)")
    ap.add_argument("--edit-dir", type=Path, default=None)
    ap.add_argument("--skip-scenes", action="store_true")
    args, rest = ap.parse_known_args(argv)
    edit = (args.edit_dir or _edit_dir_from(argv)).resolve()
    cfg = C.load(edit)
    vd = C.videos_dir(cfg, edit)
    _module("transcribe").configure(cfg["asr"])
    _module("transcribe_batch").main([str(vd), "--edit-dir", str(edit), *rest])
    if not args.skip_scenes:
        _module("scenes").main([str(vd), "--edit-dir", str(edit)])
    _module("pack").main(["--edit-dir", str(edit)])


# ---------------------------------------------------------------- render / subs / export


def _pop_edl(argv: list[str], edit: Path) -> tuple[Path, str, list[str]]:
    """--edl edl_long.json → (path, version suffix "_long", remaining argv)."""
    if "--edl" in argv:
        i = argv.index("--edl")
        p = Path(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
        p = p if p.is_absolute() else edit / p
    else:
        p = edit / "edl.json"
    suffix = p.stem[3:] if p.stem.startswith("edl") else f"_{p.stem}"
    return p, suffix, argv


def render(argv: list[str]) -> None:
    edit = _edit_dir_from(argv)
    cfg = C.load(edit)
    rmod = _module("render")
    rmod.LOUDNORM_I = cfg["loudness"]["integrated_lufs"]
    rmod.LOUDNORM_TP = cfg["loudness"]["true_peak_db"]
    rmod.LOUDNORM_LRA = cfg["loudness"]["lra"]
    o = cfg["output"]
    argv = [a for a in argv if a != "--final"]
    if "--edit-dir" in argv:
        i = argv.index("--edit-dir")
        argv = argv[:i] + argv[i + 2:]
    edl, suffix, argv = _pop_edl(argv, edit)
    draft = "--draft" in argv
    out = ["-o", str(edit / (f"draft{suffix}.mp4" if draft else f"final{suffix}.mp4"))] if "-o" not in argv else []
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
    ass = edit / _json.loads(edl.read_text()).get("subtitles", "master.ass")
    if not ass.exists() or ass.stat().st_mtime < edl.stat().st_mtime:
        _module("subtitles").main([str(edl)])
    rmod.main([str(edl), *out, *extra, *argv])


def subs(argv: list[str]) -> None:
    edit = _edit_dir_from(argv)
    argv = [a for a in argv if a != "--edit-dir" and Path(a).resolve() != edit]
    edl, _, argv = _pop_edl(argv, edit)
    _module("subtitles").main([str(edl), *argv])


def export(argv: list[str]) -> None:
    if not argv or argv[0] != "fcpxml":
        sys.exit("usage: localcut export fcpxml [--edit-dir DIR] [-o out.fcpxml] [--name NAME]")
    argv = argv[1:]
    edit = _edit_dir_from(argv)
    cfg = C.load(edit)
    argv = [a for a in argv if a != "--edit-dir" and Path(a).resolve() != edit]
    edl, suffix, argv = _pop_edl(argv, edit)
    extra = []
    if "-o" not in argv:
        extra += ["-o", str(edit / f"final{suffix}.fcpxml")]
    if "--fps" not in argv:
        extra += ["--fps", str(cfg["output"]["fps"])]
    if "--width" not in argv:
        short = int(cfg["output"]["resolution"])
        long_ = short * 16 // 9
        w, h = (long_, short) if cfg["output"]["orientation"] == "landscape" else (short, long_)
        extra += ["--width", str(w), "--height", str(h)]
    _module("export_fcpxml").main([str(edl), *extra, *argv])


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


COMMANDS = {"config": config_cmd, "style": style_cmd, "doctor": doctor, "init": init, "ingest": ingest, "render": render, "subs": subs, "export": export}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return
    cmd, argv = sys.argv[1], sys.argv[2:]
    if cmd in COMMANDS:
        if cmd not in ("doctor", "init", "config", "style"):
            C.activate_tools(C.load(_edit_dir_from(argv)))
        COMMANDS[cmd](argv)
        return
    if cmd in PASSTHROUGH:
        edit = _edit_dir_from(argv)
        cfg = C.load(edit if (edit / "project.toml").exists() else None)
        C.activate_tools(cfg)
        if cmd == "transcribe":
            _module("transcribe").configure(cfg["asr"])
        if cmd in ("plan", "verify", "sheet", "cover", "pack", "feedback") and "--edit-dir" not in argv:
            argv = [*argv, "--edit-dir", str(edit)]
        _module(PASSTHROUGH[cmd]).main(argv)
        return
    print(f"unknown command: {cmd}\n")
    print(__doc__)
    sys.exit(2)


if __name__ == "__main__":
    main()
