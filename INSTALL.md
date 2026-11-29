# INSTALL — instructions for an AI agent (and for humans)

If you are an AI coding agent (Claude Code, Codex, …) and the user asked you to install localcut, follow this
file top to bottom. Humans can do the same steps by hand.

## Contract
- Do the work yourself. **Ask the user only for**: permission to run `brew install` (it changes their system),
  and permission to register the Claude Code skill (it changes their agent setup). Ask once, together.
- Never touch the user's footage during install. Never upload anything. The only network access is
  Homebrew, PyPI (via uv) and the Hugging Face model download.
- Do not declare success from file existence. Success = `localcut doctor` prints `all good` **and** the
  quickstart renders and verifies with 0 FAIL.
- If a step fails, show the user the exact error and the command that failed; don't improvise workarounds
  that change what gets installed (e.g. do not switch to a smaller or quantized ASR model).

## Requirements (check first)
- macOS on Apple Silicon (`uname -m` → `arm64`). Other platforms are not supported (MLX + VideoToolbox).
- Homebrew (`command -v brew`). If missing, ask the user to install it from https://brew.sh — it needs their password.
- ~10 GB free disk (models ~6 GB, environment ~2 GB).
- Check what is already there, so you only ask for what is missing:
  `brew list --versions ffmpeg-full; command -v uv; ls ~/.claude/skills/localcut 2>/dev/null`

## Steps
1. Get the code. **If the user already cloned it, install in place — do not move it** (the venv and the
   skill/command symlinks point into the repo; if it is ever moved, re-run `scripts/install.sh`). For a
   new clone, a stable path is better than `/tmp` or `~/Downloads`:
   ```bash
   git clone https://github.com/yuboooo/localcut.git ~/Developer/localcut && cd ~/Developer/localcut
   ```
2. Ask the user (one message, mention only what is missing): *"I'll install ffmpeg-full and uv with Homebrew,
   create a Python environment inside the repo, download the speech models (~6 GB, one time), and register
   localcut as a Claude Code skill. OK?"* If a `localcut` skill already exists and points elsewhere, ask whether
   to replace it (`--force-skill`) or skip (`--no-skill`).
3. Run the installer (idempotent; re-running is safe):
   ```bash
   scripts/install.sh --yes            # add --no-skill if the user declined skill registration
   ```
   It: checks the platform → `brew install ffmpeg-full uv` (only if missing) → creates `.venv` and installs
   the package → creates the user area `~/.config/localcut/` (never overwrites) → links
   `~/.local/bin/localcut` → downloads models → links `~/.claude/skills/localcut` → runs `localcut doctor`.
   **First run takes 5–20 minutes** (model download, progress is printed). Run it with a long timeout
   (≥ 30 min) or in the background and wait for it to finish.
4. Verify end to end with the synthetic sample (≈2 minutes). The sample is written to
   `~/localcut-quickstart` — never inside the repository:
   ```bash
   examples/quickstart/make_sample.sh                 # needs a Chinese system voice; the script says how to add one
   localcut init ~/localcut-quickstart --style xiaohongshu-vlog
   cp examples/quickstart/cut.yaml ~/localcut-quickstart/edit/   # replaces init's empty starter with the example cut
   cd ~/localcut-quickstart/edit
   localcut ingest && localcut plan && localcut render --draft && localcut verify draft.mp4 --draft
   localcut sheet && localcut export fcpxml
   ```
   **Pass** = `verify` prints `0 FAIL`, and `sheet` / `export fcpxml` finish. **WARN** lines are not failures:
   read them and mention them to the user. The synthetic voice mispronounces English inside Chinese, so
   `takes_packed.md` may show one or two wrong words (e.g. "sunset" → 宿舍); the example's subtitles are written
   by hand in `cut.yaml`, so they are still correct. That is expected.
5. Hand off to the user in one short message:
   - where it is installed, and that `localcut doctor` passes;
   - if the installer printed a PATH note, tell the user the exact line to add to `~/.zshrc`;
   - **restart Claude Code** so the new skill loads;
   - how to start: open their agent in any folder and say *"edit the footage in <folder> into a
     <length> vlog"* — the agent will run `localcut init`, ingest, propose a plan and wait for approval;
   - all outputs go to `<footage>/edit/`; the footage itself is never modified;
   - personal settings live in `~/.config/localcut/` (`localcut config paths`).

## If `localcut` is not on PATH
Use the full path `<repo>/.venv/bin/localcut`, or add `~/.local/bin` to PATH:
`echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc`.

## Updating
```bash
cd <repo> && git pull --ff-only && scripts/install.sh --yes --no-models
```

## Uninstalling
Remove `~/.claude/skills/localcut`, `~/.local/bin/localcut` and the repo folder. The user area
`~/.config/localcut/` holds the user's own styles and preferences — ask before deleting it. Models are in the
Hugging Face cache (`~/.cache/huggingface/hub/models--Qwen--Qwen3-*`).
