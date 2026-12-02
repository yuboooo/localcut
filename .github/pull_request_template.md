## What & why
<!-- link the issue / TODO.md item -->

## How I verified it
- [ ] `.venv/bin/python -m pytest -q tests` passes
- [ ] `.venv/bin/python scripts/check_docs.py` passes
- [ ] (app changes) `app/build.sh --install` builds and I tried the feature in the app
- [ ] (render changes) quickstart renders and `localcut verify` shows 0 FAIL

## Docs updated (AGENTS.md → "Docs checklist")
<!-- list the files. Both people-facing and agent-facing docs. -->
- [ ] People: README / INSTALL / CONTRIBUTING / in-app text
- [ ] Agents: skill/SKILL.md (how the agent does it, what not to do) / skill/sops / AGENTS.md / CLI help / docstrings
- [ ] TODO.md (done / new), versions if releasing
- [ ] Searched for the old behaviour and names — no stale description left

## Checklist
- [ ] I have read and agree to the [localcut CLA](https://github.com/yuboooo/localcut/blob/main/CLA.md) (first contribution)
- [ ] No footage / audio / transcripts leave the machine; source footage is never modified
- [ ] Generic only: nothing from anyone's own footage, projects, names or paths
- [ ] Agent-neutral (Claude Code and Codex); English everywhere
- [ ] New dependencies / models / assets have redistribution-friendly licenses (listed in README credits)
