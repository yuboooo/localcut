## What & why
<!-- link the issue / TODO.md item -->

## How I verified it
- [ ] `.venv/bin/python -m pytest -q tests` passes
- [ ] (render changes) quickstart renders and `localcut verify` shows 0 FAIL
- [ ] (review app) `node --check src/localcut/review/static/app.js`; new routes have tests incl. same-origin

## Checklist
- [ ] No footage / audio / transcripts leave the machine; source footage is never modified
- [ ] Docs updated (README / SKILL.md / TODO.md) if behaviour or commands changed
- [ ] New dependencies / models / assets have redistribution-friendly licenses (listed in README credits)
