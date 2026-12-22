#!/bin/bash
set -euo pipefail
[[ "$GITHUB_REF" == refs/heads/main && "$GITHUB_EVENT_NAME" == workflow_dispatch ]]
[[ "$(gh api repos/{owner}/{repo}/commits/main --jq .sha)" == "$GITHUB_SHA" ]]
[[ "$(gh run list --workflow ci.yml --event push --commit "$GITHUB_SHA" --branch main --limit 1 --json conclusion --jq '.[0].conclusion')" == success ]]
version=$(awk -F'"' '/^version = / {print $2; exit}' pyproject.toml)
tag="v$version"
latest=$(gh release view --json tagName --jq .tagName)
python3 - "$latest" "$tag" <<'PY'
import sys
def parts(tag):
    return tuple(map(int, tag.removeprefix("v").split(".")))
if parts(sys.argv[1]) >= parts(sys.argv[2]):
    raise SystemExit("Expected a newer stable version")
PY
[[ -z "$(git ls-remote --tags origin "refs/tags/$tag")" ]]
if [[ "$1" == check ]]; then exit 0; fi
[[ "$1" == publish ]]
dmg="app/build/LocalCut-$version-arm64.dmg"
gh release create "$tag" --draft --target "$GITHUB_SHA" --title "LocalCut $tag" \
   --notes-file app/Resources/WhatsNew.txt "$dmg" app/build/appcast.xml
[[ "$(gh release view "$tag" --json assets --jq '[.assets[] | select(.state=="uploaded")] | length')" == 2 ]]
gh release edit "$tag" --draft=false --latest
[[ "$(gh api "repos/{owner}/{repo}/git/ref/tags/$tag" --jq .object.sha)" == "$GITHUB_SHA" ]]
[[ "$(gh release view --json tagName --jq .tagName)" == "$tag" ]]
