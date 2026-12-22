# Xiaohongshu vlog editing guide

Use `styles/xiaohongshu-vlog.md` for style context. Adapt these examples to the brief. The user's
current direction takes priority. The main skill defines permission, privacy and delivery boundaries.

## Decide what the viewer should remember

- A request to make a film authorizes a reviewable first cut. Use project settings, confirmed preferences
  and appropriate defaults for open choices. If the user asks for discussion first, leave the cut alone.
  For a focused revision, work directly on the affected part.
- The app prepares new projects and checks existing ones for missing analysis. Treat previous versions as alternatives and inspect relevant moments before inferring intent. Respect opt-out and cancellation. Reuse existing work. For a new project outside the
  app, options include `localcut init <videos_dir> --style xiaohongshu-vlog` and `localcut ingest`.
- Explore the footage in a way suited to the story. Useful leads include a spontaneous reaction, an
  abrupt change of location, a recurring sound or an unexpectedly quiet ending. Check the original when
  distant voices, wind or ambiguous frames make the transcript or contact sheet unreliable.
- Preserve discoveries with lasting value in `localcut insights`. When events form a story, save a
  grounded `localcut story` outline. Reuse existing notes and check stale references.

## Shape the cut

- When music helps, use an authorized source. Ask before downloading. Record title, author, URL, license
  and credit line in `edit/music/LICENSE.md`. For beat-driven passages try `localcut beats <track>` and
  set `[music] file` in project.toml. Let dialogue and natural sound lead where that serves the scene.
- A long process might work as setup, struggle and payoff. Another might need a single uninterrupted
  take. Check the starts and tails of speech, reactions and changes of light across shots.
- Update the requested `edit/cuts/<cut>.yaml` and check `localcut plan --cut <name>`. Protect unrelated
  changes. In the app the preview is the draft. Render only when asked. For a standalone draft use
  `localcut render --draft`, then `localcut verify`. Inspect cut and caption sheets and resolve failures.
- Invite targeted feedback on the creative choices. If a recurring preference emerges across revisions,
  check counterexamples and use `localcut taste propose` only with real feedback evidence. Keep inferred
  preferences pending until the user confirms them. Avoid copying them into handwritten notes.

## When delivery is authorized

- For an approved final render use `localcut render --final` and `localcut verify`. If requested, create
  cover options with `localcut cover`. A 3:4 cover can work for the feed. The user picks the cover.
- After final approval, `localcut deliver` writes the master and FCPXML to `exports/`. A separate
  `--no-music` render can help when adding music within the platform.
- Check credits and distinguish creator advice from verified platform rules. Never auto-publish.
