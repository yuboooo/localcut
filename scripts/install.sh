#!/usr/bin/env bash
# Packaged builds include ffmpeg-full. Only source users need this installer.
# localcut source installer (do not run over a packaged app) — idempotent; safe to re-run.
#   scripts/install.sh [--yes] [--agent claude|codex|both] [--no-skill] [--no-models] [--no-link] [--app]
#     --yes        don't prompt before `brew install` (for agents that already asked the user)
#     --agent A    register the localcut skill for Claude Code, Codex or both
#                  (default: every one of them that is installed; Claude Code if neither is)
#     --no-skill   don't register the skill for any agent
#     --app        also build and install the Mac app → ~/Applications/localcut.app
#     --no-models  don't pre-download the ASR models (~6 GB; they download on first use instead)
#     --no-link    don't symlink `localcut` into ~/.local/bin
#     --force-skill replace an existing skill link that points somewhere else
set -euo pipefail
YES=0; SKILL=1; MODELS=1; LINK=1; FORCE_SKILL=0; AGENT=auto; APP=0
while (($#)); do case "$1" in
  --yes) YES=1;; --no-skill) SKILL=0;; --no-models) MODELS=0;; --no-link) LINK=0;; --force-skill) FORCE_SKILL=1;;
  --app) APP=1;;
  --agent) shift; AGENT="${1:-}"; [[ "$AGENT" =~ ^(claude|codex|both)$ ]] || { echo "--agent: claude, codex or both"; exit 2; };;
  *) echo "unknown option: $1"; exit 2;; esac; shift; done
REPO="$(cd "$(dirname "$0")/.." && pwd)"
say() { printf '\n==> %s\n' "$*"; }

say "1/7 platform"
[[ "$(uname -s)" == "Darwin" && "$(uname -m)" == "arm64" ]] || { echo "localcut needs macOS on Apple Silicon (MLX + VideoToolbox)."; exit 1; }
[[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 26 ]] || { echo "localcut needs macOS 26 or later (its film engine uses the macOS 26 SDK); this Mac: $(sw_vers -productVersion)."; exit 1; }
command -v swift >/dev/null || { echo "localcut needs Swift to build its film engine: install Xcode (App Store) or run: xcode-select --install"; exit 1; }
command -v brew >/dev/null || { echo "Homebrew is required: https://brew.sh — install it, then re-run."; exit 1; }

say "2/7 system packages (ffmpeg-full, uv)"
need=()
brew list --versions ffmpeg-full >/dev/null 2>&1 || need+=(ffmpeg-full)
command -v uv >/dev/null || need+=(uv)
if ((${#need[@]})); then
  if ((YES == 0)); then read -r -p "brew install ${need[*]} ? [y/N] " r; [[ "$r" =~ ^[Yy]$ ]] || { echo "aborted"; exit 1; }; fi
  brew install "${need[@]}"
else echo "already installed"; fi

say "3/7 python environment ($REPO/.venv)"
cd "$REPO"
[[ -d .venv ]] || uv venv --python 3.12 .venv
VIRTUAL_ENV="$REPO/.venv" uv pip install -q -e ".[dev]"

say "4/7 user area"
"$REPO/.venv/bin/localcut" config init-user

if ((LINK)); then
  say "5/7 command on PATH"
  mkdir -p "$HOME/.local/bin"
  ln -sfn "$REPO/.venv/bin/localcut" "$HOME/.local/bin/localcut"
  echo "linked ~/.local/bin/localcut"
  [[ ":$PATH:" == *":$HOME/.local/bin:"* ]] || echo "NOTE: add ~/.local/bin to PATH (e.g. echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.zshrc)"
else say "5/7 skipped linking"; fi

if ((MODELS)); then
  say "6/7 models (Qwen3-ASR-1.7B + ForcedAligner-0.6B, ~6 GB, downloaded once; ~5-20 min on first run)"
  "$REPO/.venv/bin/hf" download Qwen/Qwen3-ASR-1.7B
  "$REPO/.venv/bin/hf" download Qwen/Qwen3-ForcedAligner-0.6B
  echo "models cached"
else say "6/7 skipped model download"; fi

if ((SKILL)); then
  say "7/7 agent skill"
  agents=()
  case "$AGENT" in
    claude) agents=(claude);; codex) agents=(codex);; both) agents=(claude codex);;
    auto) command -v claude >/dev/null && agents+=(claude); command -v codex >/dev/null && agents+=(codex)
          ((${#agents[@]})) || agents=(claude);;
  esac
  for ag in "${agents[@]}"; do
    if [[ $ag == claude ]]; then dir="$HOME/.claude/skills"; name="Claude Code"
    else dir="${CODEX_HOME:-$HOME/.codex}/skills"; name="Codex"; fi
    mkdir -p "$dir"; dst="$dir/localcut"
    if [[ -e "$dst" || -L "$dst" ]] && [[ "$(readlink "$dst")" != "$REPO/skill" ]] && ((FORCE_SKILL == 0)); then
      echo "!! $dst already exists and points to: $(readlink "$dst" || echo '(not a symlink)')"
      echo "   Not replacing it. Re-run with --force-skill to replace, or --no-skill to skip."
      exit 1
    fi
    ln -sfn "$REPO/skill" "$dst"
    echo "registered $dst → $REPO/skill  (restart $name to load it)"
  done
else say "7/7 skipped skill registration"; fi

say "film engine (draws the Mac app's preview and every render)"
(cd "$REPO/app" && swift build -c release --product localcut-engine 2>&1 | tail -1) \
  || { echo "the film engine didn't build — see the error above (cd app && swift build -c release --product localcut-engine)"; exit 1; }

if ((APP)); then
  say "Mac app"
  "$REPO/app/build.sh" --install
  echo "Existing projects check local analysis on open. Optional idle agent review is off by default."
fi

echo "Use localcut update --status offline or localcut update --check for stable releases. The app asks before installing by default. Downgrades download a release from GitHub."
say "verify"
"$REPO/.venv/bin/localcut" doctor
echo
echo "Installed. Try the quickstart:  cd $REPO && examples/quickstart/make_sample.sh   (then follow README → Quickstart)"
