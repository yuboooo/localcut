# Contributing to localcut

Thanks for helping! localcut is a local-first editing toolkit for Apple Silicon; contributions of code, styles,
docs, bug reports and test footage (license-clean) are all welcome.

## Ways to contribute
- **Report a bug** — open an issue with the *Bug report* template. Include `localcut doctor` output, the command
  you ran, and the `verify` report if a render is involved. **Never attach private footage**; a short synthetic
  clip (see `examples/quickstart/make_sample.sh`) or a description of the source format is enough.
- **Pick a task** — see [TODO.md](TODO.md) and issues labelled `good first issue` / `help wanted`. Comment on the
  issue before starting larger work so we can agree on the approach.
- **Add a platform style** — a `styles/<name>.toml` + `styles/<name>.md` pair with *sourced* rules (link every
  claim; mark official vs creator advice vs inference). Personal taste belongs in a user's
  `~/.config/localcut/`, not in built-in styles. Add an SOP in `skill/sops/` if the workflow differs.
- **Improve docs** — README, INSTALL (written for agents), SKILL.md (the agent's operating manual), AGENTS.md
  (for agents working on this repo).

On macOS run `tests/preview-reload.sh` to exercise cutaway timing and preview recovery with a temporary silent clip.

## Publishing updates

Use [Mac distribution](packaging/README.md) for stable releases with both the signed disk image and Sparkle feed. Source clients use the same tag.
Refresh `app/Resources/WhatsNew.txt` with concise plain-text highlights for the offline release dialog.
Set a higher numeric X.Y.Z in `pyproject.toml`. The CLI, app bundle and engine build share this source
version. The skill link follows the same checkout. Run CI and test an installed launch probe, failed switch recovery and an online downgrade on
Apple Silicon. For a reviewed main commit, create a matching `vX.Y.Z` tag and publish a GitHub Release
marked latest. Include concise plain-text notes and requirements. Never move a published tag. Drafts,
prereleases and merges alone do not ship an update. Before changing system requirements or permissions,
add an explicit consent step or document a manual migration and block unattended installation.

## Development setup
```bash
git clone https://github.com/yuboooo/localcut.git && cd localcut
scripts/install.sh --no-skill          # or --no-models if you already have them cached
.venv/bin/python -m pytest -q tests    # all tests must pass
.venv/bin/python scripts/check_docs.py # commands, cut-list fields, project folders documented for people + agents
app/build.sh --install                 # if you touch the Mac app or the film engine ; must build without errors
```
Requirements: macOS 26+ on Apple Silicon, Xcode (Swift: the film engine and the Mac app), Homebrew `ffmpeg-full`,
Python 3.12 via `uv`.

Pull requests and pushes to main run the Python suite and docs check on Ubuntu. CI excludes
the Apple Silicon ASR package and reports skips for unavailable hardware codecs. Run the full
suite locally on Apple Silicon before merging, and build and exercise the app for native changes.
To rerun the Python suite with full dependencies on a hosted Mac, choose **Actions → CI → Run workflow**.

Recording app walkthroughs (README demos): `LOCALCUT_DEMO=<script.json>` runs the app in demo mode — a fixed window
frame, no "last project", the agent panel starts hidden, the agent's status line shows only the model name — and
executes the script's steps (`app/Sources/Localcut/Demo.swift` lists them), writing `MARK <name>` lines to
`$LOCALCUT_SNAPSHOT/trace.txt` for a recorder to sync on. `LOCALCUT_DEMO_FORBIDDEN=word,word` keeps the agent panel
hidden while any of those words is on its screen. Use a throwaway `LOCALCUT_HOME` / `LOCALCUT_SCAN_ROOT` so no
personal projects or styles appear, and `LOCALCUT_REPO=<symlink>` so the repository's path shows under a neutral name.

Check project renames separately from export prefix edits. On a disposable multi-cut project,
switch cuts, reopen, and verify that Stories shows current and shared outlines. Self-test mode
leaves the normal per-project last-cut preference untouched.

For layout checks with existing footage, add `LOCALCUT_SELFTEST_DESIGN=1` to the app self-test
environment below. Inspect the wide and narrow snapshots with each sidebar visible.
Use `settings` or `export` instead of `1` to inspect a sheet. Design mode skips agent launch
and automatic maintenance. Use a disposable copy for staging pending changes.

Checking app changes without clicking by hand: `LOCALCUT_SELFTEST=1 LOCALCUT_SNAPSHOT=<dir>` opens the app on a
project (use a **throwaway copy** — most modes edit it), drives the real Store actions and writes `trace.txt` plus
window snapshots into `<dir>`. Add one mode: `LOCALCUT_SELFTEST_READONLY` (never edits), `_EXPORT` (opens the export sheet, add `LOCALCUT_SELFTEST_BITRATE=1` to show bitrate help), `_STYLES`, `_SETTINGS`,
`_NEWPROJECT`, `_NOPREP`, `_THEATER` (full-screen preview), `_FOLLOW` (timeline follows the playhead), `_TIMELINE`
(trim / split / reorder), `_AGENT` (asks the agent panel for a change and waits for the review), `_REVIEW`. With
none, it loads the film, draws on a frame and stops. The modes live in `Debug.selftest` (`LocalcutApp.swift`);
add one when you add an app feature an agent should be able to check.

Use `LOCALCUT_SELFTEST_MAINTENANCE=1` on a disposable existing project with local clips. Check the
trace on two opens, compare cut and cache checksums, and verify a stopped project stays paused.
Check Preferences with an empty result and an outdated review. Self-tests never start the independent reviewer. Use isolated CLI fixtures for approval, cancellation,
anonymization, stale output and budget tests. Do not send test data to a live provider.

For preparation, run `LOCALCUT_SELFTEST_NEWPROJECT=1` on a throwaway folder of sample clips.
Use `LOCALCUT_SELFTEST_NOPREP=1` to test opt-out or `LOCALCUT_SELFTEST_STOPPREP=1` with a sufficiently
long clip to exercise stop and retry. The new-project test disables live agents and checks both composer
message shapes without sending requests. Use a separate `LOCALCUT_HOME` for every test.

Use `LOCALCUT_SELFTEST_PREP_REVIEW=1` on a disposable cut with two pending changes to check that preparation refresh preserves both review decisions.

For the Editing Notebook use `LOCALCUT_SELFTEST_NOTEBOOK=Observations`, `Stories`, `Preferences`,
`Review` or `Playback` with the selftest variables above and an isolated `LOCALCUT_HOME`. Seed a suggestion
for Review and a local observation for Playback. The latter seeks without playing audio.

When changing inspection or feedback, test missing streams, relocated media caches and reversals.
Keep generated extracts private and exclude all personal examples from fixtures.

## Ground rules (please keep these)
1. **Local-first, privacy-first.** No code path may upload footage, audio, transcripts or frames. New network
   access (model downloads, music) must be explicit, documented, and asked of the user by the agent.
2. **Never modify source footage.** All outputs go under `<footage>/edit/`. Tests must not write outside temp
   dirs (patch `localcut.project.REGISTRY` / use `LOCALCUT_HOME` for anything touching the user area).
3. **Frame-exact and verifiable.** Planner output must stay frame-quantized; if you add a render feature,
   add a `verify` check that would catch it breaking.
4. **No network listeners.** localcut serves nothing on the network: the Mac app talks to its backend over a pipe
   (`localcut app serve`, stdin/stdout). A change that opens a port needs discussion first.
5. **No new heavy dependencies without discussion.**
6. **One project layout.** Every path inside `edit/` comes from `localcut/layout.py` — never build
   `edit / "something"` in a module. Generated file and folder names are English / ASCII; content (subtitles,
   titles, notes) may be in any language. Outputs are never overwritten: renders are numbered.
7. **Generic examples only.** Docs, tests, comments and commit messages use neutral placeholders
   (`IMG_0001`, `"0042"`, `my-trip`) — never material, names or paths from anyone's own projects.
8. **Licenses.** Only add models, code or assets whose license allows redistribution; record them in the
   README credits table. Third-party code keeps its notice (see `docs/`).
9. **English** for code, comments, CLI output, app UI, docs and commit messages. Transcription and subtitles of
   course support any language.
10. **Docs ship with the change.** A change is done only when everything that describes it is updated in the same
    PR: README, INSTALL.md, `scripts/install.sh`, `skill/SKILL.md` (+ `skill/sops/`), AGENTS.md, TODO.md, CLI help
    and module docstrings, in-app text, version numbers (`pyproject.toml`, `app/build.sh`). Before opening a PR,
    search for the old behaviour / names and fix every mention — no stale docs. The table in AGENTS.md lists what to
    update for each kind of change; `scripts/check_docs.py` (CI) catches undocumented commands, fields and folders.
11. **Agent-neutral.** Features work with every supported agent (Claude Code and Codex); don't hard-code one
    (no `claude -p` in app features). Name the agent in UI text via the app's current agent.

## Code style
- Python 3.11+, type hints where helpful, small functions, docstrings that explain *why*.
- Keep CLI subcommands thin; logic lives in modules so it can be tested.
- Configuration goes through `localcut.config` (no hard-coded paths, models, encoders or fonts).

## Pull requests
- One focused change per PR; link the issue / TODO item.
- Include tests (unit tests for logic; for app changes, say how you tried it — see "Checking app changes").
- Describe how you verified it — e.g. quickstart rendered + `localcut verify` 0 FAIL, and which render settings.
- Update the docs in the same PR (rule 10) and list in the description which ones you checked.

## License
localcut is licensed under the GNU GPL v3.0 only (`LICENSE`); the author also offers commercial licences. So
before a first pull request can be merged, please agree to the [Contributor License Agreement](CLA.md) — you keep
the copyright to your work; it lets the project stay both open source and sustainable. Code copied from elsewhere
must be GPLv3-compatible, and its notice goes into `THIRD_PARTY_NOTICES.md`.
