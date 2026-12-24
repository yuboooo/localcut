# AGENTS.md — for AI agents working on this repository

(Using localcut to edit videos is a different job: that is `skill/SKILL.md`. Installing it: `INSTALL.md`.)

## What is here
- `src/localcut/` — the Python package and the `localcut` CLI (`cli.py` routes subcommands to modules).
  `app_api.py` + `cutdiff.py` are the Mac app's backend (`localcut app serve`). The Mac app is the only UI
  (the web review app was removed in 0.5 — don't bring it back or point users to it).
- `app/` — the native Mac app (SwiftUI, macOS 26) and the **film engine** `LocalcutEngine` (Swift library +
  `localcut-engine` CLI: AVFoundation + Core Image + VideoToolbox). One engine draws the app's preview and every
  `localcut render`, from the plan `src/localcut/film.py` builds — change how a frame or the
  sound looks there, never in only one of preview / export. There is no other renderer (since 0.5): don't add an
  ffmpeg render path back. Requirements: macOS 26+, Apple Silicon, Xcode. Build: `app/build.sh --install` (engine only: `cd app && swift build -c release --product localcut-engine`).
- `skill/` — the agent skill (`SKILL.md`, `sops/`), linked into `~/.claude/skills` and `~/.codex/skills`.
- `styles/` — built-in platform styles (generic, sourced). `tests/` — `pytest`.

- `moments.py` and `evidence.py` expose source evidence on demand. `feedback.py` keeps bounded local
  decisions. Keep creative interpretation in the agent and confirmed preferences separate from observations.

- Project identity: Layout.display_name is the user-facing title. Layout.project_name is the export
  prefix. Never infer a cut link from an outline title. Missing links are project-wide.
- Notebook contracts: `insights.py` owns immutable observation IDs, `story.py` expands references,
  `taste.py` handles review and scope. Keep `EditingNotebook.swift`, app dispatch and CLI schemas aligned.
  Never mirror notebook decisions into handwritten preferences.

- `creative_context.py` provides a compact data-only snapshot. Keep tool choice with the agent. A new
  project has no automatic model prompt. Preserve skip, cancel and incomplete states when changing prep.

- `maintenance.py` reconciles work under the ingest lock. Reopening must preserve manual pauses,
  approved cuts and valid caches. `history.py` shares one fingerprint between the brief and both review
  routes. `reflection.py` is metered and opt-in. Test it with fixtures only. Keep provider input free
  of project text and media. Rebuild notebook evidence only when the packet digest matches. A model response must never approve a preference or touch a cut.

The optional LocalCore link in the brief is read-only. Only expose an exact
project match. Never run external tools from the brief, read note bodies there,
or mirror notebook preferences into Markdown. Test using synthetic homes.

## Distribution
Packaged builds use LOCALCUT_DMG, Sparkle and bundled ffmpeg-full. Keep Homebrew discovery in source installs. Keep source checkout detection and updates out of that path. Read packaging/README.md before changing signing or releasing. Keep private keys out of builds and tests.

## Source releases
Keep update policy in SoftwareUpdates and distribution behind UpdateProvider. The source provider calls
`localcut update` outside any project. Keep `--status` offline and launch checks fresh with a single three-second network deadline. Refresh app/Resources/WhatsNew.txt
when releasing. Verify installed probes, automatic failure recovery, online downgrade and pruning in disposable installations. Never update a user's
development checkout in place. See CONTRIBUTING.md for the stable version contract.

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
- **License: GPL-3.0-only** (commercial licences too, so contributions need the CLA). Never copy code that isn't
  GPLv3-compatible; when you copy compatible code (or bundle a library into the app), add its notice to
  `THIRD_PARTY_NOTICES.md` and the README credits.

## Docs checklist — run it before every commit (local ones too)
Each change touches people-facing docs (README, INSTALL, CONTRIBUTING, in-app text) **and** agent-facing docs
(`skill/SKILL.md`, `skill/sops/`, this file, CLI help, module docstrings). Tick every row that applies:

| You changed … | Update |
|---|---|
| a cut-list field | README "Cut lists" · SKILL cut-list example comment · planner/render docstrings |
| a CLI command / flag | README "Commands" · SKILL tool table · `cli.py` docstring · the command's `--help` |
| a `project.toml` key / config default | `config.py` DEFAULTS comment · README `project.toml` example · SKILL (how the agent sets it) |
| a folder or file inside `edit/` | `layout.py` (docstring, README template, `ensure`) · README "Project layout" · SKILL layout · `manage.py` KEEP_TOP |
| an app feature | README "Mac app" · SKILL "Inside the Mac app" (what the agent should do / not do) · TODO |
| an app ↔ backend method | `app_api.py` docstring |
| install / requirements | INSTALL.md · `scripts/install.sh` · README "Install" |
| anything user-visible | TODO (done / new) · version in `pyproject.toml` (also read by `app/build.sh`) when releasing |

`scripts/check_docs.py` (also in CI) fails when a command, cut-list field or project folder is missing from README or
SKILL.md — it can't judge *how well* something is explained, so the table above still applies. Then search for the old behaviour and names (`grep -rn "<old>" README.md INSTALL.md AGENTS.md CONTRIBUTING.md skill src app`)
and ask: *could a new user — and their agent — do this from the docs alone?*

## Before you finish
```bash
.venv/bin/python -m pytest -q tests
.venv/bin/python scripts/check_docs.py
app/build.sh --install                     # if app/ changed
```
For layout checks with existing footage, add `LOCALCUT_SELFTEST_DESIGN=1` to the app self-test
environment below. Inspect the wide and narrow snapshots with each sidebar visible.
Use `settings` or `export` instead of `1` to inspect a sheet. Design mode skips agent launch
and automatic maintenance. Use a disposable copy for staging pending changes.

For app changes, also try them in the real app without clicking: `LOCALCUT_SELFTEST=1 LOCALCUT_SNAPSHOT=<dir>`
on a throwaway project copy (modes in CONTRIBUTING.md → "Checking app changes").
