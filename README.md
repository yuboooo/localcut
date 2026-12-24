# localcut

**Local-first, conversation-driven video editing for Apple Silicon.**
Describe the video you want; your own AI agent (Claude Code or Codex) reads your footage, cuts it, checks its own
work, and delivers a master plus a DaVinci Resolve timeline. Media processing runs on your Mac. Your chosen agent may send context (including any frames, audio or text it reads) to its provider. Check its data settings before sharing project material.

https://github.com/user-attachments/assets/19c863af-8da2-44d7-8091-8462407033ce

*This video was edited with localcut, in the Mac app with its agent panel (music: Mixkit, free license).*

Two ways to use it:

| | **Mac app** (recommended) | **Agent in a terminal** |
|---|---|---|
| What | A native editor: instant preview, script, timeline — and your agent in a side panel. Every change it makes is shown shot by shot for you to keep or undo. | Talk to your agent anywhere; it drives the `localcut` commands and renders drafts. Watch them in any player and tell the agent what to change. |
| Needs | macOS 26 (DMG) | macOS 26 + Xcode |
| Start | [Mac app](#mac-app) | [Start your own project](#start-your-own-project) |

Both need an agent: [Claude Code](https://docs.anthropic.com/en/docs/claude-code) or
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

**Source install:** clone the repo and tell your AI agent *"read INSTALL.md and install localcut"* —
or run `scripts/install.sh` yourself. Then, in any folder: *"edit the footage in ~/Movies/trip into a 2-minute vlog."*

> Status: 0.6.3, tested on real multi-clip 4K footage (action camera + phone, mixed zh/en dialogue)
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
8. [Mac app](#mac-app)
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

Describe the film you want. Your agent chooses what to inspect and how to tell the story. A request to make
a film is enough for a reviewable first cut. Ask for ideas first if you want to discuss the direction before
editing. In the app, the live preview is the draft. An edit request alone never authorizes delivery.

## Install

For the prebuilt Mac app, look for the arm64 DMG on [Releases](https://github.com/yuboooo/localcut/releases/latest). It includes Python, the film engine and the full Homebrew FFmpeg build. Install and sign in to your editing agent separately. See [installation and migration](INSTALL.md) before switching from source. Until a signed DMG is available, use the source instructions below.

### Source requirements
- Apple Silicon Mac (M1 or later) with **macOS 26** or later — the film engine is built on the macOS 26 SDK.
- **Xcode** (from the App Store, free) to build the film engine and the Mac app: `swift` must work in Terminal.
- ~10 GB free disk (speech models ~6 GB), [Homebrew](https://brew.sh), [uv](https://docs.astral.sh/uv/).
- An agent: [Claude Code](https://docs.anthropic.com/en/docs/claude-code) or [Codex](https://developers.openai.com/codex/cli).

Older Macs / macOS versions are not supported (since 0.5 there is one renderer, the film engine).

```bash
git clone https://github.com/yuboooo/localcut.git && cd localcut
scripts/install.sh --app  # brew ffmpeg-full + uv, .venv, user area, models, agent skill, film engine, Mac app, `localcut doctor`
```

The skill is registered for every agent that is installed (`--agent claude|codex|both` to choose). Leave out
`--app` to skip the Mac app.

The installed app checks GitHub for stable releases at startup and asks before installing.
Use **localcut → Software Update** to opt into automatic installs or switch to manual checks.
See [Updating](INSTALL.md#updating) for CLI upgrades, rollback and the one-time upgrade from older builds.

Agents: follow [INSTALL.md](INSTALL.md) (what to ask the user, how to verify, how to hand off).
Manual equivalent:

```bash
brew install ffmpeg-full uv          # ffmpeg-full: libass (subtitles), zimg (HDR), loudness
uv venv --python 3.12 .venv && VIRTUAL_ENV=$PWD/.venv uv pip install -e ".[dev]"
.venv/bin/localcut config init-user  # ~/.config/localcut starter files
mkdir -p ~/.local/bin && ln -sfn "$PWD/.venv/bin/localcut" ~/.local/bin/localcut   # ~/.local/bin must be on PATH
mkdir -p ~/.claude/skills && ln -sfn "$PWD/skill" ~/.claude/skills/localcut     # Claude Code
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills" && ln -sfn "$PWD/skill" "${CODEX_HOME:-$HOME/.codex}/skills/localcut"   # Codex
localcut doctor                      # checks ffmpeg features, MLX GPU, models, fonts
(cd app && swift build -c release --product localcut-engine)   # the film engine (required)
app/build.sh --install               # the Mac app → ~/Applications/localcut.app (includes the engine)
```

The **film engine** (`localcut-engine`, Swift: AVFoundation + Core Image + VideoToolbox) draws the Mac app's preview
and renders every video, so what you see is what you export. `localcut render` needs it; `localcut doctor` checks it.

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
   - uses available footage, local analyses and confirmed preferences to shape a first cut;
   - saves useful observations and story choices along the way, or stops at ideas if that was your request;
   - renders a 720p draft (`edit/renders/main/main-v001-draft.mp4`), checks it itself (`localcut verify`), then
     asks you to watch it.
4. Watch the draft in any player (QuickTime: `open edit/renders/main/main-v001-draft.mp4`) and tell the agent
   what to change, with times if you like — *"at 0:42 cut the second laugh, the title shot 2 s longer"*. The cut
   sheet next to each render (`renders/main/.meta/<render>/cut_sheet.md`) lists every shot with its subtitles.
5. When you say the draft is good: the final render (e.g. 4K). When you approve the final, `localcut deliver` puts the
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
open renders/main/main-v001-draft.mp4   # watch; change cuts/main.yaml, then plan + render again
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
| `localcut update` | Show the installed version and last check offline with `--status`. Check and confirm a source upgrade with no flags. Use `--check --json` for automation, `--install SHA` for an approved release `--rollback` to download the previous release or `--downgrade X.Y.Z` to rebuild an older version |
| `localcut doctor` | Check ffmpeg (libass, zscale, VideoToolbox), MLX, models, Python deps, fonts |
| `localcut init <videos_dir> [--style S]` | Create `<videos_dir>/edit/` with `project.toml`, `project.md`, `cuts/main.yaml`, `README.md` |
| `localcut status` | Cuts, renders (current / outdated / verified / exported), deliverables, open comments, disk use |
| `localcut ingest [--skip-scenes] [--skip-audio]` | Transcribe, detect shots, cache sound levels and build reading views. Skipping sound levels preserves transcription |
| `localcut pack` | Rebuild `work/takes_packed.md` from the transcripts |
| `localcut transcribe <video> [--language zh]` | One file |
| `localcut scenes <video\|dir>` | Shots + frames + contact sheets (proxy-accelerated) |
| `localcut beats <music>` | Tempo, beats, downbeats, energy sections (+ PNG) |
| `localcut plan [--cut C]` | `cuts/<C>.yaml` → EDL; flags repeated shots and out-of-order shots. `C` defaults to `main` |
| `localcut subs [--cut C]` | EDL → subtitles (runs automatically before render) |
| `localcut render --draft` / `--final` `[--cut C]` | → `renders/<C>/<C>-v<NNN>-<draft\|final>.mp4` with settings from `project.toml`, drawn by the film engine (`--no-music`, `--no-subtitles`, `-o` …) |
| `localcut verify [<render>]` | Self-check report + images (default: the newest render) |
| `localcut deliver [--cut C] [--render NAME] [--allow-draft] [--accept-rules] [--force]` | The newest verified final (or `--render NAME`) → `exports/<project>-<C>-v<NNN>.mp4` + `.fcpxml` (`--accept-rules`: although a cut-list rule such as a reused shot is broken; `--force`: even if unverified / failing) |
| `localcut sheet [--cut C]` | Cut sheet of the current plan (each render also keeps its own) |
| `localcut export fcpxml [--cut C \| --render NAME]` | Working Resolve / Final Cut timeline (original media, speed, freeze, volume) |
| `localcut cover <video> --at T --title … [--size WxH] [-o FILE]` | A cover option from a frame, with title → `covers/<project>-cover.jpg` (3:4 by default); pick it in the app, `deliver` embeds it |
| `localcut moments --cut main` | Find cut-list spans with no cached frame inside the source interval |
| `localcut moments --audio [--source ID] [--limit 3]` | Local sound changes and transcript overlap, in source seconds |
| `localcut evidence SOURCE --start 4 --end 8 [--frames 12]` | Timestamped contact sheet and listening copy (up to 30 seconds, 1–24 frames) |
| `localcut insights list` / `localcut insights inspect --source FILE --start S --end E` | Browse coverage or inspect up to 30 seconds of cached frame paths and aligned words |
| `localcut insights put` / `localcut insights search [TEXT]` / `localcut insights remove ID --yes` | Write JSON observations from stdin, find literal text, or remove one observation |
| `localcut story list` / `localcut story show NAME` / `localcut story put NAME` / `localcut story remove NAME --revision REV` | Manage outlines. Put accepts `--cut C` or `--shared`. Supply the current revision for changes |
| `localcut taste active` / `localcut taste list` / `localcut taste propose` / `localcut taste confirm --yes` | Review evidence-backed suggestions. Decision commands also include edit, reject and forget |
| `localcut feedback [--cut main] [--limit 20]` | Read recent app decisions and saves as JSON |
| `localcut feedback --history` | Inspect recent decisions, saved alternatives, deliveries and a review fingerprint |
| `localcut feedback --reviewed FINGERPRINT` | Mark that exact evidence as considered. Leaves cuts and preferences unchanged |
| `localcut reflect --show` | Read the current optional background note without a model call |
| `localcut timeline <video> <t0> <t1>` | Filmstrip + waveform of a range |
| `localcut grade <in> -o <out>` | Apply a grade to a clip |
| `localcut clean [--renders] [--yes]` | Free disk: regenerable clips, proxies, temp; `--renders` also superseded drafts. Dry run without `--yes` |
| `localcut status --brief [--quiet-outside]` | Compact project data for agents. The global hook uses `--quiet-outside` to limit output to registered localcut projects |
| `localcut open [<folder>]` | Open a project (or a footage folder) in the Mac app |
| `localcut app serve` | The Mac app's backend (JSON lines on stdin/stdout; see `src/localcut/app_api.py`) |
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
display_name = "Tokyo Trip"               # optional project title, defaults to a readable folder label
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
  gain_db: 14                    # up to +24; applied as is (no per-shot limiter): keep the boosted peak under 0 dBFS
  quiet_music: true              # hold the music bed down (e.g. to hear wildlife)
```

Preview and export use the source orientation for phone footage. Check older projects for manually rotated overlays before removing any workaround. At the end of playback, the last shot remains the current shot.

To keep a speaker's voice while showing another shot, add `cutaways` to the speaking segment.

```yaml
  cutaways:
    - {src: "0043", in: 5.0, at: 0.0, dur: 0.8, fit: crop}
    - {src: "0042", in: 8.0, at: 1.0, dur: 0.5}
```

Each insert plays at normal speed. `in` is source time. `at` and `dur` are output seconds relative
to the parent, including any speed change or hold. Both edges snap to project frames. List inserts
in order, without overlaps, within the planned shot and the available media. Gaps show the parent.
The optional `grade` (defaults to the cut's grade), `fit` and `zoom` apply to the insert alone.
The original audio, subtitles, music ducking and shot duration stay intact. Graphics sit above the picture.
FCPXML uses video-only connected clips referencing the originals. Grade and zoom stay local to LocalCut.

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
    └── work/                    analysis and app state (including local feedback history)
        ├── transcripts/  scenes/  takes_packed.md  scenes_packed.md  beats/
        ├── plans/<cut>/          edl.json, subs.ass
        ├── overlays/<name>/      graphics as transparent PNG frames (cut-list `overlays`)
        ├── app/                  Mac app state: context.json (playhead, shot, drawing — read by the agent),
        │                         accepted-<cut>.json (last reviewed cut list), prep.json (footage preparation),
        │                         prep-queue.json (revision checkpoints), reflection.json (optional agent note),
        │                         agent (this project's agent choice), waveforms/, drawings/
        └── clips/  proxies/  tmp/  evidence/  sound_maps/   ← removed by `localcut clean`
```

Naming rules:
- Renders are `<cut>-v<NNN>-<draft|final>[-nomusic].mp4`. The number goes up with every render of that cut and
  files are never overwritten, so a higher number is always newer. `localcut status` marks each as
  current / outdated (the cut changed since), verified, and exported.
- `exports/` only ever contains what `localcut deliver` and `localcut cover` put there.
- Every generated name is English / ASCII. The film itself (subtitles, titles, notes) can be in any language.
  Set `[project] name` for the name used in `exports/`; the default is the footage folder's name.

## Mac app

If a preview fails to load, playback stops. Check the message over the picture, correct the edit or reconnect the footage, then choose **Retry Preview**.

Cutaways play inside their parent shot in preview and export. Review them as a change to that shot.

Installation requires approval by default. On the first launch with this policy, previous automatic installs switch to Ask Before Installing. Manual checks stay manual. You can opt back in under Software Update.

The packaged app uses its own ffmpeg, ffprobe and ffplay. For macOS 26, use Beta 6 or newer. Beta 5 included libraries built for macOS 27. Set `tools.ffmpeg_dir` to override the backend tools. The packaged app shows LocalCut Setup once. Reopen it from **Help → Check Setup…** to check the film engine, FFmpeg capabilities, agent commands and speech model cache. The check runs locally without installing software or signing in. Choose Continue to dismiss it at any time.

The update window shows the version change, download size and highlights. Choose Install Update, Remind Me Later or Skip This Version. Cancel while downloading or review the restart prompt after preparation. Choosing Later at that point can still install the update on quit. Review highlights again under **Software Update → What’s New…**.

The DMG uses [Sparkle](https://sparkle-project.org/) to check at launch and verify signed updates. In **Software Update**, choose whether to approve installs (default), install automatically or check manually. Automatic updates can finish on quit. Save your work before restarting. The packaged app downloads a full disk image without rebuilding locally.

### Source app updates

Each launch checks GitHub in the background while the project opens, unless you select **Check Manually**.
The release and commit requests share a three-second deadline. If the check fails, the editor stays usable
offline. If you start working or the editor is busy, startup installation waits until a later launch. **Update & Restart** builds the release locally,
checks the app and dependencies, then reopens localcut. **Later** keeps the current version.
**Check for Updates…** refreshes immediately and lets you approve an install for the next launch without
interrupting your edit. Restart existing terminal agent sessions to load the new skill.

**localcut → Software Update** shows the installed version and last successful check. Offline status keeps
the original check time. Saved results never suppress the next launch check. Open **What’s New…** for offline highlights and a link to the full release.
After a managed upgrade those highlights appear once on launch. The version starting the update displays
progress, so upgrades from 0.6.0 retain the original progress screen until restart. Starting with 0.6.1
you can follow the download, dependency setup, compilation, verification, installation and cleanup.

The updater keeps the old installation until it verifies the command and launches a probe from the
installed app. If verification fails it switches back. After success only the active managed version
remains. The original Git checkout and directories with user work stay in place. Returning to an older
release requires a download from GitHub and a local rebuild.

### Start with one sentence

Create a project, then tell your agent *“Make a short film about our first winter trip that we'll want
to watch again.”* You can send the request while preparation runs. The agent can use original media
and completed analyses, and revisit missing evidence as it becomes available. It chooses the pacing,
tools and sequence. The app sends no introductory prompt. Independent agent review is off by default.

- Ask for a film to get a reviewable edit. Ask for options first to keep your timeline unchanged.
- Ask for a small adjustment to change only that part. You can review each change as before.
- Significant discoveries and story outlines can be saved as part of editing. When corrections suggest
  a lasting preference, your agent can propose it for confirmation. No regular survey or automatic approval.
- The notebook is optional. Saving creative notes and making suggestions depend on your agent's judgment.

### Returning to an existing edit

Open the project as usual. The Mac app checks for missing or changed footage analysis on open, on
return to the app and about every 90 seconds while the editor is available. Local preparation reuses
speech, shots and sound levels independently. The first check of an older project uses file times
where revision data is missing. Subsequent checks compare names, sizes and modification times.
Files replaced with identical metadata may require manual cache invalidation. Superseded analysis
is retained under `work/app/superseded-*`. A disconnected drive or incomplete import can defer work.
Automatic catch-up uses installed tools and cached speech models. Skipping or stopping persists across
reopens. Use **Prepare Footage** to resume. The queue never rewrites your timeline.

The normal agent sees a compact indication of new history. During creative work it can follow the
evidence, watch relevant footage and update existing observations, stories and proposed preferences.
There is no additional model call by default. A review can legitimately yield no suggestion.

**Optional idle review.** In **Editing Notebook → Preferences → Review Settings**, turn on idle review once for this
project and agent on this Mac. After about 90 quiet seconds, a separate instance of that CLI can review
pending changes using its default model. The app cancels on foreground input, editing or project
switch. Turning recording off pauses review. A request already sent may still count against your quota.
Only anonymized edit metadata goes in the prompt, including timings, change types, numeric settings,
decisions and version statistics. No footage, transcripts, project paths or user prompts are included.
This may use paid quota. Across projects, at most three starts per rolling 24 hours, one per evidence
fingerprint in that period, with a 120-second timeout per start. Successful review suppresses further
runs until evidence changes. The CLI equivalent `localcut reflect --enabled --agent codex` (or
`claude`) explicitly requests one such run. The isolated agent can return a short project note and
a pending suggestion linked to real feedback. Only you can approve or extend a preference to other projects.

### Editing Notebook (⇧⌘J)

**Preferences → Latest background review** shows the most recent completed idle review, including the agent,
time, note and whether it suggested a preference. Expand **Review evidence** for the cuts, edit decisions
and comparisons sent for that review. Opening this page makes no model request. The app rebuilds the
evidence from existing records and hides the details when they change. Older notes may lack a timestamp
or evidence. Turning recording off hides the review. Pending preferences are reviewed separately.


Open the book in the toolbar or choose **localcut → Editing Notebook**. An empty tab offers **Analyze Footage**,
**Create Story Outline** or **Review My Editing Style**. With results on screen, use the sparkles menu
in the header to choose any of these actions. Choosing an action sends it directly to the current project’s agent
and opens the right-hand chat panel. Your draft below the film stays intact. If chat is disconnected,
connect the agent and choose the action again. After the agent finishes, reopen the notebook or click Refresh. The agent supplies
observations, interpretations, narrative choices and suggestions during relevant work. Localcut validates references,
plays source intervals and stores decisions. Opening a tab does not call a model.

- **Observations** searches saved descriptions, interpretations, evidence and source names by literal text.
  Play jumps to the original interval. The check uses filename, size and modification time, not a content hash.
  Changed or missing sources require a fresh look. A saved note covers a range without proving every frame was seen.
- **Stories** shows named alternatives. Each event links one or more observations to its purpose and any open
  questions. Changing an outline leaves the timeline untouched. Ask your agent to apply a specific outline
  when you are ready. Missing or changed references remain visible as warnings.
- **Preferences** lets you review evidence, edit wording and context, confirm for this project or all projects,
  reject, forget and switch project feedback recording off or on. The agent uses `localcut taste active`
  for confirmed wording, context and scope without pending items or feedback history. Missing
  batches prevent new approvals. Check the wording before sharing across projects. Shared preferences contain
  text and context, without the project's feedback, reason or identifiers. Handwritten notes remain independent.

Project databases under `work/app/` include `insights.sqlite3`, `stories/outlines.sqlite3` and `taste.sqlite3`.
They contain private creative work. Back them up with your project. `localcut clean` keeps them. Cross-project
decisions live in the user's `~/.config/localcut/taste.sqlite3`. See the [agent workflow](skill/SKILL.md#editing-notebook)
for JSON examples, deletion commands and revision handling.

### Inspecting uncertain edits and learning from reviews

`localcut feedback --history` compares up to 12 current cuts and 12 pairs, with 20 recent changed shots.
It uses reviewed baselines where available and skips untouched starting assemblies. Very large pairs
(over 600 shots in either version) omit detailed comparisons. Equal segment groups represent the same
edit for this purpose. Version ordering carries no ancestry claim. A delivery is a reference, not approval.
A change can be explicitly kept, rejected or simply retained when review closes.


The app backend records up to 2,000 recent shot changes per project in `work/app/feedback.sqlite3` by default.
It stores cut names, timestamps, revision fingerprints, changed field names, numeric settings and review decisions.
It omits source names, labels, transcript text and media. A busy log may miss changes. A save can include undo
or several operations. `revision_returns` identifies returns to prior states within the requested window. Retention in a review does not establish a preference. The agent can discuss patterns and
propose a preference in the notebook for you to review. Ordinary saves, undo and redo are distinguished when possible.

Run these from the edit directory or pass `--edit-dir DIR`. Recording controls cover the entire project.
Disabling recording preserves existing records. Clearing removes only the selected cut's feedback, leaving
cut history, notes, settings and recording status intact.

```sh
localcut feedback --cut main --limit 20
localcut feedback --recording off
localcut feedback --recording on
localcut feedback --cut main --clear --yes
```

`localcut moments --cut main` checks the written source ranges [in, out) against available representative
frames. These times are approximate. A gap does not imply a bad edit. A frame inside the interval does not
prove the action was captured. To look closer, pass the returned source path and a short window to
`localcut evidence`. Its JSON gives actual sampled frame times, a sheet path and a mono 24 kHz WAV path
(null without audio). The sheet, WAV and manifest are private project media under `work/evidence/`.

`localcut moments --audio` works before a cut exists. It decodes the first audio stream and caches
quarter-second mono RMS values in `work/sound_maps/`, invalidated by path, size or modification time.
It returns a few listening points per file by local rise, level outside aligned words, and overall level.
`word_overlap` is null without a transcript. Neither loudness nor missing words identify a sound.
Use `--source ID` for a single file. Both media caches are disposable via `localcut clean` (preview first).
No extra model, network access or automatic ingest pass is required.


`app/` is a native macOS app (SwiftUI + AVFoundation, macOS 26) — the simplest way to edit. Build and install it
once (`scripts/install.sh --app` does the same):

```bash
app/build.sh --install            # → ~/Applications/localcut.app   (Xcode)
localcut open                     # open the current project in it (or drop a folder on the window)
```

Set **Project name** in Project Settings → Film. This name appears in the gallery, menus and editor.
Changing it leaves the folder, on-screen film titles and export prefix alone. The app remembers the
last opened version per project on this Mac. If it disappears, main or the first available version opens.
The Editing Notebook header shows the project name on every tab. Story titles describe individual outlines.
Stories shows the current version and shared outlines. Choose **All versions** for other cuts.
Existing unlinked outlines stay shared. A story title never sets the project name.

The project title appears once the initial toolbar layout settles and follows the script divider. Click the title above the preview to switch versions or open another project.
Hover for the full folder name. Click the alert count beside Script to read project warnings. Toggle Script with ⌃⌘S and the agent with ⌥⌘I.
In a narrow window the two panels share space, so you can keep watching the film.
Start typing below the film to reveal the conversation. Open the book for Editing Notebook,
or choose **More** for history, rendered videos, styles, shortcuts and project settings.
Project Settings (⌘,) groups controls under Film, Music, Export and Agent. Find covers under Export.

- **New project** — drop a footage folder on the window. It opens at once with every clip on the timeline in
  shooting order. Speech, shots and sound levels are prepared locally in the background by default.
  Uncheck the preparation toggle to defer it. Use the progress popover to stop and resume from completed
  files. Preparation continues after the app quits. Sound level errors are warnings. If a required step fails,
  the toolbar offers a retry. Only one preparation process can own a project at a time.
- **Your agent, inside the app** — Claude Code or Codex runs in the right-hand panel, in the project folder. Type in
  the bar under the film ("cut this shorter", "add a reaction here") or press the pen and draw on the frame first;
  the message carries the playhead, the shot and the drawing (`work/app/context.json`). Choose the agent in
  *Project Settings…* (⌘,, with a project open): a default for all projects, or one per project — or click the
  agent's name at the top of the panel. With none installed, the panel shows how to install one.
- **Live** — whatever the agent changes (cut list, `project.toml` music and levels, styles, the music file,
  graphics) shows in the preview within a second; no restart.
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
  per line; only what changed is re-rendered), with the same music ducking. No rendering while you edit. Space / K play — **hold Space for 2×** (clicking the picture or the timeline gives
  them the keys, also away from the agent panel),
  J / L and ⌘← / ⌘→ skip 2 s. **Full screen** with ⇧⌘F or the ⤢ button; there, K / J / L and ← / → (5 s), Esc or F
  to leave.
- **Keyboard shortcuts**: ⌘/ (or ?, or More → Keyboard Shortcuts, or Help → Keyboard Shortcuts) shows them
  all; every button's tooltip names its key.
- **Draw** (⌘D) on the frame to show the agent what you mean; **⌥⌘I** shows / hides the agent panel.
- **Script** — the film as a list of shots with their words. Click a subtitle to edit it; after you change a
  Chinese line, *Update English* asks your agent to fix the translation. Lines whose text doesn't match the audio
  are flagged.
- **Styles** — *Style Library* (⇧⌘L): every style with a before/after on your own footage, its description and
  settings; create or change one with your agent.
- **Undo / redo** (⌘Z / ⇧⌘Z) for every change, version history, **Export** (⌘E) lets you choose 1080p or 4K
  and a video bitrate for this export (Auto shows the approximate target in Mbps) and estimates the video file size from duration and target video and audio rates.
  Click **?** beside Video bitrate for quality tips and an estimate per minute including audio.
  **Project Settings → Export** sets this project's default resolution, codec and video bitrate.
  **Open Folder** opens the project's exports. Play the latest export or use **All versions** to find an
  earlier file by version, date, dimensions and size. **Show in Finder** selects the delivered MP4.
  The next version accounts for drafts and existing exports, so numbers can skip. The app renders the video,
  checks it, and puts it in `exports/` with a DaVinci Resolve timeline. **Cover**: pick one of the images in the project's
  `covers/` (ask your agent for options — new ones show up by themselves; hover one to look at it full size or show it
  in Finder, *Open Folder* opens `covers/`), the current frame, or none; it is embedded in
  the video (Finder, Quick Look, AirDrop show it before playing) and saved next to it for uploads; optionally the film
  also opens on it for 0.5 s, for chat apps that show the first frame — drawn by the film engine, so you see it in the
  preview and the export doesn't need a second encode. Rule problems (a shot used twice) are shown **before** anything
  is rendered, with *allow it in this project* or *ask the agent to fix it*; technical quality (true peak, sync) is the
  renderer's job, not a question for you. If an export still stops, the sheet says why in one sentence (*Details* has the log).

**How context travels.** `localcut status --brief` supplies a compact project snapshot. It includes preparation
and timeline state, observation counts, up to five outline names and reference validity, confirmed preference
wording and context, and counts from up to 20 recent changes if recording is enabled. These counts are a
rolling window. The snapshot omits transcripts, raw feedback, pending suggestions and media. Long preference
lists point to `localcut taste active`. The agent may read additional project material for your request.
Your agent provider can receive this context. Review shared preference wording before confirming it.

**Optional LocalCore memory.** Register this film's folder or its edit directory
in LocalCore and run `localcore backup` to build its Markdown index. The brief
includes a matching project ID and map command only. It never starts LocalCore or
copies notes into the film. An agent can follow the map to read relevant notes.
`localcore edit ID` can read confirmed preferences live via the installed
`localcut taste active` command. Change or forget them in Editing Notebook.
No separate preference copy is maintained. Without a matching index the brief
works as before.

Claude Code gets a session hook. Without the optional Codex hook, the editor attaches the snapshot directly
to its Codex request. The optional `$CODEX_HOME/hooks.json` hook (default `~/.codex/hooks.json`) also runs for
terminal prompts when trusted via `/hooks`. Its quiet mode checks the project registry, notes and cuts directory.
If no fresh snapshot arrives, the agent is instructed to query it. No hook is installed automatically. In the Codex panel, choose **Context → Add Hook** to add it.

The app holds no editing logic: it talks to a resident `localcut app serve` process — see `src/localcut/app_api.py`.

## Using it with an agent

localcut works with **Claude Code** and **Codex**. `scripts/install.sh` registers the skill for each one that is
installed: `~/.claude/skills/localcut` and `$CODEX_HOME/skills/localcut` (default `~/.codex`) → `<repo>/skill`. Then open your agent
anywhere and describe the video you want, e.g. *"edit the footage in ~/Movies/trip into a 2-minute Xiaohongshu
vlog, landscape, with subtitles"*. The agent can prepare a first cut from that request —
or open the project in the Mac app, where the same agent runs next to the film.

The skill (`skill/SKILL.md`) gives the agent the tool reference, creative guidance, source protection,
review and delivery boundaries, and editing craft.
Step-by-step checklists per job type live in `skill/sops/`.

## Credits: what we used, what we changed, what we wrote

### Open-source projects and assets we build on

Packaged builds include [Sparkle](https://sparkle-project.org/), CPython and the [locked Python dependencies](packaging/requirements.lock). See [third-party notices](THIRD_PARTY_NOTICES.md).

| Project | License | How it is used |
|---|---|---|
| [browser-use/video-use](https://github.com/browser-use/video-use) @ `43cfc56` | MIT | **Origin of this codebase.** Several modules and the skill text were copied and then modified (see below). Copyright notice kept in `docs/LICENSE.video-use.txt`. |
| [moona3k/mlx-qwen3-asr](https://github.com/moona3k/mlx-qwen3-asr) 0.4.4 | Apache-2.0 | Dependency: MLX implementation of Qwen3-ASR and its forced aligner. Not modified. |
| [Qwen/Qwen3-ASR-1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B), [Qwen3-ForcedAligner-0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B) | Apache-2.0 | Speech recognition and word alignment models (fp16, unquantized). |
| [PySceneDetect](https://github.com/Breakthrough/PySceneDetect) | BSD-3-Clause | Shot detection. |
| [librosa](https://github.com/librosa/librosa) | ISC | Beat / downbeat / section analysis, spectrograms. |
| [jieba](https://github.com/fxsjy/jieba) | MIT | Chinese word segmentation (character timestamps → words). |
| [FFmpeg](https://ffmpeg.org) (Homebrew `ffmpeg-full`, bundled in the DMG with [dependency notices](THIRD_PARTY_NOTICES.md)) | GPL-3.0-or-later | Analysis (audio, frames, contact sheets), libass subtitle images, colour-LUT baking, loudness normalization, covers. Called as an external program. Rendering itself is the film engine (Apple frameworks). |
| NumPy, Pillow, OpenCV, Matplotlib, PyYAML, huggingface_hub | BSD / HPND / Apache-2.0 / PSF / MIT | Numerics, images, plotting, config, model download. |

Ideas (no code copied) came from [nateherkai/herk-edit-kit](https://github.com/nateherkai/herk-edit-kit)
(numeric style-guide format) and [jasonc00person/claude-copy-style](https://github.com/jasonc00person/claude-copy-style)
(style cards learned from reference videos). Platform advice in `styles/xiaohongshu-vlog.md` is credited inline.

### Taken from video-use — and how we changed it

| localcut file | video-use origin | Changes |
|---|---|---|
| `transcribe.py` | `helpers/transcribe.py` | **Rewritten.** ElevenLabs upload replaced by on-device Qwen3-ASR-1.7B + forced aligner; same word-level JSON schema so downstream code is unchanged. Pause-based splitting (fixes dropped Chinese sentences in mixed zh/en audio — the model picks one language per call); edge-word repair (aligner pinned first/last words to silence); jieba word merging; punctuation re-attachment; silent / no-audio sources cached as empty; configurable. |
| `transcribe_batch.py` | `helpers/transcribe_batch.py` | No API key; one shared GPU model. |
| `render.py` | `helpers/render.py` | **Rewritten** (0.5): the per-segment ffmpeg pipeline was replaced by the film engine; what is left is the render command, `--fps` parsing and the two-pass loudness normalization. |
| `pack.py` | `helpers/pack_transcripts.py` | Renamed; wording. |
| `timeline_view.py` | `helpers/timeline_view.py` | CJK-capable font for word labels. |
| `grade.py` | `helpers/grade.py` | VideoToolbox encoder. |
| `skill/SKILL.md` | `SKILL.md` | Principles, hard rules, cut craft, grading, animation and anti-pattern sections adapted; tooling, configuration, workflow and memory rules rewritten for localcut. |
| `tests/test_render_args.py` | `tests/test_render_fps.py` | The `--fps` parsing tests (the rest of that file went with the ffmpeg pipeline in 0.5). |

### Written for localcut

| File | What it does |
|---|---|
| `cli.py` | Single `localcut` command: doctor, init, ingest, render/export wrappers that read config, config/style management |
| `app_api.py`, `cutdiff.py` | The Mac app's backend (`localcut app serve`): state, instant-preview plans, saves with history, per-shot diff / resolve for review, project creation and background footage preparation, style library |
| `app/` | The native Mac app (SwiftUI): editor, timeline, embedded agent terminal (SwiftTerm), review, full-screen preview |
| `app/Sources/LocalcutEngine`, `film.py`, `caption_images.py` | The film engine (AVFoundation + Core Image + VideoToolbox) and the plan it draws: one renderer for the preview and every export |
| `config.py` | Layered configuration with provenance; user area; ffmpeg discovery |
| `planner.py` | cut list → frame-exact, music-synced EDL; repeat and shooting-order checks |
| `layout.py`, `manage.py` | Project folder layout and naming; `status`, `deliver`, `clean` |
| `verify.py` | Render self-check: duration drift, A/V, pops, loudness, levels, bar alignment, rules, contact sheets |
| `scenes.py` | Proxy-accelerated shot detection, dense frames for long takes, contact sheets |
| `beats.py` | Tempo, beats, downbeats, energy sections |
| `subtitles.py` | Styled ASS: bilingual subtitles, titles, section / credit cards, readable halo |
| `export_fcpxml.py` | FCPXML 1.10 with time remaps (speed, freeze), volume, notes, source timecode |
| `sheet.py`, `cover.py`, `styles.py` | Cut sheets, covers, style creation / learning from references |
| `styles/xiaohongshu-vlog.*`, `skill/sops/` | Sourced platform style, step-by-step SOP |
| `tests/test_localcut.py`, `examples/quickstart/` | Tests for new modules; runnable sample |

## Limitations

- Listening depends on agent audio input support. Without it, use measurements and ask a person to check the excerpt.
- ASR can mishear (especially distant speech, synthetic voices); dialogue subtitles should be read by a person.
- Platform rules in `styles/xiaohongshu-vlog.md` are from creator advice; official guidelines were not verifiable.
- No speaker diarization by default (pyannote integration exists upstream but needs a Hugging Face token).
- 4K renders take ~20–30 min for a 3-minute film on an M-series Pro chip.

## Roadmap

See [TODO.md](TODO.md) — audio understanding, transcription timing, pipeline
speed-ups, more platform styles, smaller Mac downloads. Contributions welcome.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) — dev setup, ground rules (local-first, never touch footage, docs updated
in the same change), and how to propose a platform style. Good starting points:
[TODO.md](TODO.md). Agents working on this repo: read [AGENTS.md](AGENTS.md).

## License

Copyright (C) 2026 yuboooo. localcut is licensed under the **GNU General Public License v3.0 only** (`LICENSE`):
use, change and share it freely; if you distribute a modified version, it must be GPLv3 too, with its source.
Commercial licences (e.g. to ship localcut inside a closed product) are available — open an issue to ask.

Versions up to and including 0.5.0 were published under MIT and stay available under MIT.

Parts derived from video-use (© 2026 Browser Use, MIT) and SwiftTerm (MIT, in the Mac app) keep their notices —
full texts in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Models and dependencies keep their own licenses
(table above).

### Testing prereleases

[GitHub prereleases](https://github.com/yuboooo/localcut/releases) use a separate Sparkle feed. These test builds have no Apple Developer ID signature or notarization. Read the [beta installation notes](INSTALL.md#opt-in-github-betas) before downloading.
