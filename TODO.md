# TODO / Roadmap

Contributions welcome — pick an item, open an issue to discuss, then a PR. Items are grouped by theme and
roughly ordered by value within each group. **P1** = next up, **P2** = soon, **P3** = later / ideas.

- [x] Keep the final shot at playback end, correct phone rotation and omit stale shot selections.
- [x] Handle cutaway rounding at shot edges and clear stale previews with an in-place retry.
- [x] Native picture-only cutaways with continuous dialogue in preview, render and FCPXML.
- [x] Stabilize project title alignment when restoring the editor after launch or an update.
- [x] Check stable GitHub releases at startup, approve once or opt into automatic source updates, and roll back.
- [x] Live update stages, offline version and last check, What’s New on relaunch and managed build cleanup.
- [x] Check each launch in parallel with opening a project, keep offline status and defer installs during use.
- [x] Keep one managed version after installed launch verification. Rebuild older releases on demand.
- [x] Pin compatible media builds and check deployment targets before signing.
- [x] Bundle ffmpeg-full, ffprobe and ffplay in the Mac package and expose them to the agent.
- [x] Build and verify a standalone arm64 DMG and Sparkle feed locally on Apple Silicon.
- [x] Show local dependency checks on first packaged launch and under Help.
- [x] Check local speech weights and require fresh consent for automatic installs.
- [x] Unify update approval, progress, restart, recovery, setup and release highlights.

- [ ] Sign and notarize the first production DMG and validate a live Sparkle upgrade.
- [x] Separate project names from exports, restore the last version and scope story outlines.
- [x] Keep preview and transport visible in narrow windows and reveal review details on demand.
- [x] Reuse existing project analysis, resume interrupted preparation and preserve explicit pauses.
- [x] Show the last completed idle review in Preferences, including evidence and no-suggestion outcomes.
- [x] Reuse feedback and notebook review for historical cuts, deliveries and optional idle analysis.
- [x] A single request can drive a reviewable cut, with proactive observations, story outlines and
      evidence-backed suggestions. Context includes confirmed preferences and a compact notebook index.
- [x] Background sound analysis, opt-out, cancellation and recovery during new-project preparation.
- [x] Delivered version history, playback, Finder actions and project export defaults.
- [x] Export sheet with per-export resolution and bitrate selection and estimated file size. Bitrate help shows the current estimate per minute.

- [x] Selective inspection of missing frames and sound changes, time-stamped sheets and WAV excerpts.
- [x] Record project-local review and save evidence, with inspection, opt-out and clearing.
- [ ] Compare draft quality with and without evidence on held-out projects. Measure corrections, missed
      moments, runtime and context cost. Add a local semantic index only if it improves retrieval.
- [x] Editing Notebook for grounded observations, source playback, versioned story alternatives and
      contextual preference review with project recording controls.

## Hearing: audio understanding

Agents without audio input rely on transcripts, waveform / spectrogram images, and measurements.
Such an agent cannot tell a laugh from a cheer from an unrecognised word, judge music fit, or notice a clipped syllable
unless it shows up in those proxies. Goal: *machines screen, human ears confirm.*

- [ ] **P1 · Audio event tagging at ingest.** Run a local AudioSet-class tagger (e.g. PANNs / AST / BEATs) over
      every source; write `edit/audio_events/<stem>.json` (laughter, cheering, applause, animal calls, wind, rain,
      crackle, music, speech…) with start/end and confidence; show them in `takes_packed.md`
      (e.g. `[laughter 215.1–215.7]`). Pick a model whose license allows redistribution and commercial use.
- [ ] **P1 · Use events in planning and verify.** Offer optional listening cues near a proposed dialogue boundary. Verify: name the sound at a suspicious cut ("cut inside laughter") instead of "loud sound".
- [ ] **P2 · Text → sound search.** CLAP-style embeddings so the agent can find "dog barking" or
      "door knock" across all footage.
- [ ] **P2 · Audio captions for key spans.** Evaluate local audio-language models (e.g. the Qwen Omni family)
      on Apple Silicon: quality, speed, memory, license. Local-only — no cloud audio APIs.
- [ ] **P2 · Listening checklist in the Mac app.** Every verify WARN that needs ears becomes a row with a
      one-click "play these 4 seconds" button and OK / needs-fix.
- [ ] **P3 · Speech quality / noise score** (DNSMOS-like) to rank takes and flag unusable audio.
- [ ] **P3 · Music mood / energy tags** for choosing tracks; taste stays with the user.

## Transcription

- [ ] **P1 · Better timing for mis-heard words.** When ASR text is wrong, aligner timestamps can be wrong too
      (e.g. a clipped final word). Re-align corrected subtitle text against the audio, or snap
      dialogue out-points to the end of voiced energy rather than to the last aligned word.
- [ ] **P2 · Speaker diarization** (who is speaking) via a local model; opt-in, documented token setup if needed.
- [ ] **P2 · Hot-word / name hints** per project (people, places) passed to the ASR as context.
- [ ] **P3 · Filler and false-start tagging** (um, retakes) for talking-head edits.

## Mac app

- [x] **P1 · Edit the film in a native editor**: script, timeline (trim / reorder / split / subtitles), instant
      preview, undo / history, export — `app/`.
- [x] **P1 · Your own agent inside the app** (Claude Code or Codex) with per-change review (keep / undo each).
- [ ] **P1 · Signed, notarized download** so the app installs without Xcode.
- [x] **P1 · One film engine for preview and export** (`LocalcutEngine`, Swift: AVFoundation + Core Image +
      VideoToolbox) — the app previews and `localcut render` exports the same plan (`film.json`): colour as a 3D
      LUT baked from the grade, grain, zoom / window, graphics, subtitles, music ducking.
- [ ] **P3 · Temporal denoise in the engine** (hqdn3d's temporal part; the engine denoises each frame on its own)
      and the rarer spatial filters (deband, deflicker — listed in `skipped_filters`).
- [x] **P1 · Preview subtitles = export subtitles** (libass-rendered, cached per line).
- [x] **P1 · Covers**: pick an image (agent-made options in `covers/`, the current frame, or none) — embedded in the
      export, copied next to it, optional opening on it for chat apps.
- [ ] **P2 · Zoom in the UI**: set `zoom` keyframes by drawing a box on the frame; keyframe marks on the timeline.
- [x] **P2 · Camera moves and window shots** (`zoom`, `window` in the cut list) for launch / screen-recording films.
- [ ] **P2 · More agents** (any CLI agent that can run in a terminal and read the skill).
- [x] **One UI**: the web review app is gone (0.5) — the Mac app is the editor and the review; in a terminal the
      agent hands over the render and you answer in words.
- [x] **Hold Space for 2×** and a keyboard shortcuts panel (⌘/ or ?).
- [ ] **P2 · Version compare**: two renders side by side with the changed shots highlighted.
- [ ] **P2 · Music picker** (candidates, beats, license) in Project Settings.
- [ ] **P2 · Settings coverage**: everything in `config show --json` editable in Project Settings (today: name,
      shape, style, music).

## Editing pipeline

- [x] **One renderer** (0.5): the film engine renders every video (no per-segment extraction any more — a 3-minute
      draft takes well under a minute, so a subtitle fix needs no special fast path).
- [ ] **P1 · Cut-sheet round trip** without the agent: `localcut sheet --apply` reads edits back into `cuts/<cut>.yaml`.
- [ ] **P2 · Read Resolve edits back**: import an FCPXML exported from Resolve into a cut list.
- [ ] **P2 · Draft loudness**: use two-pass normalization for drafts too (one-pass reads ~2 LU low).
- [ ] **P2 · Subject-tracking reframe** for vertical (9:16 / 3:4) deliveries from 16:9 footage.
- [ ] **P2 · Subfolder sources** (e.g. one folder per day) without flattening.
- [ ] **P3 · More motion**: speed ramps, J/L cuts, crossfades as first-class cut-list fields.

## Styles and workflows

- [ ] **P2 · More built-in platform styles** with sourced rules: YouTube vlog, Douyin / TikTok vertical,
      Instagram Reels, wedding / event, talking head. Each with an SOP in `skill/sops/`.
- [ ] **P2 · Verify official platform guidelines** (Xiaohongshu creator center etc.) and mark rules as official.
- [ ] **P3 · Style learning v2**: measure grade (color histograms), subtitle font/size/position, cut rhythm
      against music, and fill more of the style card automatically.

## Project, packaging and quality

- [x] **P1 · CI** (GitHub Actions on macOS arm64): unit tests, docs check. (lint still to add)
- [ ] **P1 · Versioning and CHANGELOG**; tagged releases.
- [ ] **P2 · Real-footage regression fixture**: a small, license-clean multi-clip project with expected
      verify results.
- [ ] **P2 · Install without cloning**: PyPI package and/or a Homebrew formula; models fetched on first run.
- [ ] **P3 · Other platforms**: Linux / Windows with CUDA or CPU ASR and software encoders
      (today: Apple Silicon only, by design).

## Known issues

- Synthetic voices in the quickstart are mis-transcribed (one or two words); expected.
- `verify` "possible pops" can be real source transients (crackles, clicks); confirm by ear or with `localcut timeline`.
- Night / very dark footage gets grainy when lifted; there is no AI denoise yet.
- AVFoundation's audio-mix reader sometimes stalls on long films. The film engine then takes the sound from an
  export session instead (AAC 128 kbps instead of lossless PCM; the loudness step re-encodes it at 192 kbps), and
  `localcut render` restarts the engine if it goes quiet for a minute (up to 3 tries).
