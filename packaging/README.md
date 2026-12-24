# Apple Silicon distribution

Run `packaging/check-local.sh` from a clean Apple Silicon checkout with macOS 26, Xcode, uv 0.11.8 and Homebrew ffmpeg-full (`brew install ffmpeg-full` on the build machine). It checks the current commit in a temporary directory and removes the preview files on exit. It builds the Swift app and engine, embeds Sparkle 2.11.0, CPython 3.12.12, pinned dependencies, presets and the agent skill, then moves a copy to a path with spaces, tests it and verifies a DMG and signed RSS feed. Preview keys are ephemeral. Never distribute these images. GitHub runs Linux tests and docs checks on pull requests and pushes to main. Mac distribution runs only on explicit dispatch. Leave publish unchecked for an optional hosted preview. A production run uses one Mac and repeats the smoke and signature checks on the actual release. Refresh the arm64 Python lock after dependency edits with:

```sh
uv pip compile pyproject.toml --python-version 3.12.12 --python-platform aarch64-apple-darwin --generate-hashes --no-annotate --no-header -o packaging/requirements.lock
```

Write release notes in short paragraphs separated by a blank line. Put a short heading on the first line of each paragraph and its detail below. The generator escapes the text for older Sparkle windows. The native update panel and offline highlights share the same content.

## Local isolation check

Both preview and beta runs of `packaging/check-local.sh` require the host ffmpeg-full command to run, then deny the staged app and its children read access to /opt/homebrew and /usr/local using sandbox-exec. The check fails if the host command remains accessible. It exercises subtitle rendering, H.264 encoding, probing, zscale and app startup before creating the image. Missing sandbox support or a failed check stops the build. This test stays on the local Mac. Keep the separate clean-install and upgrade checks for distribution.

## Media tools

The DMG includes the full ffmpeg-full programs and their native dependencies. The installed Homebrew copy is only a sandbox control. packaging/bottles.py downloads the Apple Silicon bottles pinned in media.lock.json from GHCR, checks SHA-256 and extracts them into disposable build storage. Each entry records the keg version and bottle digest. When refreshing the lock, use compatible builds (currently arm64_sequoia), review all formula and source changes, and refresh the release source attachment. The build checks the arm64 minimum OS of every relocated tool and library against LSMinimumSystemVersion before signing. Test on the oldest supported system as well. Optional data such as OCR language files, Whisper weights and external plugins remains separate. Source users still install ffmpeg-full themselves. The tools use bundle-relative library paths. Keep any runtime-loaded libraries such as SDL3 in the dependency set. Verify the installed programs on a clean Mac without Homebrew.

Before distributing a beta or production image, review the generated Resources/FFmpeg inventory and notices. Provide the corresponding source archives, patches and build instructions for the shipped versions alongside the release. A package manifest alone does not provide corresponding source. Recheck this inventory whenever the Homebrew build changes.

## One-time production setup

Restrict the GitHub Actions **release** environment to protected main. Store these as environment secrets. Use single-line base64 for binary files (`base64 -i FILE | tr -d '\n'`). Do not commit keys, put them in logs or share them in issues.

- `APPLE_P12_BASE64` contains a Developer ID Application identity exported with its private key. Set `APPLE_P12_PASSWORD` to its export password.
- `APPLE_AUTH_KEY_BASE64` contains an App Store Connect team API .p8 key for notarization. Set `APPLE_KEY_ID` and `APPLE_ISSUER_ID` for that key.
- `SPARKLE_PRIVATE_KEY` is the base64 Ed25519 seed exported by Sparkle 2.11's generate_keys. Back it up offline. Set the environment **variable** `SPARKLE_PUBLIC_KEY` to the matching public key. Never regenerate these on each release. See [Sparkle's guide](https://sparkle-project.org/documentation/) before rotating keys.

## Release

Review the dependency licenses, verify a clean Mac installation and exercise upgrade from the previous packaged build before broad rollout. Update pyproject.toml and app/Resources/WhatsNew.txt together. After main CI passes, run `gh workflow run package.yml --ref main -f publish=true`. Only the publish job receives credentials. It checks the main SHA and version, signs nested binaries and the app, notarizes and staples the app and DMG, then signs the final image and feed. Verify the published tag, both assets, Gatekeeper and the in-app update on a clean Mac. If interrupted, inspect drafts and existing tags before retrying. Never move a published tag.

Keep appcast.xml at every Latest release. Clients use GitHub's latest/download redirect, then download the versioned full DMG. Older source clients continue to consume the same Git tag. Do not publish a source-only Latest or replace signed assets in place. A failed production run must leave the previous Latest available.

## Public beta channel

Use only for an explicitly authorized prerelease. Refresh BetaNotes.txt before each beta. On the signing Mac, run `packaging/check-local.sh --beta 1` (increment the number for each new beta). The script checks the committed tree and uses the existing dev.localcut.beta Keychain identity matching beta-public.txt. Keep that key for subsequent betas. The disposable preview and production keys cannot be substituted. Never distribute an ordinary preview.

After CI and merge, verify the tested tree is unchanged. Publish the matching vX.Y.Z-beta.N tag on that commit as a GitHub **prerelease**, with the DMG, SHA256SUMS and signed appcast.xml. Check public downloads before advancing the dedicated beta-feed branch with the exact signed XML. Never rewrite a release or force-push the feed. Confirm Latest is unchanged. The feed uses numeric beta builds such as 0.7.0b1. Keep the stable channel on releases/latest. Beta users migrate manually to the notarized stable app.

For a beta, sign.swift requests the dedicated keychain item once after the image passes validation. macOS controls authorization prompts. The helper checks the public key, supplies the seed to the pinned Sparkle tool through private stdin pipes and verifies both signatures with CryptoKit. No beta key is exported to disk. Ordinary local previews exercise the same signing path using a disposable seed and cross-check the appcast with Sparkle. The production workflow remains separate.
