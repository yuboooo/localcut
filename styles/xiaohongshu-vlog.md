# Style: Xiaohongshu (RED) vlog — `xiaohongshu-vlog`

For lifestyle / travel / camping / food vlogs published on Xiaohongshu. Settings live in
`xiaohongshu-vlog.toml`; this file explains the *why*. Workflow checklist: `skill/sops/xiaohongshu-vlog-sop.md`.

Source tags: **[creator]** = creator / blog advice (linked, not verified by the platform),
**[inferred]** = our own judgment. Personal taste does not belong here — it goes in the user's
`~/.config/localcut/preferences.md` or a user style.
**Official Xiaohongshu creator guidelines were not verified** (pages require login; checked 2026-11-28).
Confirm length, aspect ratio and music-copyright rules in the app's Creator Center before publishing.

## Structure
- Open strong in the first 3 seconds (best image or line). Pay the hook off within 30 s
  [creator: skillsmd.top/skills/vivy-yi/xiaohongshu-skills/vlog-creation].
- Section cards: "DAY 1 / DAY 2…" or by event. End on a calm or funny closing image, held ≥ 1 s.
- Length: 1–5 min is mainstream; < 1 min completes best; > 5 min needs a strong story
  [creator: baijiahao.baidu.com/s?id=1842063328853189411]. Default 2–3 min for travel.
- Teasers that reuse later footage and loop-backs to the opening are common but optional —
  ask whether the user prefers strict chronological order [inferred].

## Pacing
- 3–5 s per action, longer for scenery and emotion; 0.5× slow motion only on key moments
  [creator: post.smzdm.com/p/al3g0zrg/].
- Something new every 5–10 s; routine tasks at 2×, emotional beats slower [creator: vivy-yi].
- "Sensory anchors": open important scenes with 2–3 s of isolated ambience (sizzle, crackle, wind)
  [creator: dv123.cn/t/124654-1.html].
- Compress long processes into start → struggle → success.

## Picture
- One look for the whole film [creator: smzdm]. Typical: Japanese-fresh / warm-healing / retro film.
  Start from brightness +5, contrast −5, saturation +3; avoid exaggerated grades [creator: kr-ai-tool.com/17488.html].
- Snow: protect highlights, keep skin from going blue; a cool, low-contrast Japanese-film look suits snow
  better than heavy teal-orange [inferred].
- Aspect: 3:4 vertical (1080×1440) is preferred in the feed; 16:9 is accepted but letterboxed
  [creator: baijiahao]. For 16:9 projects keep subtitles and key action inside the centre 3:4 area [inferred].
- Vertical clips in a 16:9 timeline: centred with a blurred, darkened copy as background [inferred].
- Export: 1080p+, 25–30 fps (or source rate), H.264/HEVC, ≥ 8 Mbps [creator].

## Subtitles
- Plain sans-serif (Source Han Sans / PingFang), white with a soft dark halo, ≤ 12 characters per line,
  never over faces [creator: smzdm]. Short and light, like narration [creator: kr-ai-tool].
- Bilingual for mixed zh/en dialogue: Chinese line on top, English below [inferred].
- Do not use video-use's default 2-word UPPERCASE chunks for Chinese [inferred].
- Text gags that rely on a premise (e.g. genre-parody cards) need narration that sets the premise up [inferred].

## Sound
- Healing vlogs: instrumental, no vocals [creator]; cut to the beat [creator].
- Music at ~10–20 % of voice under speech, 60–80 % in montages [creator: vivy-yi]; final −14 LUFS,
  true peak ≤ −1 dBTP.
- Sound effects ≤ ~8, each tied to something visible.
- Music must be publishable: CC0 / CC BY (credit in the post) or chosen in-app. Recorded commercial
  songs are reference-only [inferred]. Keep `music/LICENSE.md` per project.

## Cover
- 3:4, 1080×1440 [creator]; bright, sharp, expressive faces; short curiosity title [creator: vivy-yi].

## References consulted (2026-11-28)
- skillsmd.top/skills/vivy-yi/xiaohongshu-skills/vlog-creation — generic XHS vlog skill, assumes 9:16.
- github.com/nateherkai/herk-edit-kit — numeric style-guide format (music ≈ −11 dB under voice, −14 LUFS).
- github.com/jasonc00person/claude-copy-style (MIT) — "style card" extraction from reference videos.
- github.com/op7418/guizang-social-card-skill (AGPL-3.0) — 3:4 cover layouts; ideas only, no code copied.
