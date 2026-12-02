# localcut

**Local-first, conversation-driven video editing for Apple Silicon.**
Describe the video you want; your own AI agent (Claude Code or Codex) reads your footage, cuts it, checks its own
work, and delivers a master plus a DaVinci Resolve timeline. Nothing leaves your Mac.

https://github.com/user-attachments/assets/19c863af-8da2-44d7-8091-8462407033ce

*This video was edited with localcut, in the Mac app with its agent panel (music: Mixkit, free license).*

Two ways to use it:

| | **Mac app** (recommended) | **Agent in a terminal** |
|---|---|---|
| What | A native editor: instant preview, script, timeline — and your agent in a side panel. Every change it makes is shown shot by shot for you to keep or undo. | Talk to your agent anywhere; it drives the `localcut` commands and renders drafts. Watch and comment in a local web review app (`localcut review`). |
| Needs | macOS 26 + Xcode (to build the app) | macOS 14+ |
| Start | [Mac app](#mac-app) | [Start your own project](#start-your-own-project) |

Both need the same install (below) and an agent: [Claude Code](https://docs.anthropic.com/en/docs/claude-code) or
[Codex](https://developers.openai.com/codex/cli). Projects are plain folders, so you can switch between the two
at any time.

- **On-device transcription** — Qwen3-ASR-1.7B (fp16) + forced aligner on the Apple GPU. Chinese, English and
  mixed Chinese/English speech, word-level timestamps.
- **Sees footage without dialogue** — shot detection, representative frames and contact sheets.
- **Cuts to music** — beat / bar detection; section starts land on bar lines; scenery cuts on beats.
- **Frame-exact planning** — a declarative cut list (`cuts/main.yaml`) becomes an EDL whose timeline matches the render to the frame.
- **Self-verification** — every render is checked (A/V sync, duration drift, pops at cuts, loudness, title
  readability) before a person watches it.
- **What you see is what you export** — one film engine (Swift: AVFoundation + Core Image) draws both the Mac
  app's preview and every render: same frames, colour, graphics, subtitles and sound.
- **Hand-off** — 4K HEVC 10-bit masters via VideoToolbox, FCPXML for Resolve/Final Cut, 3:4 covers, cut sheets.
- **Tidy projects** — numbered renders that are never overwritten, a separate `exports/` folder for finished
  deliverables, and `localcut status` to see which version is current, verified and delivered.
- **Remembers taste** — preferences and styles live in a per-user area; projects record their own decisions.

**Install in one sentence:** clone the repo and tell your AI agent *"read INSTALL.md and install localcut"* —
or run `scripts/install.sh` yourself. Then, in any folder: *"edit the footage in ~/Movies/trip into a 2-minute vlog."*

> Status: 0.3, tested on real multi-clip 4K footage (action camera + phone, mixed zh/en dialogue)
> and a synthetic quickstart. macOS on Apple Silicon only.

---

## Contents
1. [How it works](#how-it-works)
2. [Install](#install)
3. [Quickstart](#quickstart) · [Start your own project](#start-your-own-project)
4. [Commands](#commands)
5. [Configuration](#configuration)
6. [Cut lists](#cut-lists)
7. [Project layout](#project-layout) — where everything goes, how files are named
8. [Mac app](#mac-app) · [Review app (web)](#review-app-web)
9. [Using it with an agent](#using-it-with-an-agent) — Claude Code or Codex
10. [Credits: what we used, what we changed, what we wrote](#credits-what-we-used-what-we-changed-what-we-wrote)
11. [Limitations](#limitations)
12. [Roadmap](#roadmap) · [TODO.md](TODO.md)
13. [License](#license)

---

## How it works

```
 footage (read-only)                                   edit/  (all outputs)
 ───────────────────                                   ─────────────────────
 *.MP4 / *.MOV ──► ingest ──► work/transcripts/   (words, timestamps, pauses)
                         ├──► work/scenes/        (shots, frames, contact sheets)
                         └──► work/takes_packed.md (phrase view for reading)
 music/track.mp3 ──► beats ──► work/beats/        (beats, bars, sections)

 cuts/main.yaml ──► plan ──► work/plans/main/    (frame-exact, beat-synced EDL + subtitles)
   (what to use,               │
    in what order)             ├──► render --draft ──► renders/main/main-v001-draft.mp4 ──► verify
                               ├──► render --final ──► renders/main/main-v002-final.mp4 ──► verify
                               └──► deliver        ──► exports/<project>-main-v002.mp4 + .fcpxml
```

The agent layer (the localcut skill, for Claude Code or Codex) drives these commands in a fixed workflow:
**inventory → plan in plain language → wait for approval → draft → self-verify → show → iterate → final**. Every
intermediate artifact is a file a person can read and edit. In the Mac app the agent edits the cut list directly
and the app previews it instantly; renders happen only when you export.

## Install

Requirements: Apple Silicon Mac (M1+), macOS 14+ (the Mac app: macOS 26 + Xcode), ~10 GB free disk
(models ~6 GB), [Homebrew](https://brew.sh), [uv](https://docs.astral.sh/uv/), and Claude Code or Codex.

```bash
git clone https://github.com/yuboooo/localcut.git && cd localcut
scripts/install.sh --app  # brew ffmpeg-full + uv, .venv, user area, models, agent skill, film engine, Mac app, `localcut doctor`
```

The skill is registered for every agent that is installed (`--agent claude|codex|both` to choose). Leave out
`--app` to skip the Mac app.

Agents: follow [INSTALL.md](INSTALL.md) (what to ask the user, how to verify, how to hand off).
Manual equivalent:

```bash
brew install ffmpeg-full uv          # ffmpeg-full: libass (subtitles), zimg (HDR), VideoToolbox
uv venv --python 3.12 .venv && VIRTUAL_ENV=$PWD/.venv uv pip install -e ".[dev]"
.venv/bin/localcut config init-user  # ~/.config/localcut starter files
mkdir -p ~/.local/bin && ln -sfn "$PWD/.venv/bin/localcut" ~/.local/bin/localcut   # ~/.local/bin must be on PATH
mkdir -p ~/.claude/skills && ln -sfn "$PWD/skill" ~/.claude/skills/localcut     # Claude Code
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills" && ln -sfn "$PWD/skill" "${CODEX_HOME:-$HOME/.codex}/skills/localcut"   # Codex
localcut doctor                      # checks ffmpeg features, MLX GPU, models, fonts
(cd app && swift build -c release --product localcut-engine)   # the film engine (macOS 26 + Xcode)
app/build.sh --install               # optional: the Mac app → ~/Applications/localcut.app (includes the engine)
```

The **film engine** (`localcut-engine`) renders exactly what the Mac app previews. Without it (older macOS, no
Xcode) `localcut render` falls back to an ffmpeg pipeline that looks almost the same (`tools.renderer`).

`ffmpeg-full` is keg-only: it does not replace a regular `ffmpeg`. localcut finds it automatically
(`tools.ffmpeg_dir = "auto"`). Models (~6 GB) download from Hugging Face on first use, or ahead of time:
`hf download Qwen/Qwen3-ASR-1.7B && hf download Qwen/Qwen3-ForcedAligner-0.6B`.

## Quickstart

From the repository folder (the sample voice needs a Chinese system voice — the script says how to add one):

```bash
examples/quickstart/make_sample.sh                 # 30 s bilingual clip → ~/localcut-quickstart
localcut init ~/localcut-quickstart --style xiaohongshu-vlog
cp examples/quickstart/main.yaml ~/localcut-quickstart/edit/cuts/main.yaml && cd ~/localcut-quickstart/edit
localcut ingest                                    # transcribe + shots (cached)
localcut render --draft                            # plans cuts/main.yaml, renders renders/main/main-v001-draft.mp4
localcut verify                                    # report + cuts.jpg + captions.jpg for the newest render
localcut render --final && localcut verify         # renders/main/main-v002-final.mp4
localcut deliver                                   # → exports/localcut-quickstart-main-v002.mp4 + .fcpxml
localcut status
```

## Start your own project

In the Mac app: drop the folder on the window (or *File → New Project…*). The rest of this section is the
terminal workflow.

1. Put the footage for one video in a folder (files directly in it, no subfolders), e.g. `~/Movies/tokyo-trip/`.
2. In Claude Code or Codex, describe what you want:
   > *"Edit ~/Movies/tokyo-trip into a 2-minute Xiaohongshu vlog, landscape, bilingual subtitles, upbeat music."*
3. The agent then:
   - creates `~/Movies/tokyo-trip/edit/` — every output goes there, **your footage is never modified**;
   - transcribes and detects shots (it tells you how long that will take);
   - explains its plan in plain language (clips, order, length) and **waits for your OK**;
   - renders a 720p draft (`edit/renders/main/main-v001-draft.mp4`), checks it itself (`localcut verify`), then
     asks you to watch it.
4. Review: `cd ~/Movies/tokyo-trip/edit && localcut review` opens the review app. Press **C** to comment at
   any moment, click **Approve** or **Request changes**, then tell the agent "done reviewing" — it reads your
   comments (`localcut feedback`) and makes the next version.
5. After you approve the draft: the final render (e.g. 4K). After you approve the final, `localcut deliver` puts the
   finished video, its DaVinci Resolve timeline and the cover in `edit/exports/` — the only folder you need to open.

Useful things to say: *"keep shooting order, never repeat a shot"* (remembered for future projects),
*"learn the style of these videos: …"* (creates your own style), *"continue the last project"*.

Without an agent, the same flow by hand:

```bash
localcut init ~/Movies/tokyo-trip --style xiaohongshu-vlog
cd ~/Movies/tokyo-trip/edit
localcut ingest                      # transcripts, shots, contact sheets
# write cuts/main.yaml (see below), optionally add music: localcut beats music/track.mp3 + [music] in project.toml
localcut plan && localcut render --draft && localcut verify
localcut review                      # watch, comment, approve
localcut render --final && localcut verify && localcut deliver
```

| Where | What |
|---|---|
| `<footage>/edit/` | everything for one project (see [Project layout](#project-layout)); finished videos in `edit/exports/` |
| `~/.config/localcut/` | yours across projects: preferences, your own styles, standing settings |
| `<repo>/` | the program — contains nothing personal |

## Commands

| Command | Purpose |
|---|---|
| `localcut doctor` | Check ffmpeg (libass, zscale, VideoToolbox), MLX, models, Python deps, fonts |
| `localcut init <videos_dir> [--style S]` | Create `<videos_dir>/edit/` with `project.toml`, `project.md`, `cuts/main.yaml`, `README.md` |
| `localcut status` | Cuts, renders (current / outdated / verified / exported), deliverables, open comments, disk use |
| `localcut ingest [--skip-scenes]` | Transcribe all sources, detect shots, build `work/takes_packed.md` (all cached) |
| `localcut pack` | Rebuild `work/takes_packed.md` from the transcripts |
| `localcut transcribe <video> [--language zh]` | One file |
| `localcut scenes <video\|dir>` | Shots + frames + contact sheets (proxy-accelerated) |
| `localcut beats <music>` | Tempo, beats, downbeats, energy sections (+ PNG) |
| `localcut plan [--cut C]` | `cuts/<C>.yaml` → EDL; flags repeated shots and out-of-order shots. `C` defaults to `main` |
| `localcut subs [--cut C]` | EDL → subtitles (runs automatically before render) |
| `localcut render --draft` / `--final` `[--cut C]` | → `renders/<C>/<C>-v<NNN>-<draft\|final>.mp4` with settings from `project.toml` (`--no-music`, `-o`, `--renderer auto\|native\|ffmpeg` …) |
| `localcut verify [<render>]` | Self-check report + images (default: the newest render) |
| `localcut deliver [--cut C] [--render NAME] [--allow-draft] [--force]` | Approved, verified final → `exports/<project>-<C>-v<NNN>.mp4` + `.fcpxml` (`--force`: even if unverified / failing) |
| `localcut sheet [--cut C]` | Cut sheet of the current plan (each render also keeps its own) |
| `localcut export fcpxml [--cut C \| --render NAME]` | Working Resolve / Final Cut timeline (original media, speed, freeze, volume) |
| `localcut cover <video> --at T --title … [--size WxH] [-o FILE]` | A cover option from a frame, with title → `covers/<project>-cover.jpg` (3:4 by default); pick it in the app, `deliver` embeds it |
| `localcut timeline <video> <t0> <t1>` | Filmstrip + waveform of a range |
| `localcut grade <in> -o <out>` | Apply a grade to a clip |
| `localcut clean [--renders] [--yes]` | Free disk: regenerable clips, proxies, temp; `--renders` also superseded drafts. Dry run without `--yes` |
| `localcut migrate [--yes]` | Move a 0.1 project (flat `edit/`) into the current layout. Never deletes. Dry run without `--yes` |
| `localcut status --brief [--quiet-outside]` | A few lines for an agent: is the footage ready, what is pending, what to do next (the Mac app sends it with every message; `--quiet-outside` prints nothing outside a project, for global hooks) |
| `localcut open [<folder>]` | Open a project (or a footage folder) in the Mac app |
| `localcut app serve` | The Mac app's backend (JSON lines on stdin/stdout; see `src/localcut/app_api.py`) |
| `localcut review [--port 8765]` | Local web review app (loopback only) — see below |
| `localcut feedback [--done ID…] [--all] [--json]` | Comments and approvals left in the web review app (the agent's inbox) |
| `localcut config show [--explain] [--json]` | Merged settings, and which layer set each one |
| `localcut config paths` | Where defaults, user area, styles and project files live |
| `localcut config init-user` | Create the user area `~/.config/localcut/` with starter files (never overwrites) |
| `localcut style list` | Built-in and user styles |
| `localcut style new <name> [--from <videos…>]` | Create a user style, or learn one from reference videos |

## Configuration

All settings live in TOML files. Layers, later wins:

| # | Layer | File | Holds |
|---|---|---|---|
| 1 | Built-in defaults | `src/localcut/config.py` (`DEFAULTS`) | Everything has a default |
| 2 | Style(s) | `styles/<name>.toml` (built-in) or `~/.config/localcut/styles/<name>.toml` (user) | Grades, subtitle styles, music levels, loudness |
| 3 | User config | `~/.config/localcut/config.toml` | Your standing settings (e.g. `rules.chronological = true`) |
| 4 | Project | `<videos_dir>/edit/project.toml` | This film: output format, music, credits, style |

`localcut config show --explain` prints every key with its source; `--json` gives the same for a settings UI.

### The user area — `~/.config/localcut/`  (override with `LOCALCUT_HOME`)

Everything personal lives here, **never in the repository**:

```
~/.config/localcut/
├── config.toml        standing settings
├── preferences.md     your editing taste in plain language (agents read it on start)
├── styles/            your own styles — shadow built-in styles of the same name
│   ├── <name>.toml    settings
│   └── <name>.md      rationale / style card
└── references/        analyses of reference videos used to learn a style
```

Built-in `styles/` contains only generic, sourced platform knowledge (currently `xiaohongshu-vlog`) and the
templates `_template.toml` / `_template.md`. Learn a style from creators you like:

```bash
localcut style new my-favourite --from ref1.mp4 ref2.mp4
# measures shot lengths, speech density, loudness, frame grids → ~/.config/localcut/styles/my-favourite.md
```

### `project.toml` (example)

```toml
[project]
name = "tokyo-trip"                       # ASCII name used in exported file names
style = "xiaohongshu-vlog+my-favourite"   # styles merge left to right
videos_dir = ".."

[output]
orientation = "landscape"   # landscape | portrait
resolution  = 2160          # 1080 | 2160
fps         = "60000/1001"
codec       = "hevc"        # h264 | hevc (Main10, 10-bit)
bitrate_mbps = 100
cover       = "covers/cover-1.png"   # embedded in the exported video; cover_intro = true also opens the film on it

[tools]
renderer    = "auto"        # auto | native (the film engine: export = preview) | ffmpeg (fallback pipeline)

[rules]
chronological   = true      # warn when segments are out of shooting order
no_repeat_shots = true      # error when a source range is used twice

[music]
file = "music/track.mp3"    # license recorded in music/LICENSE.md
bed_db = -14                # level with nobody talking
duck_db = -26               # under speech (driven by the transcript, not a sidechain)
bpm = 0                     # measured tempo: replaces the detected beat grid (set with first_downbeat)
first_downbeat = 0          # seconds into the song of a real bar start (used with bpm)
downbeat_shift = 0          # bars sound off by N beats (cuts land on beat 3)? move "beat 1" by N (0–3)

[credits]
filmed_by = ["…"]
```

## Cut lists

`cuts/<cut>.yaml` — one file per version of the film (`main.yaml`, `short.yaml`, `long.yaml` …; `--cut <name>`
picks one, `main` is the default). One entry per segment, in output order. Times are **source** seconds.

```yaml
grade: base                      # default grade preset (from the style)
segments:
- src: "0042"                    # file stem, or the shooting-counter suffix of DJI_..._0042_D.MP4
  in: 213.6
  out: 215.3
  type: dialogue                 # dialogue | broll | fixed
  label: "intro — greeting"
  subs: [[214.0, 214.8, "大家好！", "Hi everyone!"]]      # [src_t0, src_t1, Chinese, English]
- src: IMG_0001
  in: 0.2
  out: 8.3
  type: broll                    # end snaps to the music grid, never past max_out
  max_out: 8.45
  anchor: true                   # must start on a bar
  gain_db: -8
  captions:
  - {style: Title, text: "Title\\N{\\fs32}SUBTITLE", at: 0.3, dur: 3.6, fade: [500, 400]}
- src: IMG_0002
  in: 1.0
  out: 8.2
  type: fixed
  fit: blur                      # vertical clip in a 16:9 timeline: blur | black (bars) | crop
  gain_db: 14                    # boosted ambience gets a limiter automatically
  quiet_music: true              # hold the music bed down (e.g. to hear wildlife)
```

Other fields: `speed`, `mute`, `hold` (freeze last frame, s), `bars` (b-roll of exactly N bars), `grade`
(preset name or raw ffmpeg filter), `overlays` — graphics on top of the segment:
`[{file: work/overlays/<name>, at: 0.5, dur: 2.0, fps: 30}]` (`file` is a PNG or a folder of PNG frames
`0001.png …`, `at` seconds after the segment starts, `dur` defaults to the rest of the segment), and `zoom` —
camera moves inside a shot (punch in on a detail, pan, pull back): keyframes `[t, cx, cy, scale]`, e.g.
`zoom: [[0, 0.5, 0.5, 1], [1.2, 0.72, 0.3, 2.2], [3, 0.72, 0.3, 2.2], [3.8, 0.5, 0.5, 1]]` (`t` seconds into the
shot, `cx`/`cy` the point to centre as a fraction of the frame, `scale` ≥ 1; eased between keyframes). Ideal for
screen recordings. Preview and render both apply it; the FCPXML timeline does not carry it yet. `window: work/windows/<name>` puts the
shot in a rounded window on a designed backdrop (launch-video look): the folder holds `frame.png` (the backdrop,
1920×1080, with a transparent window hole, its shadow and edge baked in) and `window.json` `{"rect": [x, y, w, h]}`
(the hole, in 1920×1080 pixels). Caption styles: `Sub`, `SubEN`, `Title`, `Day`, `Genre`, `Quote`,
`Credits`, `End` (override in a style's `[subtitles.styles.<Name>]`).

How planning works:
- **dialogue** may extend into the pause after it (never into the next word) or start a little earlier (never
  into the previous word) so that the next *anchored* segment starts exactly on a bar;
- **broll** ends snap to the nearest beat (or to a bar start when the next segment is anchored);
- every segment is quantized to whole frames, so the rendered timeline equals the EDL timeline;
- rules from config are checked (repeats, shooting order — DJI times from file names, iPhone from QuickTime metadata).

## Project layout

```
<videos_dir>/                    your footage — read-only, never modified
└── edit/
    ├── README.md                what each folder is (written by `localcut init`)
    ├── project.toml  project.md settings and notes for this film
    ├── cuts/                    cut lists: main.yaml, short.yaml …
    ├── music/                   tracks + LICENSE.md
    ├── covers/                  cover images to choose from (the chosen one: [output] cover)
    ├── exports/                 ★ deliverables only: <project>-main-v004.mp4, .fcpxml, cover
    ├── renders/
    │   └── main/
    │       ├── main-v001-draft.mp4  main-v002-draft.mp4  main-v004-final.mp4  …
    │       └── .meta/<render>/   edl.json (the exact cut), verify/ (report, images), cut_sheet.md
    ├── review/                  feedback.json, review.json (web review app)
    └── work/                    derived, regenerable — you never need to open it
        ├── transcripts/  scenes/  takes_packed.md  scenes_packed.md  beats/
        ├── plans/<cut>/          edl.json, subs.ass
        ├── overlays/<name>/      graphics as transparent PNG frames (cut-list `overlays`)
        ├── app/                  Mac app state: context.json (playhead, shot, drawing — read by the agent),
        │                         accepted-<cut>.json (last reviewed cut list), prep.json (footage preparation),
        │                         agent (this project's agent choice), waveforms/, drawings/
        └── clips/  proxies/  tmp/   ← removed by `localcut clean`
```

Naming rules:
- Renders are `<cut>-v<NNN>-<draft|final>[-nomusic].mp4`. The number goes up with every render of that cut and
  files are never overwritten, so a higher number is always newer. `localcut status` marks each as
  current / outdated (the cut changed since), verified, and exported.
- `exports/` only ever contains what `localcut deliver` and `localcut cover` put there.
- Every generated name is English / ASCII. The film itself (subtitles, titles, notes) can be in any language.
  Set `[project] name` for the name used in `exports/`; the default is the footage folder's name.

Projects made with 0.1 (everything flat in `edit/`): `localcut migrate` shows the moves, `--yes` applies them.
Unknown files are moved to `edit/_legacy/`, nothing is deleted.

## Mac app

`app/` is a native macOS app (SwiftUI + AVFoundation, macOS 26) — the simplest way to edit. Build and install it
once (`scripts/install.sh --app` does the same):

```bash
app/build.sh --install            # → ~/Applications/localcut.app   (needs Xcode)
localcut open                     # open the current project in it (or drop a folder on the window)
```

```
 ┌── Script ──────┐ ┌──────────── preview (instant) ────────────┐ ┌── Claude Code / Codex ──┐
 │ [thumb] shot   │ │   subtitles, titles, graphics drawn live  │ │ your own agent, in this │
 │  “subtitle”    │ │                                      [⤢]  │ │ project's folder        │
 │ [thumb] shot … │ └───────────────────────────────────────────┘ │                         │
 │                │  ▶ ⏪ ⏩  ✂   zoom ─────○          ⤢             │                         │
 │                │  [subs][picture][sound][music]  timeline       │                         │
 │                │  ✨ 2 of 5 · Shorter by 1.2 s  ‹ ›  Undo  Keep   Apply 4 of 5           │
 │                │  ✎ [ Tell Claude what to change here …   ] ⬆   │                         │
 └────────────────┘                                                └─────────────────────────┘
```

- **New project** — drop a footage folder on the window. It opens at once with every clip on the timeline in
  shooting order; the footage (speech, shots) is prepared in the background with progress and time left, and keeps
  going if you quit the app.
- **Your agent, inside the app** — Claude Code or Codex runs in the right-hand panel, in the project folder. Type in
  the bar under the film ("cut this shorter", "add a reaction here") or press the pen and draw on the frame first;
  the message carries the playhead, the shot and the drawing (`work/app/context.json`). Choose the agent in
  *Project Settings…* (⌘,, with a project open): a default for all projects, or one per project — or click the
  agent's name at the top of the panel. With none installed, the panel shows how to install one.
- **Review, one change at a time** — when the agent edits the cut list, the app shows what changed shot by shot:
  ‹ › to step (⌘[ ⌘]), each change plays, **Keep** (⌘Y) or **Undo** (⌘⌫), Before / After to compare, **Apply**
  (⌘↩). Undecided changes are kept.
- **Timeline** — subtitles, picture (thumbnails), sound (waveform) and music tracks. Drag an edge to trim (a live
  two-up shows the frames at the cut), drag a shot to reorder, ⌘B splits at the playhead, ⌫ deletes, right-click
  for speed / sound / framing, double-click a subtitle to edit it; pinch or ⌘+/⌘− to zoom. The timeline follows
  the playhead and scrolls on its own when you scrub past an edge.
- **Instant preview = the export** — the cut plays straight from your original footage through the same film
  engine that renders the export: speed, freezes, vertical clips, zoom / window shots, the style's colour (a 3D LUT
  baked from its grade, plus its grain / denoise / sharpening), graphics, and subtitles / titles rendered by libass from the same `.ass` (cached
  per line; only what changed is re-rendered), with the same music ducking. No rendering while you edit. Space / K play,
  J / L and ⌘← / ⌘→ skip 2 s. **Full screen** with ⇧⌘F or the ⤢ button; there, K / J / L and ← / → (5 s), Esc or F
  to leave.
- **Draw** (⌘D) on the frame to show the agent what you mean; **⌥⌘I** shows / hides the agent panel.
- **Script** — the film as a list of shots with their words. Click a subtitle to edit it; after you change a
  Chinese line, *Update English* asks your agent to fix the translation. Lines whose text doesn't match the audio
  are flagged.
- **Styles** — *Style Library* (⇧⌘L): every style with a before/after on your own footage, its description and
  settings; create or change one with your agent.
- **Undo / redo** (⌘Z / ⇧⌘Z) for every change, version history, **Export** (⌘E) renders the full-quality video,
  checks it, and puts it in `exports/` with a DaVinci Resolve timeline. **Cover**: pick one of the images in the project's
  `covers/` (ask your agent for options — new ones show up by themselves), the current frame, or none; it is embedded in
  the video (Finder, Quick Look, AirDrop show it before playing) and saved next to it for uploads; optionally the film
  also opens on it for 0.5 s, for chat apps that show the first frame. If the self-check fails, the sheet lists why
  (with the setting to change when it's a rule you break on purpose) and offers *Export Anyway*.

How the agent knows where things stand: before every message the app runs `localcut status --brief` and hands the
result to the agent (footage ready or still preparing, pending review, next steps). For Claude Code this is a hook
the app adds to its own session only. For Codex it is a hook in `~/.codex/hooks.json` that the app offers to add
(`$CODEX_HOME/hooks.json` if set; you agree once, Codex then asks you to trust it via `/hooks`); it prints nothing
outside localcut projects.

The app holds no editing logic: it talks to a resident `localcut app serve` process — see `src/localcut/app_api.py`.

## Review app (web)

For the terminal workflow (no Mac app needed): `localcut review` opens a local web app — one screen, one thing
to do at a time:

```
 [ Short | Long ]   ★ Final 3   Draft 2   Draft 1          ← versions of the film
 ┌──────────────────────────────────────────────┐
 │                  video player                │
 └──────────────────────────────────────────────┘
 [shot][shot][shot][shot][shot] …        🗑      ← the story: drag to reorder, drag to the bin to remove
 ┌──────────────────────────────────────────────┐
 │ Draft 2 · 2:43 · ✓ checked                    │  ← the next step, as one button
 │ [👍 Looks good — make the final] [✎ Add note] │
 └──────────────────────────────────────────────┘
```

- **Watch** the newest version; click a shot in the strip to jump to it.
- **Rearrange** by dragging shots, or drag one to the bin → *Save & make a new draft*. The app rewrites
  `cuts/<cut>.yaml` (previous version kept in `work/tmp/cut-history/`), renders and checks the draft itself.
- **Notes** for anything creative ("this joke needs the reaction"): pause, press **C**, type. The app then gives
  you one sentence to paste to your agent, which reads the notes (`localcut feedback`) and makes the next draft.
- **Make the final** / **Approve & export** run `localcut render --final` + `verify` and `localcut deliver` in the
  background; the result lands in `exports/`, with *Show in Finder*.
- **Footage** and **Settings** open as panels; ＋ **New project** picks a folder and scans it.

Feedback is stored in `edit/review/feedback.json` and approvals in `edit/review/review.json`.

Security model: listens on loopback only (`127.0.0.1` / `::1`; other addresses are refused — use
`ssh -L 8765:127.0.0.1:8765 <mac>` to view from another machine); Host-header allowlist (DNS-rebinding
protection); same-origin checks on every write; files are served only from fixed locations inside `edit/`;
strict Content-Security-Policy with no inline script; all project data rendered as text. No accounts — the
loopback bind is the boundary for this single-user tool. No build step and no JavaScript dependencies.

## Using it with an agent

localcut works with **Claude Code** and **Codex**. `scripts/install.sh` registers the skill for each one that is
installed: `~/.claude/skills/localcut` and `$CODEX_HOME/skills/localcut` (default `~/.codex`) → `<repo>/skill`. Then open your agent
anywhere and describe the video you want, e.g. *"edit the footage in ~/Movies/trip into a 2-minute Xiaohongshu
vlog, landscape, with subtitles"*. The agent inits the project, ingests, proposes a plan and waits for your OK —
or open the project in the Mac app, where the same agent runs next to the film.

The skill (`skill/SKILL.md`) gives the agent the tool reference, the mandatory workflow (never touch sources;
plan → approval → draft → verify → show; record preferences in the right layer), and editing craft.
Step-by-step checklists per job type live in `skill/sops/`.

## Credits: what we used, what we changed, what we wrote

### Open-source projects and assets we build on

| Project | License | How it is used |
|---|---|---|
| [browser-use/video-use](https://github.com/browser-use/video-use) @ `43cfc56` | MIT | **Origin of this codebase.** Several modules and the skill text were copied and then modified (see below). Copyright notice kept in `docs/LICENSE.video-use.txt`. |
| [moona3k/mlx-qwen3-asr](https://github.com/moona3k/mlx-qwen3-asr) 0.4.4 | Apache-2.0 | Dependency: MLX implementation of Qwen3-ASR and its forced aligner. Not modified. |
| [Qwen/Qwen3-ASR-1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B), [Qwen3-ForcedAligner-0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B) | Apache-2.0 | Speech recognition and word alignment models (fp16, unquantized). |
| [PySceneDetect](https://github.com/Breakthrough/PySceneDetect) | BSD-3-Clause | Shot detection. |
| [librosa](https://github.com/librosa/librosa) | ISC | Beat / downbeat / section analysis, spectrograms. |
| [jieba](https://github.com/fxsjy/jieba) | MIT | Chinese word segmentation (character timestamps → words). |
| [FFmpeg](https://ffmpeg.org) (Homebrew `ffmpeg-full`) | LGPL/GPL | All decoding, filtering, encoding (VideoToolbox), libass subtitles. Called as an external program. |
| NumPy, Pillow, OpenCV, Matplotlib, PyYAML, huggingface_hub | BSD / HPND / Apache-2.0 / PSF / MIT | Numerics, images, plotting, config, model download. |

Ideas (no code copied) came from [nateherkai/herk-edit-kit](https://github.com/nateherkai/herk-edit-kit)
(numeric style-guide format) and [jasonc00person/claude-copy-style](https://github.com/jasonc00person/claude-copy-style)
(style cards learned from reference videos). Platform advice in `styles/xiaohongshu-vlog.md` is credited inline.

### Taken from video-use — and how we changed it

| localcut file | video-use origin | Changes |
|---|---|---|
| `transcribe.py` | `helpers/transcribe.py` | **Rewritten.** ElevenLabs upload replaced by on-device Qwen3-ASR-1.7B + forced aligner; same word-level JSON schema so downstream code is unchanged. Pause-based splitting (fixes dropped Chinese sentences in mixed zh/en audio — the model picks one language per call); edge-word repair (aligner pinned first/last words to silence); jieba word merging; punctuation re-attachment; silent / no-audio sources cached as empty; configurable. |
| `transcribe_batch.py` | `helpers/transcribe_batch.py` | No API key; one shared GPU model. |
| `render.py` | `helpers/render.py` | **Extended** (≈800 → ≈1100 lines). VideoToolbox H.264/HEVC Main10, 4K, bitrate-controlled deliverable; per-segment speed / gain / freeze / mute / grade; blurred-fill for mismatched orientation; ASS subtitles passed through with their own styles; CJK-aware caption joining and punctuation; music bed with transcript-driven ducking and "quiet" spans; limiter on boosted segments and after loudness normalization; exact frame counts per segment. Bugs fixed: sources without an audio track desynced every later segment; segment rounding drifted subtitles by ~0.7 s over 48 cuts. |
| `pack.py` | `helpers/pack_transcripts.py` | Renamed; wording. |
| `timeline_view.py` | `helpers/timeline_view.py` | CJK-capable font for word labels. |
| `grade.py` | `helpers/grade.py` | VideoToolbox encoder. |
| `skill/SKILL.md` | `SKILL.md` | Principles, hard rules, cut craft, grading, animation and anti-pattern sections adapted; tooling, configuration, workflow and memory rules rewritten for localcut. |
| `tests/test_render_*.py` | `tests/` | Pointed at the package; unchanged otherwise (26 tests). |

### Written for localcut

| File | What it does |
|---|---|
| `cli.py` | Single `localcut` command: doctor, init, ingest, render/export wrappers that read config, config/style management |
| `app_api.py`, `cutdiff.py` | The Mac app's backend (`localcut app serve`): state, instant-preview plans, saves with history, per-shot diff / resolve for review, project creation and background footage preparation, style library |
| `review/` | The local web review app (`localcut review`) |
| `app/` | The native Mac app (SwiftUI): editor, timeline, embedded agent terminal (SwiftTerm), review, full-screen preview |
| `config.py` | Layered configuration with provenance; user area; ffmpeg discovery |
| `planner.py` | cut list → frame-exact, music-synced EDL; repeat and shooting-order checks |
| `layout.py`, `manage.py` | Project folder layout and naming; `status`, `deliver`, `clean`, `migrate` |
| `verify.py` | Render self-check: segments, duration drift, A/V, pops, loudness, levels, bar alignment, contact sheets |
| `scenes.py` | Proxy-accelerated shot detection, dense frames for long takes, contact sheets |
| `beats.py` | Tempo, beats, downbeats, energy sections |
| `subtitles.py` | Styled ASS: bilingual subtitles, titles, section / credit cards, readable halo |
| `export_fcpxml.py` | FCPXML 1.10 with time remaps (speed, freeze), volume, notes, source timecode |
| `sheet.py`, `cover.py`, `styles.py` | Cut sheets, covers, style creation / learning from references |
| `styles/xiaohongshu-vlog.*`, `skill/sops/` | Sourced platform style, step-by-step SOP |
| `tests/test_localcut.py`, `examples/quickstart/` | Tests for new modules; runnable sample |

## Limitations

- The agent cannot hear: music taste and subtle audio are judged by measurement plus the user's ears.
- ASR can mishear (especially distant speech, synthetic voices); dialogue subtitles should be read by a person.
- Platform rules in `styles/xiaohongshu-vlog.md` are from creator advice; official guidelines were not verifiable.
- No speaker diarization by default (pyannote integration exists upstream but needs a Hugging Face token).
- 4K renders take ~20–30 min for a 3-minute film on an M-series Pro chip.

## Roadmap

See [TODO.md](TODO.md) — audio understanding (the agent cannot listen yet), transcription timing, pipeline
speed-ups, more platform styles, CI and packaging (a signed Mac app). Contributions welcome.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) — dev setup, ground rules (local-first, never touch footage, loopback-only
review app, docs updated in the same change), and how to propose a platform style. Good starting points:
[TODO.md](TODO.md). Agents working on this repo: read [AGENTS.md](AGENTS.md).

## License

MIT (see `LICENSE`). Portions derived from video-use © 2026 Browser Use, MIT — see `docs/LICENSE.video-use.txt`.
Models and dependencies keep their own licenses (table above).
