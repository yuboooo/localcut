# AGENTS.md — for AI agents working on this repository

(Using localcut to edit videos is a different job: that is `skill/SKILL.md`. Installing it: `INSTALL.md`.)

## What is here
- `src/localcut/` — the Python package and the `localcut` CLI (`cli.py` routes subcommands to modules).
  `app_api.py` + `cutdiff.py` are the Mac app's backend (`localcut app serve`); `review/` is the web review app.
- `app/` — the native Mac app (SwiftUI, macOS 26). Build: `app/build.sh --install`.
- `skill/` — the agent skill (`SKILL.md`, `sops/`), linked into `~/.claude/skills` and `~/.codex/skills`.
- `styles/` — built-in platform styles (generic, sourced). `tests/` — `pytest`.

## Rules
Follow [CONTRIBUTING.md](CONTRIBUTING.md) ground rules. The ones agents most often miss:
- **Docs ship with the change.** Every change updates everything that describes it, in the same commit / PR:
  README.md, INSTALL.md, `scripts/install.sh`, `skill/SKILL.md`, TODO.md, this file, CLI help, module docstrings,
  in-app text, versions (`pyproject.toml`, `app/build.sh`). Search for the old behaviour and names before you
  finish; never leave a stale description.
- **Agent-neutral.** Claude Code and Codex are both supported. Don't hard-code one in features or docs.
- **English** everywhere (code, UI, docs, commits, generated file names). Film content may be any language.
- **Generic only.** Nothing from anyone's own footage, projects, names or paths — not in code, tests, docs,
  examples or commit messages.
- **Never touch source footage**; every path inside `edit/` comes from `layout.py`.

## Before you finish
```bash
.venv/bin/python -m pytest -q tests
app/build.sh --install                     # if app/ changed
node --check src/localcut/review/static/app.js   # if the web review app changed
```
