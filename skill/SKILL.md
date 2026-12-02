---
name: localcut
description: Local-first, conversation-driven video editing on Apple Silicon. Transcribe (zh/en, on-device), detect shots, plan cuts to music, render drafts and 4K masters, self-verify, export FCPXML for DaVinci Resolve. Use when the user asks to edit, cut, assemble or revise a video from their footage, or to make a vlog / montage / short.
---

# localcut

> Based on the `video-use` skill by Browser Use (MIT). Principles, hard rules, cut craft, grading,
> animation and anti-pattern sections are adapted from it; tooling, workflow, memory and styles are localcut's.
> See the repository README for what was taken and what changed.

## Tooling (always use these)

Every tool is a `localcut` subcommand. The binary is `localcut` on PATH (linked to `~/.local/bin` by the
installer) or `<repo>/.venv/bin/localcut`. `<repo>` is the repository this skill lives in: the skill folder is
usually a symlink (`~/.claude/skills/localcut` or `~/.codex/skills/localcut`), so resolve it first —
`<repo>` = the parent of `$(readlink -f <this skill folder>)`. If neither binary works, the install is incomplete:
follow `<repo>/INSTALL.md` (`localcut doctor` says what is missing). Run commands from the project's edit dir or
pass `--edit-dir`.

Other tools you may call directly: ffmpeg / ffprobe are Homebrew's keg-only `ffmpeg-full` —
`$(brew --prefix ffmpeg-full)/bin/ffprobe` (a plain `ffprobe` on PATH may lack libass / zscale); Python with PIL,
numpy and the localcut package is `<repo>/.venv/bin/python`.

**First thing in every session:** `localcut status --brief` (in the Mac app it already arrives with each message),
then `localcut status` for the details when you need them.

| Command | What it does |
|---|---|
| `localcut init <videos_dir> --style <name>` | create `<videos_dir>/edit/` (`project.toml`, `project.md`, `cuts/main.yaml`, `README.md`) |
| `localcut status --brief` | a few lines: footage READY / PREPARING / NOT PREPARED, pending review, next steps — **start with this** |
| `localcut status` | cuts, renders (current / outdated / verified / exported), comments, disk |
| `localcut ingest` | transcribe every source (Qwen3-ASR-1.7B fp16 + forced aligner, on-device, zh/en/mixed) + shot detection + `work/takes_packed.md` (all cached) |
| `localcut scenes <video\|dir>` | shots, 3 frames per shot (one every 8 s in long takes), contact sheets `work/scenes/*_sheet.jpg` |
| `localcut beats <music>` | tempo, beats, bar starts, energy sections (→ `work/beats/`) |
| `localcut plan [--cut C]` | `cuts/<C>.yaml` → frame-exact, beat-synced plan; flags repeated shots / order problems. `C` defaults to `main` |
| `localcut render --draft` / `--final` `[--cut C]` | → `renders/<C>/<C>-v<NNN>-<draft\|final>.mp4`, numbered automatically, never overwritten (re-plans a changed cut list first). Output format from `project.toml`. Drawn by the film engine — the same frames the Mac app previews (`--renderer ffmpeg` = fallback) |
| `localcut verify [<render>]` | self-check report + `cuts.jpg` + `captions.jpg` (default: the newest render) |
| `localcut deliver [--cut C]` | approved, verified final → `exports/<project>-<C>-v<NNN>.mp4` + `.fcpxml`. The only way files get into `exports/` |
| `localcut export fcpxml [--cut C]` | working Resolve/FCP timeline of the current plan (speed, freeze, volume included) |
| `localcut cover <video> --at T --title … [--size 1920x1080] [-o covers/NAME.jpg]` | a cover option from a frame, with title → `covers/` (default 3:4 1080×1440) |
| `localcut sheet [--cut C]` | cut sheet of the current plan (every render also has one in `.meta/`) |
| `localcut timeline <video> <t0> <t1>` | filmstrip + waveform for a range (decision-point drill-down) |
| `localcut grade <in> -o <out>` / `--list-presets` | try a grade on a clip |
| `localcut pack` | rebuild `work/takes_packed.md` from transcripts |
| `localcut clean [--renders] [--yes]` | free disk: regenerable clips / proxies / temp; `--renders` also superseded drafts (dry run without `--yes`) |
| `localcut migrate [--yes]` | move an old flat project (`cut.yaml`, `draft_v2.mp4` … in `edit/`) into this layout |
| `localcut style list` / `style new <name> [--from <videos>]` | list styles / learn a user style from reference videos |
| `localcut config show --explain` / `config paths` | merged settings and where each comes from |
| `localcut review` | the user's web review app (loopback only): versions, player, drag-and-drop story strip, notes, one-button draft → final → export |
| `localcut open [<edit dir>]` | open the project in the Mac app (if installed) |
| `localcut transcribe <video>` / `localcut subs [--cut C]` | one file's transcript / the subtitles for a cut (render runs `subs` itself) |
| `localcut feedback [--done ID …]` | read the user's comments / approval gates; mark comments done after addressing them |

## Project layout (fixed — do not invent your own)

```
<footage>/edit/
├── README.md  project.toml  project.md      settings and notes for this film
├── cuts/<cut>.yaml                          cut lists you write: main.yaml, short.yaml, long.yaml …
├── music/                                   tracks + LICENSE.md
├── covers/                                  cover images you make for the user to choose from
├── exports/                                 deliverables only (localcut deliver)
├── renders/<cut>/<cut>-v003-draft.mp4       every render, numbered; .meta/<render>/ = EDL snapshot, verify, cut sheet
├── review/                                  the user's comments and approvals (web review app)
└── work/                                    derived: transcripts/, scenes/, takes_packed.md, plans/, clips/, tmp/,
                                             overlays/<name>/ (graphics: PNG frames), animations/slot_<id>/,
                                             app/ (Mac app state: context.json, accepted-<cut>.json, prep.json)
```

- One film, several versions → one cut list each (`cuts/short.yaml`), never copies of the project.
- Never name, rename or move render / export files yourself, and never write files at the top level of
  `edit/`. Scratch files (helper scripts, notes for yourself, test frames) go in `work/tmp/`.
- Every generated file and folder name is English / ASCII (`cut-sheet-v2.md`, not a translated name), even when
  the film and the conversation are in another language. Content inside files may be in any language.
- If `localcut status` reports old-layout files, offer `localcut migrate` (dry run first, then `--yes`).
- **Project status comes first.** In the Mac app every message carries a `[localcut project status]` block
  (from `localcut status --brief`); elsewhere, run that command yourself before acting. If it says the footage is
  PREPARING or NOT PREPARED, say so plainly with what is missing and how long is left — never tell the user the
  footage is ready or start planning/cutting by content until it says READY. Pending review changes mean the user
  hasn't accepted your last edit yet: don't pile new edits on top without saying so.
- **Inside the Mac app** (env `LOCALCUT_APP=1`, you run in the app's agent panel — Claude Code or Codex): first read
  `work/app/context.json` — playhead, current shot (number, label, source, source time, subtitles), selected
  shot, and the path of the user's latest drawing (open it). "Here" / "this shot" means that. Then edit
  `cuts/<cut>.yaml` directly with the smallest change that does what was asked; do not ask for confirmation and
  do not render — the app shows the user each change, one at a time, to keep or undo (the last reviewed version is
  `work/app/accepted-<cut>.json`). Graphics go in as `overlays` (transparent PNG frames under
  `work/overlays/<name>/`). Answer in one or two short sentences. The preview is the export (one film engine):
  whatever the user sees after your change — colour, zoom, graphics, subtitles, music — is what `render` produces.
- **Covers** (what people see before pressing play):
  - Make 2–3 options in `edit/covers/` when asked (or as a final touch): `localcut cover <render or source> --at T
    --title "…" --size 1920x1080 -o covers/cover-1.jpg` for a titled frame, or design one with PIL
    (`<repo>/.venv/bin/python`) at the canvas size — title readable at thumbnail size, from the film's best frames.
    Add a 3:4 version (`--size 1080x1440`) if the film goes to Xiaohongshu.
  - The user picks one in the app (Export / Project Settings → Cover); new files in `covers/` show up there by
    themselves. Don't choose for them — unless they ask ("use cover 2"): then set it in `edit/project.toml`:
    `[output] cover = "covers/cover-2.jpg"` (`""` = no cover).
  - `[output] cover_intro = true` also opens the film on the cover (0.5 s, then a 0.3 s dissolve) — for chat apps
    (WeChat …) that thumbnail the first frame instead of reading the embedded cover. Mention it when the user shares
    by chat.
  - `localcut deliver` does the rest: embeds the chosen cover in the exported video (Finder / Quick Look / AirDrop
    show it) and saves it next to it as `exports/<name>-cover.<ext>` for platform uploads.
- **When export stops on the self-check** (`deliver`: "failed verification"): read the FAIL lines (`localcut verify
  <render>`), fix the cut and re-render — or, when a rule is broken on purpose, say so and use the project setting:
  reusing a shot deliberately (recaps, launch films) → `[rules] no_repeat_shots = false` in `edit/project.toml`.
  `localcut deliver --force` (the app's *Export Anyway*) delivers as it is; only when the user agrees.
- The user may edit in the Mac app (`localcut open`) or the web review app: reorder / remove / trim / split shots,
  edit subtitles, keep or undo your changes, export.
- The user can reorder / remove shots and start draft, final, check and export runs from the review app. Always
  re-read `cuts/<cut>.yaml` and `localcut status` before changing anything — never overwrite their edits with an
  older copy you remember.

Configuration is centralised. Layers, later wins: built-in defaults → style(s) named in the project
(`<name>.toml` + rationale `<name>.md`, from the user's styles dir or the built-in `styles/` next to this
skill's parent folder) → user config `~/.config/localcut/config.toml` → `edit/project.toml`.
`localcut config show --explain` prints every setting and the layer that set it; `localcut config paths`
prints where everything lives. Never hard-code paths, models, encoders or fonts in project files.

**What belongs where**
- Built-in `styles/` (the repository): generic, sourced platform knowledge only. Never personal taste.
- User area `~/.config/localcut/`: `preferences.md` (the user's cross-project taste), `styles/` (the user's
  own styles, e.g. learned from creators they like via `localcut style new <name> --from <videos>`),
  `references/` (analyses), `config.toml` (standing settings).
- Project `edit/`: `project.toml` (this film's settings), `project.md` (this film's notes and decisions), and the
  layout below.

## Starting a project
- `localcut init <footage_dir> [--style <name>]`. `--style` is optional: run `localcut style list` and pick the
  closest; if none fits (e.g. a YouTube vlog and only `xiaohongshu-vlog` exists), init without a style, set
  output/music in `project.toml`, and offer to create a style with the user later.
- Sources are the video files directly inside `<footage_dir>` (subfolders are not scanned). For nested day
  folders, ask the user whether to flatten (symlink) into one folder or init one project per folder.
- Ingest time (M-series Pro chip, measured): transcription ≈ 4 s per minute of audio; shot detection ≈ 1/3 of real time
  for 4K60 (≈ 8 min for 24 min of footage). For more than a few minutes of footage, run `localcut ingest` in the
  background and tell the user how long to expect.

## Cut lists — `cuts/<cut>.yaml` (what you write)
One entry per segment in output order; times are SOURCE seconds. `localcut plan --cut <cut>` turns it into
`work/plans/<cut>/edl.json`.
```yaml
grade: base                     # default grade preset from the style
segments:
- src: "0042"                   # file stem or unique suffix (DJI_..._0042_D.MP4 → "0042")
  in: 213.6
  out: 215.3
  type: dialogue                # dialogue (fixed, may breathe into pauses to land the next anchor on a bar)
                                # | broll (end snaps to beat / bar, never past max_out) | fixed (exact)
  label: "intro — greeting"       # shows in cut sheet, FCPXML, verify
  subs: [[214.0, 214.8, "大家好！", "Hi everyone!"]]   # [src_t0, src_t1, Chinese, English]; "" allowed
  captions: [{style: Title, text: "Line 1\\N{\\fs32}Line 2", at: 0.3, dur: 3.6, fade: [500, 400]}]
  # optional: max_out, anchor (start on a bar), bars (exactly N bars), speed, gain_db, mute, hold (freeze s),
  #           fit: blur|black|crop (orientation mismatch; prefer a matching-orientation shot when one exists), grade (preset or raw filter), quiet_music (duck music to quiet_db),
  #           zoom: [[t, cx, cy, scale], …] camera moves inside the shot (t s into the shot, cx/cy 0–1 point to
  #           centre, scale ≥ 1; eased between keyframes) — punch in on the part of a screen recording that matters
  #           window: work/windows/<name> — the shot in a rounded window on a backdrop (frame.png with a transparent
  #           hole + window.json {"rect": [x, y, w, h]} in 1920×1080 px)
```
Caption styles: Sub, SubEN, Title, Day, Genre, Quote, Credits, End. Full reference: `<repo>/README.md` → "Cut lists".
Dialogue `subs` come from the transcript words (`edit/work/transcripts/<stem>.json`); fix mis-heard words by hand.

## Network
Install-time downloads are Homebrew, PyPI and the Hugging Face models. During editing, **ask the user before any
download**: music (CC0 / CC BY sources such as incompetech.com; record it in `edit/music/LICENSE.md`), animation
engines (`npx` HyperFrames / Remotion), fonts. Never upload footage or transcripts anywhere.

## Mandatory workflow

1. **Never modify, move, rename or delete source footage.** Everything is written under `<videos_dir>/edit/`.
2. On start: run `localcut status --brief` (then `localcut status` as needed); read `~/.config/localcut/preferences.md` and `edit/project.md` (obey both; the project wins on
   conflict), the style files named in `project.toml`, and the matching SOP in `sops/`. Summarise the last
   session in one sentence.
3. **Propose the plan in plain language and wait for approval** before cutting. Exception — inside the Mac app,
   a request about the current film ("make this shorter") *is* the approval for that change: edit, and the app's
   per-change review lets the user keep or undo it. New films and big restructurings still get a plan first.
4. Draft first (`--draft`, 720p). **Run `localcut verify` and look at its images before showing anything.**
   Then suggest the user review it in `localcut review` (they can comment at exact moments and approve gates).
   When the user says they are done reviewing (or asks to "apply my review comments in <dir>"), and at the
   start of every later turn, run `localcut feedback`: address each open comment (they carry the
   segment and the source time), then `localcut feedback --done <ids>`; respect gate states (don't start the
   final before `draft` is approved).
5. After approval: `--final`, verify again, then — once the user approves the final in the review app (or says so) —
   `localcut deliver` and the cover. Tell the user the files in `exports/`; that folder is what they publish.
6. Record every preference the user states, immediately, in the right layer: this film → `edit/project.md`;
   the user's general taste → `~/.config/localcut/preferences.md`; a user style → that style's files.
   Never write personal preferences into built-in styles. Ask if the scope is unclear.
7. You cannot hear. Measure audio and say what needs the user's ears.
8. Speak the user's language; explain each editing term once in one sentence.

## Principle

1. **LLM reasons from raw transcript + on-demand visuals.** The only derived artifact that earns its keep is a packed phrase-level transcript (`takes_packed.md`). Everything else — filler tagging, retake detection, shot classification, emphasis scoring — you derive at decision time.
2. **Audio is primary, visuals follow.** Cut candidates come from speech boundaries and silence gaps. Drill into visuals only at decision points.
3. **Ask → confirm → execute → iterate → persist.** Never touch the cut until the user has confirmed the strategy in plain English.
4. **Generalize.** Do not assume what kind of video this is. Look at the material, ask the user, then edit.
5. **Artistic freedom is the default.** Every specific value, preset, font, color, duration, pitch structure, and technique in this document is a *worked example* from one proven video — not a mandate. Read them to understand what's possible and why each worked. Then make your own taste calls based on what the material actually is and what the user actually wants. **The only things you MUST do are in the Hard Rules section below.** Everything else is yours.
6. **Invent freely.** If the material calls for a technique not described here — split-screen, picture-in-picture, lower-third identity cards, reaction cuts, speed ramps, freeze frames, crossfades, match cuts, L-cuts, J-cuts, speed ramps over breath, whatever — build it. The helpers are ffmpeg and PIL. They can do anything the format supports. Do not wait for permission.
7. **Verify your own output before showing it to the user.** If you wouldn't ship it, don't present it.

## Hard Rules (production correctness — non-negotiable)

These are the things where deviation produces silent failures or broken output. They are not taste, they are correctness. Memorize them.

1. **Subtitles are applied LAST in the filter chain**, after every overlay. Otherwise overlays hide captions. Silent failure.
2. **Per-segment extract → lossless `-c copy` concat**, not single-pass filtergraph. Otherwise you double-encode every segment when overlays are added.
3. **30ms audio fades at every segment boundary** (`afade=t=in:st=0:d=0.03,afade=t=out:st={dur-0.03}:d=0.03`). Otherwise audible pops at every cut.
4. **Overlays use `setpts=PTS-STARTPTS+T/TB`** to shift the overlay's frame 0 to its window start. Otherwise you see the middle of the animation during the overlay window.
5. **Subtitle files (ASS) use output-timeline offsets**: `output_time = word.start - segment_start + segment_offset`. Otherwise captions misalign after segment concat.
6. **Never cut inside a word.** Snap every cut edge to a word boundary from the transcript.
7. **Pad every cut edge.** Working window: 30–200ms. Forced-aligner timestamps drift ~50–100ms — padding absorbs the drift. Tighter for fast-paced, looser for cinematic.
8. **Word-level ASR only.** Never SRT/phrase mode (loses sub-second gap data).
9. **Cache transcripts per source.** Never re-transcribe unless the source file itself changed.
10. **Parallel sub-agents for multiple animations** when your agent can spawn them (Claude Code: the `Agent` tool;
    other agents: their own mechanism) — total wall time ≈ slowest one. Without sub-agents, build them one after
    another with the same self-contained briefs.
11. **Strategy confirmation before execution.** Never touch the cut until the user has approved the plain-English
    plan (inside the Mac app, see workflow step 3).
12. **All session outputs in `<videos_dir>/edit/`, in the layout above.** Never write inside the localcut repository.

Everything else in this document is a worked example. Deviate whenever the material calls for it.

## Cut craft (techniques)

- **Audio-first.** Candidate cuts from word boundaries and silence gaps.
- **Preserve peaks.** Laughs, punchlines, emphasis beats. Extend past punchlines to include reactions — the laugh IS the beat.
- **Speaker handoffs** benefit from air between utterances. Common values: 400–600ms. Less for fast-paced, more for cinematic. Taste call.
- **Audio events as signals.** `(laughs)`, `(sighs)`, `(applause)` mark beats. Extend past them.
- **Silence gaps are cut candidates.** Silences ≥400ms are usually the cleanest. 150–400ms phrase boundaries are usable with a visual check. <150ms is unsafe (mid-phrase).
- **Example cut padding** (from one finished film): 50ms before the first kept word, 80ms after the last. Tighter for montage energy, looser for documentary. Stay in the 30–200ms working window (Hard Rule 7).
- **Never reason audio and video independently.** Every cut must work on both tracks.

## The packed transcript (primary reading view)

`localcut pack` reads all `work/transcripts/*.json` and produces one markdown file where each take is a list of phrase-level lines, each prefixed with its `[start-end]` time range. Phrases break on any silence ≥ 0.5s OR speaker change. This is the artifact the editor sub-agent reads to pick cuts — it gives word-boundary precision from text alone at 1/10 the tokens of raw JSON.

Example line:
```
## C0103  (duration: 43.0s, 8 phrases)
  [002.52-005.36] S0 Most of what we packed for this trip we never even opened.
  [006.08-006.74] S0 Lesson learned.
```

## Editor sub-agent brief (for multi-take selection)

When the task is "pick the best take of each beat across many clips," spawn a dedicated sub-agent with a brief shaped like this. The structure is load-bearing; the pitch-shape example is not.

```
You are editing a <type> video. Pick the best take of each beat and 
assemble them chronologically by beat, not by source clip order.

INPUTS:
  - work/takes_packed.md (time-annotated phrase-level transcripts of all takes)
  - Product/narrative context: <2 sentences from the user>
  - Speaker(s): <name, role, delivery style note>
  - Expected structure: <pick an archetype or invent one>
  - Verbal slips to avoid: <list from the pre-scan pass>
  - Target runtime: <seconds>

Common structural archetypes (pick, adapt, or invent):
  - Tech launch / demo:   HOOK → PROBLEM → SOLUTION → BENEFIT → EXAMPLE → CTA
  - Tutorial:             INTRO → SETUP → STEPS → GOTCHAS → RECAP
  - Interview:            (QUESTION → ANSWER → FOLLOWUP) repeat
  - Travel / event:       ARRIVAL → HIGHLIGHTS → QUIET MOMENTS → DEPARTURE
  - Documentary:          THESIS → EVIDENCE → COUNTERPOINT → CONCLUSION
  - Music / performance:  INTRO → VERSE → CHORUS → BRIDGE → OUTRO
  - Or invent your own.

RULES:
  - Start/end times must fall on word boundaries from the transcript.
  - Pad cut boundaries (working window 30–200ms).
  - Prefer silences ≥ 400ms as cut targets.
  - Unavoidable slips are kept if no better take exists. Note them in "reason".
  - If over budget, revise: drop a beat or trim tails. Report total and self-correct.

OUTPUT (JSON array, no prose):
  [{"source": "C0103", "start": 2.42, "end": 6.85, "beat": "HOOK",
    "quote": "...", "reason": "..."}, ...]

Return the final EDL and a one-line total runtime check.
```

## Color grade (when requested)

Your job is to **reason about the image**, not apply a preset. Look at a frame (via `localcut timeline`), decide what's wrong, adjust one thing, look again.

Mental model is ASC CDL. Per channel: `out = (in * slope + offset) ** power`, then global saturation. `slope` → highlights, `offset` → shadows, `power` → midtones.

**Example filter chains** (`localcut grade` has `--list-presets`; use them as starting points or mix your own):

- **`warm_cinematic`** — retro/technical, subtle teal/orange split, desaturated. Used on a finished product video. Safe for talking heads.
- **`neutral_punch`** — minimal corrective: contrast bump + gentle S-curve. No hue shifts.
- **`none`** — straight copy. Default when the user hasn't asked.

For anything else — portraiture, nature, product, music video, documentary — invent your own chain. `localcut grade --filter '<raw ffmpeg>'` accepts any filter string.

Hard rules: put the grade in the style (`[grades] base`) or on a segment (`grade:`) — the planner and the film
engine apply it; never re-encode a render to grade it. The engine turns the chain's **per-pixel** part (eq,
colorbalance, curves, colorchannelmixer, hue, lut3d …) into a 3D LUT, `noise` into grain and denoise (hqdn3d,
nlmeans), sharpen (unsharp, cas), blur (gblur, boxblur) and vignette into Core Image filters, so the Mac app's
preview shows it exactly as it exports. Anything else spatial (deband, deflicker, …) is skipped —
`work/plans/<cut>/film.json` lists it in `skipped_filters`; don't use those. Never go aggressive without testing
skin tones.

## Animations (when requested)

Animations match the content and the brand. **Get the palette, font, and visual language from the conversation** — never assume a default. If the user hasn't told you, propose a palette in the strategy phase and wait for confirmation before building anything.

**Tool options:**

Pick the engine per animation slot. Do not default to Remotion just because the animation is web-adjacent.

- **HyperFrames** — Browser-native HTML/CSS/GSAP video compositions: product UI motion, website-to-video or mockup-to-video captures, kinetic typography, landing-page/storyboard promos, data-driven UI states, transparent WebM overlays, and clips that need deterministic frame capture plus HyperFrames lint/validate/render checks. Best when the animation should be authored and verified like a web composition instead of a React component tree.
- **Remotion** — React/CSS compositions with component state, reusable React primitives, or an existing Remotion brand system. Best when the user specifically asks for React/Remotion or when React composition is the simpler authoring model.
- **PIL + PNG sequence + ffmpeg** — simple overlay cards: counters, typewriter text, single bar reveals, progressive draws. Fast to iterate, any aesthetic you want.

For HyperFrames slots, scaffold the slot inside `edit/work/animations/slot_<id>/` with `npx --yes hyperframes init . --example blank --non-interactive --skip-skills`, build the HTML composition there, run the HyperFrames checks that fit the slot (`lint`, `validate`, and a draft render when practical), then produce the final overlay video with `npx --yes hyperframes render . -o render.mp4` or `--format webm -o render.webm` when alpha is required. Point the EDL overlay `file` at the actual rendered path.

For Remotion slots, keep the Remotion project isolated inside the same slot directory, scaffold with `npx create-video@latest` or install Remotion locally there, render the composition to `render.mp4` with the project-local `remotion render` command, and verify duration and dimensions with `ffprobe`.

None is mandatory. Invent hybrids if useful (e.g., PIL background with a HyperFrames or Remotion layer on top).

**Duration rules of thumb, context-dependent:**

- **Sync-to-narration explanations.** A viewer needs to parse the content at 1×. Rough floor 3s, typical 5–7s for simple cards, 8–14s for complex diagrams. One finished product video used 5–7s per simple card.
- **Beat-synced accents** (music video, fast montage). 0.5–2s is fine — they're visual accents, not information. The "readable at 1×" rule becomes *"recognizable at 1×"*, not *"fully parseable."*
- **Hold the final frame ≥ 1s** before the cut (universal).
- **Over voiceover:** total duration ≥ `narration_length + 1s` (universal).
- **Never parallel-reveal independent elements** — the eye can't track two new things at once. One thing, pause, next thing.

**Animation payoff timing (rule for sync-to-narration):** get the payoff word's timestamp. Start the overlay `reveal_duration` seconds earlier so the landing frame coincides with the spoken payoff word. Without this sync the animation feels disconnected.

**Easing** (universal — never `linear`, it looks robotic):

```python
def ease_out_cubic(t):    return 1 - (1 - t) ** 3
def ease_in_out_cubic(t):
    if t < 0.5: return 4 * t ** 3
    return 1 - (-2 * t + 2) ** 3 / 2
```

`ease_out_cubic` for single reveals (slow landing). `ease_in_out_cubic` for continuous draws.

**Typing text anchor trick:** center on the FULL string's width, not the partial-string width — otherwise text slides left during reveal.

**Example palette** (one product video — one aesthetic among infinite):
- Background `(10, 10, 10)` near-black
- Accent `#FF5A00` / `(255, 90, 0)` orange
- Labels `(110, 110, 110)` dim gray
- Font: Menlo Bold at `/System/Library/Fonts/Menlo.ttc` (index 1)
- ≤ 2 accent colors, ~40% empty space, minimal chrome
- Result: terminal / retro tech feel

This is one style. If the brand is warm and serif, use that. If it's colorful and playful, use that. If the user handed you a style guide, follow it. If they didn't, propose one and confirm.

**Fonts fail silently.** A web font that didn't load renders in a fallback face with no error — the video ships in "almost Arial". In HyperFrames/Remotion, await the font load and then assert it: `if (!document.fonts.check('700 76px "Inter"')) throw new Error(...)`. In PIL, pass an explicit font path; never rely on the default.

**Worked example — "show the edit" hook** (a product video). Instead of a title card, the first 3s visualize the editing itself: each transcript word pops in on its timestamp, with bars under it drawn from the real audio envelope; a filler ("ummm") grows letter by letter while it is spoken, turns orange and is cut out on screen at the same frame the audio cuts, and the next line lands immediately. It works because the picture is *driven by the same data as the sound* — one composition (Remotion) reads frame-exact word/envelope JSON produced in Python, so nothing can drift. Use the idea whenever the story is "we removed something": make the removal visible.

**Parallel sub-agent brief** — each animation is one sub-agent (Claude Code: the `Agent` tool), or one step of your own if your agent can't spawn sub-agents. Each prompt is self-contained (sub-agents have no parent context). Include:

1. One-sentence goal: *"Build ONE animation: [spec]. Nothing else."*
2. Absolute output path (`<edit>/work/animations/slot_<id>/render.mp4`)
3. Exact technical spec: resolution, fps, codec, pix_fmt, CRF, duration
4. Style palette as concrete values (RGB tuples, hex, or reference to a design system)
5. Font path with index
6. Frame-by-frame timeline (what happens when, with easing)
7. Anti-list ("no chrome, no extras, no titles unless specified")
8. Code pattern reference (copy helpers inline, don't import across slots)
9. Deliverable checklist (script, render, verify duration via ffprobe, report)
10. **"Do not ask questions. If anything is ambiguous, pick the most obvious interpretation and proceed."**

One sub-agent = one file (unique filenames, parallel agents don't overwrite each other).

## Music and sound effects (when requested)

Sound is where generated videos sound cheap. Worked rules from launch edits:

- **Bar phase is a guess.** `localcut beats` estimates which beat starts each bar; when the user hears the cuts
  land on beat 3 (or 2, 4), set `[music] downbeat_shift = N` in `edit/project.toml` and re-plan — every `bars` /
  `anchor` cut moves onto the real beat 1.
  If cuts drift (right at the start, later and later towards the end), the detected tempo is off: measure the bar
  period and a real bar start from the track's onsets and set `[music] bpm` + `first_downbeat` — that grid replaces
  the detector's. Check every cut against the measured hits, not against the detector's own beats.
- **Fewer effects.** Every effect is tied to something visible (a cut, a landing, a click). ~20 stock whooshes/risers/impacts in 18s reads as generic; ~8 reads as designed.
- **Hit on the frame.** Most effects have an attack (silence or a build before the transient). Measure it (first sample above ~-30 dBFS of the peak) and start the file `attack` seconds *before* the visible contact frame.
- **Duck music under speech** (roughly -12 to -15 dB relative to its music-only level), and ramp it out before a stinger or end card instead of letting its own tail decay under your CTA.
- **Master once:** mix to PCM, then two-pass loudnorm (-14 LUFS, true peak ≤ -1 dBTP) on the final mix. Then measure per section (see Self-eval).
- **Music taste is the user's call.** Generated music defaults to "hype"; offer two contrasting beds and let the user listen. Don't claim a mix sounds good — you can only measure it.

## Anti-patterns

Things that consistently fail regardless of style:

- **Hierarchical pre-computed codec formats** with USABILITY / tone tags / shot layers. Over-engineering. Derive from the transcript at decision time.
- **Hand-tuned moment-scoring functions.** The LLM picks better than any heuristic you'll write.
- **Phrase-level / SRT transcripts.** Loses sub-second gap data. Always word-level.
- **Uploading footage to cloud ASR.** localcut is local-only.
- **Burning subtitles into base before compositing overlays.** Overlays hide them. (Hard Rule 1.)
- **Single-pass filtergraph when you have overlays.** Double re-encodes. Use per-segment extract → concat.
- **Linear animation easing.** Looks robotic. Always cubic.
- **Unverified web fonts.** A failed load silently falls back to a system face. Assert the font loaded before rendering.
- **Stock SFX on every transition.** Tie each effect to a visible event; cap the count.
- **Hard audio cuts at segment boundaries.** Audible pops. (Hard Rule 3.)
- **Typing text centered on the partial string.** Text slides left as it grows.
- **Sequential sub-agents for multiple animations** when parallel ones are available.
- **Editing before confirming the strategy.** Never.
- **Re-transcribing cached sources.** Immutable outputs of immutable inputs.
- **Assuming what kind of video it is.** Look first, ask second, edit last.
