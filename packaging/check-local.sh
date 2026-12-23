#!/bin/bash
# Validate the exact committed tree without installing an app or keeping a preview key.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -n "$(git status --porcelain)" ]]; then
    echo "Commit or set aside changes first. This check tests HEAD." >&2
    exit 1
fi
sha=$(git rev-parse HEAD)
echo "Checking LocalCut $sha"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git archive "$sha" | tar -xf - -C "$tmp"
(
    cd "$tmp"
    unset SPARKLE_PUBLIC_KEY SPARKLE_PRIVATE_KEY APPLE_P12_BASE64 APPLE_P12_PASSWORD \
        APPLE_AUTH_KEY_BASE64 APPLE_ISSUER_ID APPLE_KEY_ID
    export LOCALCUT_ISOLATE_MEDIA=1
    unset LOCALCUT_BETA
    if [[ $# == 0 ]]; then
        packaging/build.sh
        packaging/package.sh preview
    else
        [[ $# == 2 && "$1" == --beta && "$2" =~ ^[1-9][0-9]{0,2}$ && "$2" -le 255 ]]
        export LOCALCUT_BETA="$2"
        SPARKLE_PUBLIC_KEY=$(cat packaging/beta-public.txt)
        export SPARKLE_PUBLIC_KEY
        packaging/build.sh
        packaging/package.sh beta
    fi
)
if [[ $# != 0 ]]; then
    dest="app/build/beta-$2-$sha"
    mkdir -p app/build
    mkdir "$dest"
    cp "$tmp"/app/build/LocalCut-*-arm64.dmg "$tmp/app/build/appcast.xml" "$dest/"
    (cd "$dest" && shasum -a 256 *.dmg > SHA256SUMS)
    echo "Beta assets in $dest"
fi
echo "Mac package checks passed for $sha"
