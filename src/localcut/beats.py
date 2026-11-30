"""Beat / bar / section analysis of a music track, for cutting picture to the music.

Outputs <edit>/work/beats/<stem>_beats.json:
  {
    "tempo_bpm": 100.2,
    "beats":     [0.52, 1.12, ...],     # every beat (s)
    "downbeats": [0.52, 2.92, ...],     # estimated first beat of each bar (4/4)
    "onsets":    [...],                 # strong transients (drum hits, plucks)
    "sections":  [{"start": 0.0, "end": 14.3, "energy": "low"}, ...],
    "energy_curve": [[t, rms_db], ...]  # 0.5 s resolution
  }
and <stem>_beats.png: energy curve with section boundaries and downbeats,
so you can see where the music builds, drops or clears out.

Cut on downbeats for big changes (new day, new scene), on beats for b-roll
montage, and let dialogue sit in low-energy sections (or duck the music).

Usage:
    localcut beats <music_file> [--edit-dir DIR]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np


def analyze(path: Path) -> dict:
    import librosa

    import subprocess
    sr = 22050
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr),
                          "-f", "f32le", "pipe:1"], capture_output=True, check=True).stdout
    y = np.frombuffer(raw, dtype=np.float32).copy()   # any format ffmpeg reads (mp3, m4a, wav, video…)
    hop = 512
    onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    tempo, beat_frames = librosa.beat.beat_track(onset_envelope=onset_env, sr=sr, hop_length=hop)
    tempo = float(np.atleast_1d(tempo)[0])
    beats = librosa.frames_to_time(beat_frames, sr=sr, hop_length=hop)

    # downbeat phase: of the 4 possible phases, the one whose beats carry the
    # most low-frequency onset energy (kick drums land on bar starts)
    S = np.abs(librosa.stft(y, hop_length=hop))
    low = librosa.onset.onset_strength(S=librosa.amplitude_to_db(S[:40]), sr=sr, hop_length=hop)
    scores = [low[beat_frames[p::4]].sum() if len(beat_frames[p::4]) else 0 for p in range(4)]
    phase = int(np.argmax(scores))
    downbeats = beats[phase::4]

    onsets = librosa.onset.onset_detect(onset_envelope=onset_env, sr=sr, hop_length=hop,
                                        units="time", backtrack=False)
    strong = [float(t) for t, s in zip(onsets, onset_env[librosa.time_to_frames(onsets, sr=sr, hop_length=hop)])
              if s > np.percentile(onset_env, 90)]

    # energy curve (0.5 s) and sections (novelty on chroma+mfcc, snapped to downbeats)
    rms = librosa.feature.rms(y=y, hop_length=hop)[0]
    t_rms = librosa.frames_to_time(np.arange(len(rms)), sr=sr, hop_length=hop)
    step = int(0.5 * sr / hop)
    curve = [[round(float(t_rms[i]), 2), round(float(20 * np.log10(rms[i:i + step].mean() + 1e-9)), 1)]
             for i in range(0, len(rms), step)]

    feats = np.vstack([librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=hop),
                       librosa.feature.mfcc(y=y, sr=sr, hop_length=hop, n_mfcc=13)])
    feats = librosa.util.sync(feats, beat_frames, aggregate=np.median)
    k = max(4, min(12, int(len(y) / sr / 20)))  # ~one section per 20 s
    bounds = librosa.segment.agglomerative(feats, k)
    bound_times = sorted(set([0.0] + [float(beats[min(b, len(beats) - 1)]) for b in bounds if b > 0]))
    bound_times = [min(downbeats, key=lambda d: abs(d - b)) if len(downbeats) else b for b in bound_times]
    bound_times = sorted(set(round(float(b), 3) for b in bound_times)) + [round(len(y) / sr, 3)]
    sections = []
    all_db = np.array([c[1] for c in curve])
    lo, hi = np.percentile(all_db, 33), np.percentile(all_db, 66)
    for a, b in zip(bound_times[:-1], bound_times[1:]):
        if b - a < 1.0:
            continue
        seg = [c[1] for c in curve if a <= c[0] < b] or [all_db.mean()]
        m = float(np.mean(seg))
        sections.append({"start": a, "end": b, "mean_db": round(m, 1),
                         "energy": "low" if m < lo else ("high" if m > hi else "mid")})

    return {
        "file": str(path),
        "duration": round(len(y) / sr, 3),
        "tempo_bpm": round(tempo, 2),
        "beat_interval_s": round(60.0 / tempo, 4) if tempo else None,
        "beats": [round(float(b), 3) for b in beats],
        "downbeats": [round(float(b), 3) for b in downbeats],
        "onsets_strong": [round(t, 3) for t in strong],
        "sections": sections,
        "energy_curve": curve,
    }


def plot(res: dict, out: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    t = [c[0] for c in res["energy_curve"]]
    db = [c[1] for c in res["energy_curve"]]
    fig, ax = plt.subplots(figsize=(18, 3.6), dpi=110)
    ax.plot(t, db, color="#3a7bd5", lw=1.2)
    for d in res["downbeats"]:
        ax.axvline(d, color="#bbbbbb", lw=0.4)
    colors = {"low": "#d6eaff", "mid": "#ffe9b3", "high": "#ffc4b3"}
    for s in res["sections"]:
        ax.axvspan(s["start"], s["end"], color=colors[s["energy"]], alpha=0.5)
        ax.text(s["start"] + 0.5, max(db) - 1, f"{s['start']:.1f}s\n{s['energy']}", fontsize=7, va="top")
    ax.set_xlim(0, res["duration"])
    ax.set_xlabel("seconds")
    ax.set_ylabel("RMS dB")
    ax.set_title(f"{Path(res['file']).name} — {res['tempo_bpm']} BPM, "
                 f"{len(res['downbeats'])} bars (grey = downbeats)")
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Beat/bar/section analysis for cutting to music")
    ap.add_argument("music", type=Path)
    ap.add_argument("--edit-dir", type=Path, default=None,
                    help="Edit dir (default: the project containing the music file, else the current project)")
    args = ap.parse_args(argv)
    from .layout import Layout, find_edit_dir
    m = args.music.resolve()
    edit = args.edit_dir.resolve() if args.edit_dir else find_edit_dir(m.parent)
    if not (edit / "project.toml").exists():
        edit = find_edit_dir(Path.cwd())
    out_dir = Layout(edit).beats
    out_dir.mkdir(parents=True, exist_ok=True)
    res = analyze(m)
    j = out_dir / f"{m.stem}_beats.json"
    j.write_text(json.dumps(res, indent=1))
    plot(res, out_dir / f"{m.stem}_beats.png")
    print(f"{m.name}: {res['tempo_bpm']} BPM, {len(res['beats'])} beats, {len(res['downbeats'])} bars, "
          f"{len(res['sections'])} sections → {j.name}")
    for s in res["sections"]:
        print(f"  {s['start']:7.2f}-{s['end']:7.2f}  {s['energy']:4s}  {s['mean_db']} dB")


if __name__ == "__main__":
    main()
