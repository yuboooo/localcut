"""Locate evidence without assigning editorial value.

Default: inspect cached representative frames against cut-list source spans.
--audio: scan the first audio stream and surface changes for closer inspection.
Times are source seconds. Neither command edits a cut or requires a model.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np
import yaml

from . import config, planner
from .layout import DEFAULT_CUT, Layout

STEP = 0.25


def _sample_times(layout: Layout, source: Path) -> list[float]:
    # Scene JSON may contain absolute paths from an old volume. Use only local basenames.
    folder = layout.scenes / source.stem
    path = layout.scenes / (source.stem + ".json")
    if not path.is_file():
        return []
    data = json.loads(path.read_text())
    return sorted(float(t) for shot in data["shots"]
                  for t, f in zip(shot.get("frame_times", []), shot.get("frames", []))
                  if (folder / Path(f).name).is_file())


def coverage(layout: Layout, sources: list[Path], cut: str) -> dict:
    segments = (yaml.safe_load(layout.cut_file(cut).read_text()) or {}).get("segments", [])
    samples = {}
    gaps = []
    for i, segment in enumerate(segments, 1):
        source = planner.resolve_source(sources, segment["src"])
        if source not in samples:
            samples[source] = _sample_times(layout, source)
        start, end = float(segment["in"]), float(segment["out"])
        if not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end:
            raise ValueError(f"invalid source range in segment {i}")
        times = samples[source]
        if not any(start <= t < end for t in times):
            gaps.append(dict(segment=i, source=str(source), start=start, end=end,
                             nearest_sample=min(times, key=lambda t: abs(t - (start + end) / 2), default=None)))
    return dict(cut=cut, segments=len(segments), sampled=len(segments) - len(gaps), gaps=gaps)


def _levels(source: Path) -> list[float] | None:
    """Quarter-second mono RMS in dBFS, aligned to the media origin. No PCM retained."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams",
                            "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", str(source)],
                           capture_output=True, check=True, timeout=30)
    if not probe.stdout.strip():
        return None
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-i", str(source),
           "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", "8000",
           "-f", "f32le", "pipe:1"]
    levels = []
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        assert proc.stdout
        while block := proc.stdout.read(int(STEP * 8000 * 4)):
            samples = np.frombuffer(block, dtype="<f4")
            power = float(np.mean(samples ** 2))
            levels.append(round(10 * math.log10(max(1e-12, power)), 1))
        if proc.wait():
            raise ValueError(f"audio decode failed for {source.name}")
    return levels


def sound_map(layout: Layout, source: Path) -> list[float] | None:
    return _sound_map(layout, source)[0]


def _sound_map(layout: Layout, source: Path) -> tuple[list[float] | None, bool]:
    root = layout.sound_maps
    if root.resolve() != root:
        raise ValueError("refusing a symlinked sound map directory")
    path = root / (source.name + ".json")
    stat = source.stat()
    key = [1, str(source), stat.st_size, stat.st_mtime_ns, STEP]
    if path.is_file() and not path.is_symlink():
        try:
            cached = json.loads(path.read_text())
            if cached["key"] == key:
                levels = cached["dbfs"]
                if levels is None or (isinstance(levels, list) and all(
                        type(v) in (int, float) and math.isfinite(v) for v in levels)):
                    return levels, True
        except (ValueError, KeyError, TypeError):
            pass
    levels = _levels(source)
    current = source.stat()
    if (current.st_size, current.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
        raise ValueError("source changed during sound scan")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as folder:
        tmp = Path(folder) / "levels.json"
        tmp.write_text(json.dumps(dict(key=key, step=STEP, dbfs=levels), allow_nan=False))
        os.replace(tmp, path)
    return levels, False


def prepare_audio(layout: Layout, source: Path) -> tuple[bool, str | None]:
    """Warm the same cache used by moments --audio. Audio is an optional aid."""
    try:
        _, cached = _sound_map(layout, source)
        return cached, None
    except (OSError, ValueError, OverflowError, subprocess.SubprocessError) as exc:
        return False, f"Could not scan sound for {source.name} ({type(exc).__name__})"


def cues(levels: list[float], words: list[dict] | None, limit: int) -> list[dict]:
    """Offer a few diverse listening points. A missing word is not proof of non-speech."""
    occupied = np.zeros(len(levels), dtype=bool)
    for word in words or []:
        if word.get("start") is not None and word.get("end") is not None:
            occupied[max(0, int(word["start"] / STEP)):max(0, math.ceil(word["end"] / STEP))] = True
    rows = []
    for i, level in enumerate(levels):
        if level <= -120:
            continue
        rise = level - float(np.median(levels[max(0, i - 4):i])) if i else 0
        rows.append(dict(at=i * STEP, dbfs=level, rise_db=round(rise, 1),
                         word_overlap=bool(occupied[i]) if words is not None else None))
    groups = [sorted(rows, key=lambda r: r["rise_db"], reverse=True),
              sorted((r for r in rows if r["word_overlap"] is False), key=lambda r: r["dbfs"], reverse=True),
              sorted(rows, key=lambda r: r["dbfs"], reverse=True)]
    chosen = []
    for group in groups:
        group.reverse()
    while len(chosen) < limit and any(groups):
        for group in groups:
            while group and len(chosen) < limit:
                row = group.pop()
                if all(abs(row["at"] - prev["at"]) >= 2 for prev in chosen):
                    chosen.append(row)
                    break
    return sorted(chosen, key=lambda r: r["at"])


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="localcut moments", description=__doc__)
    ap.add_argument("--edit-dir", type=Path, required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--cut", default=DEFAULT_CUT)
    mode.add_argument("--audio", action="store_true", help="scan project audio, caching levels only")
    ap.add_argument("--source", help="restrict --audio to one project file name or source ID")
    ap.add_argument("--limit", type=int, default=3, help="listening points per source (1–20)")
    args = ap.parse_args(argv)
    layout = Layout(args.edit_dir)
    if not layout.project_toml.is_file():
        ap.error("expected an edit directory with project.toml")
    if not 1 <= args.limit <= 20 or (args.source and not args.audio):
        ap.error("use --limit 1..20 and --source with --audio")
    try:
        files = planner.index_sources(config.videos_dir(config.load(layout.edit), layout.edit))
        if args.audio:
            selected = [planner.resolve_source(files, args.source)] if args.source else files
            results = []
            for source in selected:
                levels = sound_map(layout, source)
                words = (planner.load_words(layout.edit, source.stem)
                         if (layout.transcripts / (source.stem + ".json")).exists() else None)
                results.append(dict(source=str(source), has_audio=levels is not None,
                                    cues=cues(levels or [], words, args.limit)))
            report = dict(step=STEP, sources=results)
        else:
            report = coverage(layout, files, args.cut)
        print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError, subprocess.SubprocessError) as exc:
        ap.error(str(exc))
