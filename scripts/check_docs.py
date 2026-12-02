#!/usr/bin/env python3
"""Fail when something users or agents can use isn't documented for both of them.

Checks that every `localcut` command, every cut-list field the planner reads and every folder `localcut init`
creates appears in README.md (people) and skill/SKILL.md (agents). Run by CI; run it yourself before a commit:
    .venv/bin/python scripts/check_docs.py
Add a real exemption below (with the reason) instead of weakening a check.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from localcut import cli  # noqa: E402

README = (ROOT / "README.md").read_text(encoding="utf-8")
SKILL = (ROOT / "skill" / "SKILL.md").read_text(encoding="utf-8")
PLANNER = (ROOT / "src/localcut/planner.py").read_text(encoding="utf-8")

# not for agents: the Mac app's own JSON backend
SKILL_EXEMPT_COMMANDS = {"app": "the Mac app's backend (agents edit the cut list instead)"}
# read by the planner but not something people write
INTERNAL_FIELDS = {"creation_time"}

problems: list[str] = []

for cmd in sorted(set(cli.COMMANDS) | set(cli.PASSTHROUGH)):
    if f"`localcut {cmd}" not in README:
        problems.append(f"README: command `localcut {cmd}` is not in the Commands table")
    if cmd not in SKILL_EXEMPT_COMMANDS and f"localcut {cmd}" not in SKILL:
        problems.append(f"SKILL.md: command `localcut {cmd}` is not described for agents")

fields = set(re.findall(r'\bs(?:\.get\(|\[)"([a-z_]+)"', PLANNER))
passthrough = re.search(r"for k_in, k_out in \((.*?)\):", PLANNER, re.S)
if passthrough:
    fields |= set(re.findall(r'\("([a-z_]+)",', passthrough.group(1)))
for f in sorted(fields - INTERNAL_FIELDS):
    if not re.search(rf"`{f}`|\b{f}:", README):
        problems.append(f"README: cut-list field `{f}` is not documented in “Cut lists”")
    if not re.search(rf"\b{f}\b", SKILL):
        problems.append(f"SKILL.md: cut-list field `{f}` is not documented for agents")

layout = (ROOT / "src/localcut/layout.py").read_text(encoding="utf-8")
ensure = re.search(r"def ensure\(self\).*?for d in \((.*?)\):", layout, re.S)
for name in re.findall(r"self\.([a-z_]+)", ensure.group(1) if ensure else ""):
    folder = {"cuts": "cuts/", "music": "music/", "covers": "covers/", "exports": "exports/", "renders": "renders/",
              "review": "review/", "work": "work/"}.get(name, name + "/")
    if folder not in README:
        problems.append(f"README: project folder `{folder}` is not in “Project layout”")
    if folder not in SKILL:
        problems.append(f"SKILL.md: project folder `{folder}` is not in the skill's project layout")

if problems:
    print("Docs are behind the code:\n  " + "\n  ".join(problems))
    print("\nSee the docs checklist in AGENTS.md.")
    sys.exit(1)
print(f"docs check: {len(set(cli.COMMANDS) | set(cli.PASSTHROUGH))} commands, {len(fields - INTERNAL_FIELDS)} cut-list fields, "
      "project folders — all documented for people and agents")
