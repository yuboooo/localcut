# SOP: Xiaohongshu vlog — footage to publish

Style rules: `styles/xiaohongshu-vlog.md`. This SOP is the order of work and the checks at each step.
Talk to the user in their language; explain each editing term once in one sentence.

## 0. Before starting
- [ ] `localcut doctor` passes.
- [ ] Read `<edit>/project.toml` and `<edit>/project.md` (preferences). Precedence: project > style > defaults.
- [ ] Confirm deliverables: aspect, target length, subtitles, music source.
- [ ] Source footage is read-only. Everything is written under `<videos_dir>/edit/`.

## 1. Inventory
- [ ] `localcut init <videos_dir> --style xiaohongshu-vlog` (once), then `localcut ingest`.
- [ ] Read every contact sheet in `edit/work/scenes/*_sheet.jpg`; list best scenery, funny / emotional lines,
      hook candidates, ending candidates, cover candidates. Note shooting times (`ffprobe` creation time).
- [ ] Treat transcription of wind / distant voices as unreliable (spurious foreign-language words).
- [ ] Non-speech sounds the user mentions (wildlife, rain): find them in a spectrogram, not the transcript.

## 2. Music
- [ ] Publishable source only (CC0 / CC BY / platform library). Ask before downloading (e.g. incompetech.com, CC BY 4.0). Record title, author, URL, license, credit line
      in `edit/music/LICENSE.md`.
- [ ] `localcut beats edit/music/<track>`; set `[music] file` in project.toml.
- [ ] Big changes (new day / section) on bar starts; montage shots 1–2 bars; dialogue in low-energy sections.

## 3. Plan (needs the user's OK before cutting)
- [ ] Describe in plain language: opening, sections, which clips, approximate length, ending, grade, subtitles,
      music + credit, cover. Wait for approval.

## 4. Cut
- [ ] Write `edit/cuts/main.yaml` (other versions: `cuts/short.yaml` …); `localcut plan --cut <name>` (frame-exact, beat-synced, repeat check).
- [ ] Dialogue edges on word boundaries, 30–80 ms before / 80–150 ms after.
- [ ] Long processes → start / struggle / success; routine at 2×; scenery 1–3 s.
- [ ] One look; test on 3–4 representative frames (snow, skin, night) before rendering.

## 5. Draft → self-check → show
- [ ] `localcut render --draft` (720p).
- [ ] `localcut verify` (checks the newest render); open `cuts.jpg` and `captions.jpg`. Fix every FAIL;
      explain every WARN (e.g. a "pop" that is really a crackle in the source). Max 3 fix passes.
- [ ] The cut sheet is in `renders/<cut>/.meta/<render>/cut_sheet.md`; suggest `localcut review` (player + cut sheet + comments + approvals).
- [ ] Next turn: `localcut feedback`, fix each open comment, `localcut feedback --done <ids>`.
- [ ] Tell the user: path, length, loudness, what was checked/fixed, what needs their ears.

## 6. Final
- [ ] `localcut render --final` (settings from project.toml, e.g. 2160p HEVC 10-bit); `localcut verify`.
- [ ] After the user approves the final: `localcut deliver` (→ `exports/<project>-<cut>-v<NNN>.mp4` + `.fcpxml`);
      cover options with `localcut cover … -o covers/…` (3:4 1080×1440 for the feed, plus 16:9) → the user
      picks one in the app; `localcut deliver` embeds it and copies it to `exports/`. Only deliverables go in `exports/`.
- [ ] Optional no-music version: `localcut render --final --no-music` (→ `<cut>-v<NNN>-final-nomusic.mp4`).
- [ ] Publishing checklist: title idea, music credit line, note that platform rules are unverified.

## 7. Wrap up
- [ ] Append a session entry to `project.md`. Feedback about this film → project.md;
      about the style in general → the style file; unclear → ask.
