"""Transcribe a video LOCALLY with Qwen3-ASR-1.7B (fp16) + Qwen3-ForcedAligner on MLX.

Nothing leaves this machine: audio is extracted to a temp WAV and transcribed
on the Apple GPU. The output schema is word-level and Scribe-compatible
(the format video-use was built around), so every downstream step reads it:

    {
      "language_code": "zho",
      "text": "...",
      "words": [
        {"text": "Hello,", "start": 0.52, "end": 0.81, "type": "word",    "speaker_id": "speaker_0"},
        {"text": " ",      "start": 0.81, "end": 0.95, "type": "spacing", "speaker_id": "speaker_0"},
        ...
      ],
      "_local": {model, dtype, aligner, timings, pieces, ...}   # extra, ignored downstream
    }

Notes
- Model is pinned to Qwen/Qwen3-ASR-1.7B at fp16. No quantization, no fallback.
  If it fails to load, this script stops with the error (never silently
  switches models).
- Audio is split at natural pauses (silence >= 0.45 s; pieces <= 28 s, far
  under the aligner's 5-minute limit), each piece is transcribed + aligned on
  its own, then stitched back with absolute timestamps. Splitting at pauses is
  REQUIRED for mixed zh/en: Qwen3-ASR picks one language per call and drops a
  Chinese sentence that precedes an English one in the same call.
  Pieces with nothing above the noise floor are skipped (no hallucinations
  on silent scenery). Every sample is still covered by some piece.
- Chinese: the aligner returns one timestamp per character. Consecutive
  characters are merged into words with jieba, so "never cut inside a word"
  means a real word. English stays word-per-word. Punctuation from the ASR text
  is re-attached to the word it follows (e.g. "wasted.").
- Pauses become "spacing" entries between words (start = prev.end, end = next.start).
- Speakers: everything is "speaker_0" unless --diarize / --num-speakers is
  given (pyannote, runs locally; needs a one-time Hugging Face token to
  download its weights).
- Silent / no-audio sources get an empty transcript (words: []) so they are cached too.
- Cached: if the output JSON exists, nothing runs.

Usage:
    localcut transcribe <video_path>
    localcut transcribe <video_path> --edit-dir /custom/edit
    localcut transcribe <video_path> --language zh     # force a language (default: auto per ~30 s)
    localcut transcribe <video_path> --num-speakers 2  # implies --diarize
"""

from __future__ import annotations

import argparse
import array
import json
import math
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import wave
from pathlib import Path

import numpy as np

ASR_MODEL = "Qwen/Qwen3-ASR-1.7B"
ALIGNER_MODEL = "Qwen/Qwen3-ForcedAligner-0.6B"
SAMPLE_RATE = 16000
PIECE_MAX_S = 28.0         # per ASR call; aligner hard limit is 300 s, Qwen chunks at 30 s
CJK_WORD_SPLIT_GAP = 0.25  # never merge two characters into one word across a pause this long

def configure(asr: dict) -> None:
    """Apply the [asr] section of the localcut config."""
    global ASR_MODEL, ALIGNER_MODEL, PIECE_MAX_S, VAD_MIN_SILENCE_S
    ASR_MODEL = asr.get("model", ASR_MODEL)
    ALIGNER_MODEL = asr.get("aligner", ALIGNER_MODEL)
    PIECE_MAX_S = float(asr.get("piece_max_s", PIECE_MAX_S))
    VAD_MIN_SILENCE_S = float(asr.get("min_silence_s", VAD_MIN_SILENCE_S))


LANG_CODES = {
    "chinese": "zho", "english": "eng", "cantonese": "yue", "japanese": "jpn",
    "korean": "kor", "french": "fra", "german": "deu", "spanish": "spa",
    "italian": "ita", "portuguese": "por", "russian": "rus", "arabic": "ara",
    "thai": "tha", "vietnamese": "vie", "indonesian": "ind", "malay": "msa",
}
LANG_ARG = {"zh": "Chinese", "en": "English", "yue": "Cantonese", "ja": "Japanese",
            "ko": "Korean", "zho": "Chinese", "eng": "English"}


# ---------------------------------------------------------------- audio utils


def count_audio_tracks(video_path: Path) -> int:
    """How many audio streams the container holds."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream=index", "-of", "csv=p=0", str(video_path)],
        capture_output=True, text=True,
    )
    return len([ln for ln in out.stdout.splitlines() if ln.strip()])


def peak_dbfs(wav_path: Path) -> float:
    """Peak level of a 16-bit PCM wav, in dBFS. -inf for digital silence."""
    peak = 0
    with wave.open(str(wav_path), "rb") as w:
        while frames := w.readframes(1 << 16):
            samples = array.array("h", frames)
            peak = max(peak, max(samples), -min(samples))
    return 20 * math.log10(peak / 32768) if peak > 0 else float("-inf")


def extract_audio(video_path: Path, dest: Path, audio_track: int = 0) -> None:
    """Read-only on the source: ffmpeg only reads video_path, writes dest (a temp file)."""
    cmd = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-map", f"0:a:{audio_track}",
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le",
        str(dest),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


VAD_FRAME_S = 0.02
VAD_MIN_SILENCE_S = 0.45   # pauses this long become piece boundaries
VAD_ABOVE_FLOOR_DB = 10.0  # "sound" = this much above the clip's noise floor
EDGE_PAD_S = 0.3           # keep this much air around the sound region of each piece
EDGE_SNAP_GAP_S = 0.3      # a zero-length word this far from its neighbour is an edge artefact
EDGE_SNAP_DUR_S = 0.18     # length given to a snapped word


def _frame_db(audio: np.ndarray, sr: int) -> np.ndarray:
    f = int(VAD_FRAME_S * sr)
    k = len(audio) // f
    if k == 0:
        return np.array([-120.0])
    rms = np.sqrt((audio[: k * f].reshape(k, f) ** 2).mean(axis=1) + 1e-12)
    return 20 * np.log10(rms)


def _quietest_cut(audio: np.ndarray, a: int, b: int, sr: int) -> int:
    """Quietest ~300 ms point inside the middle 80% of [a, b)."""
    lo, hi = a + (b - a) // 10, b - (b - a) // 10
    db = _frame_db(audio[lo:hi], sr)
    smooth = np.convolve(db, np.ones(15) / 15, mode="same")
    f = int(VAD_FRAME_S * sr)
    return lo + int(np.argmin(smooth)) * f + f // 2


def split_into_pieces(audio: np.ndarray, sr: int = SAMPLE_RATE) -> list[tuple[int, int, bool]]:
    """Split audio at natural pauses so every utterance is transcribed (and its
    language detected) on its own. Qwen3-ASR picks ONE language per call; a
    Chinese sentence followed by an English one in the same call loses the
    Chinese sentence, so mixed zh/en material must be split at pauses.

    Returns contiguous (start, end, has_sound) pieces covering the whole audio.
    Each piece is <= PIECE_MAX_S (well under the aligner's 5-minute limit).
    """
    n = len(audio)
    f = int(VAD_FRAME_S * sr)
    db = _frame_db(audio, sr)
    floor = float(np.percentile(db, 10))
    thresh = max(floor + VAD_ABOVE_FLOOR_DB, -60.0)
    sound = db > thresh
    # fill sub-150 ms holes inside speech
    hole = int(0.15 / VAD_FRAME_S)
    idx = np.flatnonzero(sound)
    for i0, i1 in zip(idx[:-1], idx[1:]):
        if 1 < i1 - i0 <= hole:
            sound[i0:i1] = True

    # boundaries = middle of every silence run >= VAD_MIN_SILENCE_S
    cuts = [0]
    min_run = int(VAD_MIN_SILENCE_S / VAD_FRAME_S)
    i = 0
    while i < len(sound):
        if not sound[i]:
            j = i
            while j < len(sound) and not sound[j]:
                j += 1
            if j - i >= min_run and i > 0 and j < len(sound):
                cuts.append(((i + j) // 2) * f)
            i = j
        else:
            i += 1
    cuts.append(n)

    # enforce max length by cutting long pieces at their quietest point
    max_n = int(PIECE_MAX_S * sr)
    bounds: list[tuple[int, int]] = []
    stack = [(a, b) for a, b in zip(cuts[:-1], cuts[1:]) if b > a]
    while stack:
        a, b = stack.pop(0)
        if b - a <= max_n:
            bounds.append((a, b))
        else:
            c = _quietest_cut(audio, a, b, sr)
            stack[:0] = [(a, c), (c, b)]

    # Each piece also carries a trimmed [ta, tb) = its sound region +/- EDGE_PAD_S.
    # Feeding the aligner long leading/trailing silence makes it pin the first /
    # last word onto the piece edge with zero length.
    pad = int(EDGE_PAD_S * sr)
    pieces = []
    for a, b in bounds:
        seg = sound[a // f : max(a // f + 1, b // f)]
        has_sound = bool(seg.any())
        if has_sound:
            nz = np.flatnonzero(seg)
            ta = max(a, a + int(nz[0]) * f - pad)
            tb = min(b, a + (int(nz[-1]) + 1) * f + pad)
        else:
            ta, tb = a, b
        pieces.append((a, b, has_sound, ta, tb))
    return pieces


# ---------------------------------------------------------------- model (shared)

_session = None
_aligner = None
_model_lock = threading.Lock()


def get_models():
    """Load Qwen3-ASR-1.7B fp16 + forced aligner once per process."""
    global _session, _aligner
    with _model_lock:
        if _session is None:
            import mlx.core as mx
            from mlx_qwen3_asr import Session
            from mlx_qwen3_asr.forced_aligner import ForcedAligner
            try:
                _session = Session(model=ASR_MODEL, dtype=mx.float16)
                _aligner = ForcedAligner(ALIGNER_MODEL, dtype=mx.float16)
            except Exception as e:  # do NOT fall back to another model
                raise RuntimeError(
                    f"Failed to load {ASR_MODEL} (fp16): {e}\n"
                    "Not switching to another model automatically — discuss with the user."
                ) from e
    return _session, _aligner


# ---------------------------------------------------------------- text shaping


def is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF or 0x20000 <= code <= 0x2A6DF
            or 0xF900 <= code <= 0xFAFF or 0x3040 <= code <= 0x30FF or 0xAC00 <= code <= 0xD7AF)


def is_punct(ch: str) -> bool:
    return unicodedata.category(ch).startswith("P") or ch in "~～…"


def attach_punctuation(tokens: list[dict], full_text: str) -> list[dict]:
    """Aligner tokens are punctuation-stripped. Walk the ASR text and glue any
    punctuation that follows a token back onto it."""
    out: list[dict] = []
    low = full_text.lower()
    pos = 0
    for t in tokens:
        core = t["text"]
        idx = low.find(core.lower(), pos)
        if idx < 0 or idx - pos > 40 + len(core):
            out.append(dict(t))
            continue
        j = idx + len(core)
        while j < len(full_text) and is_punct(full_text[j]):
            j += 1
        out.append({**t, "text": full_text[idx:j]})
        pos = j
    return out


def snap_edge_tokens(tokens: list[dict]) -> list[dict]:
    """Repair aligner edge artefacts inside one piece: a ~zero-length word that
    sits far (>= EDGE_SNAP_GAP_S) from the word it belongs with is moved right
    next to it. First word → just before the next word; last word → just after
    the previous one; same for any zero-length word whose own text has no
    punctuation separating it from that neighbour."""
    out = [dict(t) for t in tokens]
    n = len(out)
    for i, t in enumerate(out):
        if t["end"] - t["start"] > 0.03:
            continue
        nxt = out[i + 1] if i + 1 < n else None
        prv = out[i - 1] if i > 0 else None
        gap_next = nxt["start"] - t["end"] if nxt else -1
        gap_prev = t["start"] - prv["end"] if prv else -1
        ends_with_punct = is_punct(t["text"][-1])
        prev_punct = prv is not None and is_punct(prv["text"][-1])
        if nxt is not None and not ends_with_punct and gap_next >= EDGE_SNAP_GAP_S and (
                prv is None or prev_punct or gap_prev < gap_next):
            t["end"] = nxt["start"]
            t["start"] = max(nxt["start"] - EDGE_SNAP_DUR_S, prv["end"] if prv else 0.0)
        elif prv is not None and not prev_punct and gap_prev >= EDGE_SNAP_GAP_S:
            t["start"] = prv["end"]
            t["end"] = prv["end"] + EDGE_SNAP_DUR_S
            if nxt is not None:
                t["end"] = min(t["end"], nxt["start"])
    return out


def merge_cjk_words(tokens: list[dict]) -> list[dict]:
    """Merge runs of single CJK characters into jieba words (timestamps = first
    char start .. last char end). Runs break at punctuation and long pauses."""
    import jieba  # local, pure python
    jieba.setLogLevel(60)

    def is_cjk_char_token(t: dict) -> bool:
        core = "".join(c for c in t["text"] if not is_punct(c))
        return len(core) == 1 and is_cjk(core)

    out: list[dict] = []
    i = 0
    while i < len(tokens):
        if not is_cjk_char_token(tokens[i]):
            out.append(tokens[i])
            i += 1
            continue
        run = [tokens[i]]
        i += 1
        while (
            i < len(tokens)
            and is_cjk_char_token(tokens[i])
            and not is_punct(run[-1]["text"][-1])
            and tokens[i]["start"] - run[-1]["end"] < CJK_WORD_SPLIT_GAP
        ):
            run.append(tokens[i])
            i += 1
        cores = "".join(t["text"][0] for t in run)
        k = 0
        for word in jieba.lcut(cores, HMM=True):
            group = run[k : k + len(word)]
            k += len(word)
            if not group:
                continue
            merged = {
                "text": "".join(t["text"] for t in group),
                "start": group[0]["start"],
                "end": group[-1]["end"],
            }
            if "speaker" in group[0]:
                merged["speaker"] = group[0]["speaker"]
            out.append(merged)
    return out


def needs_space(a: str, b: str) -> bool:
    """Space between two words unless the join is CJK-to-CJK (incl. CJK punctuation)."""
    last, first = a[-1], b[0]
    return not ((is_cjk(last) or is_punct(last)) and is_cjk(first))


def to_word_entries(tokens: list[dict], default_speaker: str = "speaker_0") -> list[dict]:
    """Build word + spacing entries with monotonic timestamps."""
    words: list[dict] = []
    prev = None
    for t in tokens:
        text = t["text"].strip()
        if not text:
            continue
        start = round(float(t["start"]), 3)
        end = round(float(t["end"]), 3)
        if prev is not None and start < prev["end"]:
            start = prev["end"]
        if end < start:
            end = start
        spk = t.get("speaker")
        spk = f"speaker_{spk}" if isinstance(spk, int) else (str(spk) if spk else default_speaker)
        if prev is not None:
            space = needs_space(prev["text"], text)
            if space or start > prev["end"]:
                words.append({
                    "text": " " if space else "",
                    "start": prev["end"], "end": start,
                    "type": "spacing", "speaker_id": spk,
                })
        w = {"text": text, "start": start, "end": end, "type": "word", "speaker_id": spk}
        words.append(w)
        prev = w
    return words


# ---------------------------------------------------------------- core


def transcribe_audio(
    audio: np.ndarray,
    language: str | None = None,
    diarize: bool = False,
    num_speakers: int | None = None,
    verbose: bool = True,
) -> dict:
    session, aligner = get_models()
    lang_name = LANG_ARG.get(language, language) if language else None
    pieces = split_into_pieces(audio)
    all_tokens: list[dict] = []
    texts: list[str] = []
    langs: list[str] = []
    n_sound = sum(1 for p in pieces if p[2])
    if verbose:
        print(f"  {len(pieces)} pieces split at pauses ({n_sound} with sound)", flush=True)
    for a, b, has_sound, ta, tb in pieces:
        if not has_sound:
            continue
        offset = ta / SAMPLE_RATE
        with _model_lock:
            res = session.transcribe(
                audio[ta:tb],
                language=lang_name,
                return_timestamps=True,
                return_chunks=True,
                forced_aligner=aligner,
                diarize=diarize,
                diarization_num_speakers=num_speakers,
            )
        texts.append(res.text)
        for c in res.chunks or []:
            if c.get("text", "").strip():
                langs.append(c.get("language") or res.language)
        piece_tokens = [
            {**s, "start": float(s["start"]) + offset, "end": float(s["end"]) + offset}
            for s in (res.segments or [])
        ]
        piece_tokens = attach_punctuation(piece_tokens, res.text)
        piece_tokens = snap_edge_tokens(piece_tokens)
        all_tokens.extend(merge_cjk_words(piece_tokens))

    words = to_word_entries(all_tokens)
    main_lang = max(set(langs), key=langs.count) if langs else (lang_name or "unknown")
    return {
        "language_code": LANG_CODES.get(str(main_lang).lower(), str(main_lang).lower()),
        "language_probability": None,
        "text": "".join(w["text"] for w in words).strip(),
        "words": words,
        "_local": {
            "engine": "mlx-qwen3-asr",
            "model": ASR_MODEL,
            "dtype": "float16",
            "aligner": ALIGNER_MODEL,
            "languages_detected": sorted(set(langs)),
            "pieces": [[round(a / SAMPLE_RATE, 3), round(b / SAMPLE_RATE, 3), snd] for a, b, snd, _, _ in pieces],
            "diarized": bool(diarize),
            "raw_text": " ".join(texts),
        },
    }


def transcript_path(edit_dir: Path, video: Path, audio_track: int = 0) -> Path:
    """Where a video's transcript lands (track 0 keeps the plain name)."""
    suffix = "" if audio_track == 0 else f".track{audio_track}"
    return edit_dir / "transcripts" / f"{video.stem}{suffix}.json"


def _save_transcript(out_path: Path, payload: dict) -> None:
    """Publish complete JSON only. A stopped transcription can be retried."""
    with tempfile.TemporaryDirectory(dir=out_path.parent) as tmp:
        staged = Path(tmp) / out_path.name
        staged.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        staged.replace(out_path)


def _write_empty(out_path: Path, note: str) -> None:
    payload = {"language_code": None, "text": "", "words": [],
               "_local": {"note": note, "model": ASR_MODEL}}
    _save_transcript(out_path, payload)


def transcribe_one(
    video: Path,
    edit_dir: Path,
    language: str | None = None,
    num_speakers: int | None = None,
    verbose: bool = True,
    audio_track: int = 0,
    diarize: bool = False,
    api_key: str | None = None,  # accepted for backward compatibility, unused
) -> Path:
    """Transcribe a single video. Returns path to transcript JSON. Cached."""
    transcripts_dir = edit_dir / "transcripts"
    transcripts_dir.mkdir(parents=True, exist_ok=True)
    out_path = transcript_path(edit_dir, video, audio_track)

    if out_path.exists():
        if verbose:
            print(f"cached: {out_path.name}")
        return out_path

    n_tracks = count_audio_tracks(video)
    if n_tracks == 0:
        _write_empty(out_path, "no audio track")
        if verbose:
            print(f"  {video.name}: no audio track → empty transcript")
        return out_path
    if n_tracks > 1 and verbose:
        print(f"  note: {video.name} has {n_tracks} audio tracks, using track "
              f"{audio_track + 1} (--audio-track to change)", flush=True)

    if verbose:
        print(f"  extracting audio from {video.name}", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / f"{video.stem}.wav"
        extract_audio(video, wav, audio_track)
        peak = peak_dbfs(wav)
        audio = read_wav(wav)

    if peak < -60.0:
        _write_empty(out_path, f"silent audio (peak {peak:.1f} dBFS)")
        if verbose:
            print(f"  {video.name}: silent (peak {peak:.1f} dBFS) → empty transcript")
        return out_path

    diarize = diarize or bool(num_speakers)
    t_load = time.time()
    get_models()
    load_s = time.time() - t_load
    if verbose:
        print(f"  transcribing {len(audio) / SAMPLE_RATE:.1f}s with {ASR_MODEL} fp16 (local)", flush=True)
    t0 = time.time()
    payload = transcribe_audio(audio, language, diarize, num_speakers, verbose)
    dt = time.time() - t0
    payload["_local"].update({
        "source": str(video),
        "audio_duration_s": round(len(audio) / SAMPLE_RATE, 3),
        "transcribe_seconds": round(dt, 2),
        "model_load_seconds": round(load_s, 2),
    })
    _save_transcript(out_path, payload)

    if verbose:
        n_words = sum(1 for w in payload["words"] if w["type"] == "word")
        print(f"  saved: {out_path.name}  words: {n_words}  "
              f"transcribe {dt:.1f}s (+ model load {load_s:.1f}s)")
    return out_path


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Local transcription: Qwen3-ASR-1.7B fp16 + forced aligner (MLX)")
    ap.add_argument("video", type=Path, help="Path to video file")
    ap.add_argument("--edit-dir", type=Path, default=None,
                    help="Edit output directory (default: <video_parent>/edit)")
    ap.add_argument("--language", type=str, default=None,
                    help="Force language (zh / en / Chinese / English ...). Omit to auto-detect per ~30 s.")
    ap.add_argument("--num-speakers", type=int, default=None,
                    help="Known number of speakers (enables diarization).")
    ap.add_argument("--diarize", action="store_true",
                    help="Speaker diarization via pyannote (local; needs PYANNOTE_AUTH_TOKEN once to download weights).")
    ap.add_argument("--audio-track", type=int, default=0, help="Zero-based audio track to transcribe.")
    args = ap.parse_args(argv)

    video = args.video.resolve()
    if not video.exists():
        sys.exit(f"video not found: {video}")
    from .layout import Layout
    edit_dir = (args.edit_dir or (video.parent / "edit")).resolve()

    transcribe_one(
        video=video, edit_dir=Layout(edit_dir).analysis_root, language=args.language,
        num_speakers=args.num_speakers, audio_track=args.audio_track, diarize=args.diarize,
    )


if __name__ == "__main__":
    main()
