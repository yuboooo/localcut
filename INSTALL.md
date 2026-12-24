# INSTALL — instructions for an AI agent (and for humans)

Optional LocalCore integration requires no additional installer steps. For discovery,
register the exact film directory or edit directory with LocalCore and build its
index. For live preference reads, make the matching LocalCut CLI available at
`~/.local/bin/localcut`. The Mac app can be used independently.

## Prebuilt Mac app (when a signed DMG is available)

For packaged updates, review the version and size, then choose Install Update. You can cancel the download before extraction starts. Finish active work before choosing Restart & Install. Change automatic installation only under Software Update. Older clients display the previous window until they upgrade.

Use **Help → Check Setup…** to diagnose missing tools. After installing dependencies, choose Check Again. Restart the app if your shell search path changed. The agent check detects commands only. Speech recognition and subtitle timing are checked separately. Ready requires tokenizer files and complete local weight files. Missing models download on first transcription. If a download is incomplete, reconnect and retry before going offline. This file check does not run inference.

Use Apple Silicon and macOS 26 or later. Beta 6 includes ffmpeg-full for macOS 26. If Beta 5 reports missing media tools on macOS 26, use Check for Updates. If the check times out on first launch, choose Check Again. Beta 4 and earlier still need `brew install ffmpeg-full`. Install and sign in to Claude Code or Codex CLI. Allow space for speech models (about 6 GB downloaded on first use). Full Xcode, uv and a separate Python installation are unnecessary for this app.

Download the arm64 DMG from [Latest](https://github.com/yuboooo/localcut/releases/latest), open it and drag localcut into Applications. Eject the image and launch the installed copy. Use Software Update for Sparkle checks and installs. The built-in agent panel gets the bundled command and skill. External terminal installations remain separate.

**Switching from source** is a one-time manual choice. Finish all jobs and quit. Replace the old app in its existing folder (often ~/Applications) instead of adding a second copy. Keep projects, preferences and any development checkout. Existing terminal links still target source. Do not run a source installer or source upgrade over the DMG. If the release has no DMG, follow the source instructions below.

## Source installation

If you are an AI coding agent (Claude Code, Codex, …) and the user asked you to install localcut, follow this
file top to bottom. Humans can do the same steps by hand.

## Contract
- Do the work yourself. **Ask the user only for**: permission to run `brew install` (it changes their system),
  permission to register the localcut skill for their agent(s) (it changes their agent setup), and whether they
  want the Mac app. Ask once, together.
- Never touch the user's footage during install. Never upload anything. The only network access is
  Homebrew, PyPI (via uv) and the Hugging Face model download.
- Do not declare success from file existence. Success = `localcut doctor` prints `all good` **and** the
  quickstart renders and verifies with 0 FAIL.
- If a step fails, show the user the exact error and the command that failed; don't improvise workarounds
  that change what gets installed (e.g. do not switch to a smaller or quantized ASR model).

The optional moments, evidence, feedback, insights, story and taste commands use the existing ffmpeg, Python and SQLite setup.
No additional model downloads or agent credentials are needed for these commands.

Existing projects get incremental local preparation. Independent idle review is disabled by default.
It requires a compatible signed-in Codex or Claude Code CLI and can consume paid quota. Installation
never opts in. Reopen the app and start a fresh agent session after upgrading.

## Requirements (check first)
- macOS 26 or later on Apple Silicon (`sw_vers -productVersion` → 26 or higher, `uname -m` → `arm64`). Nothing
  older is supported: the film engine (preview and every render) is built on the macOS 26 SDK. If the Mac is
  older, stop and tell the user — don't look for workarounds.
- Xcode (`command -v swift` works) — it builds the film engine and the Mac app. If missing, ask the user to install
  Xcode from the App Store (free, large) and open it once; then continue.
- Homebrew (`command -v brew`). If missing, ask the user to install it from https://brew.sh — it needs their password.
- ~10 GB free disk (models ~6 GB, environment ~2 GB).
- An agent: Claude Code (`claude`) and/or Codex (`codex`) — the skill is registered for each one installed.
- Check what is already there, so you only ask for what is missing:
  `brew list --versions ffmpeg-full; command -v uv claude codex swift; sw_vers -productVersion;
  ls -l ~/.claude/skills/localcut ~/.codex/skills/localcut 2>/dev/null`

## Steps
1. Get the code. **If the user already cloned it, install in place — do not move it** (the venv and the
   skill/command symlinks point into the repo; if it is ever moved, re-run `scripts/install.sh`). For a
   new clone, a stable path is better than `/tmp` or `~/Downloads`:
   ```bash
   git clone https://github.com/yuboooo/localcut.git && cd localcut
   ```
2. Ask the user (one message, mention only what is missing): *"I'll install ffmpeg-full and uv with Homebrew,
   create a Python environment inside the repo, download the speech models (~6 GB, one time), register localcut
   as a skill for <Claude Code / Codex / both>, build the film engine and the Mac app. OK?"* If a `localcut` skill already exists
   and points elsewhere, ask whether to replace it (`--force-skill`) or skip (`--no-skill`).
3. Run the installer (idempotent; re-running is safe):
   ```bash
   scripts/install.sh --yes --app      # drop --app without the Mac app; --agent claude|codex|both to choose;
                                       # --no-skill if the user declined skill registration
   ```
   It: checks the platform → `brew install ffmpeg-full uv` (only if missing) → creates `.venv` and installs
   the package → creates the user area `~/.config/localcut/` (never overwrites) → links
   `~/.local/bin/localcut` → downloads models → links `~/.claude/skills/localcut` and/or
   `~/.codex/skills/localcut` → builds the film engine `localcut-engine` (required: it draws the preview and every
   render) → (with `--app`) builds
   `~/Applications/localcut.app` → runs `localcut doctor`.
   **First run takes 5–20 minutes** (model download, progress is printed). Run it with a long timeout
   (≥ 30 min) or in the background and wait for it to finish.
4. Verify end to end with the synthetic sample (≈2 minutes), from the repository folder. The sample is written to
   `~/localcut-quickstart` — never inside the repository. If `localcut` is not on PATH yet, use
   `<repo>/.venv/bin/localcut` (see below):
   ```bash
   examples/quickstart/make_sample.sh                 # needs a Chinese system voice; the script says how to add one
   localcut init ~/localcut-quickstart --style xiaohongshu-vlog
   cp examples/quickstart/main.yaml ~/localcut-quickstart/edit/cuts/main.yaml   # replaces init's empty starter
   cd ~/localcut-quickstart/edit
   localcut ingest && localcut plan && localcut render --draft && localcut verify
   localcut status
   ```
   **Pass** = `verify` prints `0 FAIL` and `status` lists `renders/main/main-v001-draft.mp4`. **WARN** lines are not failures:
   read them and mention them to the user. The synthetic voice mispronounces English inside Chinese, so
   `takes_packed.md` may show one or two wrong words (e.g. "sunset" → 宿舍); the example's subtitles are written
   by hand in the cut list, so they are still correct. That is expected.
5. Hand off to the user in one short message:
   - where it is installed, and that `localcut doctor` passes;
   - if the installer printed a PATH note, tell the user the exact line to add to `~/.zshrc`;
   - **restart their agent** (Claude Code / Codex) so the new skill loads;
   - how to start — either open the **Mac app** (`~/Applications/localcut.app`) and drop a footage folder on it
     (automatic local preparation is on by default, and the Codex terminal hook is optional), or open
     their agent in any folder and say *"edit the footage in <folder> into a <length> vlog"* for a reviewable
     first cut. Asking for a proposal first keeps the timeline unchanged;
   - all outputs go to `<footage>/edit/` (finished videos in `edit/exports/`, see `edit/README.md`);
     the footage itself is never modified;
   - personal settings live in `~/.config/localcut/` (`localcut config paths`).

## If `localcut` is not on PATH
Use the full path `<repo>/.venv/bin/localcut`, or add `~/.local/bin` to PATH:
`echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc`.

## Updating
Existing installations without the update command need a one-time rebuild. In a clean official clone on
synced main, after approval, run `git pull --ff-only` and `scripts/install.sh --no-models --app`.
Preserve the original agent choices and omit `--app` for CLI-only installs. Keep custom checkouts separate.

The installed app asks before building a stable release. Automatic installation is opt-in under
**localcut → Software Update**. Launch checks query GitHub for release metadata, without project data,
on every launch while the editor opens. Checks have a three-second network deadline. Saved metadata
is for offline status only. **Check for Updates…** runs a fresh check on demand. Approval during
editing applies to that commit on next launch. Choose **Check Manually** to disable routine checks.
Earlier builds through 0.6.1 may still reuse a result for 24 hours. Run `localcut update --check` before
reopening one of those builds to refresh it immediately. Automatic installation is deferred if you
interact with the editor during startup or a project task is active.

Run `localcut update --status` to inspect the version and last successful check offline. Add `--json` for
automation. The optional `checkedAt` field is Unix time. Progress goes to stderr during installation.
The app shows What’s New once per updated commit and keeps it in the Software Update menu.

For a terminal install, quit the app and let ongoing jobs finish. Run `localcut update` to review and
confirm. Agents can run `localcut update --check --json` and, with approval for that release,
`localcut update --install SHA` using the returned sha. The updater rechecks GitHub and verifies the
checked-out tag, version and ancestry. It requires the standard command link and a clean official checkout
on synced main or a detached version tag. It never pulls into the current checkout.

Allow room for a separate clone, Python environment and Swift build under
`~/Library/Application Support/localcut/updates/`. The previous build stays available during installation.
The updater tests the installed command and app before deleting the swapped-out bundle. A failed probe
restores the old installation. Upgrades from an older updater finish cleanup when the new app opens.
After a successful upgrade the updater automatically removes older managed builds with matching receipts
and clean detached checkouts. Directories with local branches, stashes, extra worktrees, modified files
or unknown provenance are left alone. Keep personal files outside generated environments and build caches.
The updater runs a launch probe for app installs and doctor with optional model caches. It does not install
Homebrew packages, register new skills or download models. Existing links for Claude Code and Codex
follow the new source. Use the same CODEX_HOME as at installation. Restart terminal agent sessions.

If an update is interrupted, retry the update command to recover the previous links. To undo the last
completed update, quit localcut and run `localcut update --rollback`. This downloads the previous stable
tag from GitHub, checks the recorded commit and rebuilds it. To choose a specific older stable release,
run `localcut update --downgrade X.Y.Z`. Both require network access and a compatible toolchain.
An unavailable release leaves the installed version intact. The withdrawn build is skipped on
routine startup checks until you explicitly reinstall it or a newer release arrives. A missing system
dependency or changed checkout requires manual review. Never reset a user's branch to make an update work.

## Uninstalling
Remove `~/.claude/skills/localcut`, `$CODEX_HOME/skills/localcut` (default `~/.codex`), `~/.local/bin/localcut`,
`~/Applications/localcut.app` and the repo folder. After checking for local work, remove the managed builds under
`~/Library/Application Support/localcut/updates/`. Then, if the Mac app added the Codex status hook, remove the
`localcut status --brief --quiet-outside` entries from `$CODEX_HOME/hooks.json` (default `~/.codex`) (a backup of the file from before is
next to it, `hooks.json.before-localcut`). The user area
`~/.config/localcut/` holds the user's own styles and preferences — ask before deleting it. Models are in the
Hugging Face cache (`~/.cache/huggingface/hub/models--Qwen--Qwen3-*`).

## Opt-in GitHub betas

Select the specific prerelease on GitHub Releases. Beta images are for testing on Apple Silicon with macOS 26 or later. They lack Developer ID signing and Apple notarization, so macOS may block launch. Only use a build you trust. Verify the downloaded image against its SHA256SUMS. Keep one installed copy by replacing your existing app in its current folder after quitting. Leave projects and source checkouts in place. Eject the image before opening the installed app. Beta updates use a separate signed feed. Switch back to stable by installing a signed stable DMG manually.
