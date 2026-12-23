#!/bin/bash
# Run in a fresh checkout after build.sh. Only a disposable runner may import credentials.
set -euo pipefail
cd "$(dirname "$0")/.."
out="$PWD/app/build"
app="$out/localcut.app"
tools="$out/tools"
sign="$tools/bin/sign_update"
version=$(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist")
dmg="$out/LocalCut-$version-arm64.dmg"
feed="$out/appcast.xml"
tmp=$(mktemp -d)
tmp=$(realpath "$tmp")
keychain="$tmp/build.keychain-db"
cleanup() {
    if [[ -e "$keychain" ]]; then security delete-keychain "$keychain"; fi
    if [[ -d "$tmp/Disk Image/localcut.app" ]]; then
        /System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister \
            -u "$tmp/Disk Image/localcut.app" >/dev/null 2>&1 || true
    fi
    rm -rf "$tmp"
}
trap cleanup EXIT
swiftc app/Sources/Localcut/UpdatePreference.swift tests/UpdatePreferenceTests.swift -o "$tmp/check-preferences"
"$tmp/check-preferences"

notarize() {
    local file="$1"
    xcrun notarytool submit "$file" --key "$tmp/AuthKey.p8" --key-id "$APPLE_KEY_ID" \
        --issuer "$APPLE_ISSUER_ID" --wait --output-format json > "$tmp/result.json"
    cat "$tmp/result.json"
    [[ $(plutil -extract status raw "$tmp/result.json") == Accepted ]]
}
seal() {
    codesign --force --timestamp --options runtime --sign "$identity" "$@"
}

key_source="$tmp/key"
if [[ "$version" == *-beta.* ]]; then
    [[ "${1:-preview}" == beta ]]
else
    [[ "${1:-preview}" != beta ]]
fi
case "${1:-preview}" in
beta)
    [[ ! -f "$tools/test-key" ]]
    key_source=beta
    public=$(cat packaging/beta-public.txt)
    [[ "$(plutil -extract SUFeedURL raw "$app/Contents/Info.plist")" == https://raw.githubusercontent.com/yuboooo/localcut/beta-feed/appcast.xml ]]
    codesign --force --sign - "$app"
    ;;
release)
    [[ "$GITHUB_ACTIONS" == true && "$GITHUB_REF" == refs/heads/main && "$GITHUB_EVENT_NAME" == workflow_dispatch ]]
    [[ ! -f "$tools/test-key" ]]
    (umask 077
     printf %s "${SPARKLE_PRIVATE_KEY:?}" > "$tmp/key"
     printf %s "${APPLE_P12_BASE64:?}" | base64 -D > "$tmp/cert.p12"
     printf %s "${APPLE_AUTH_KEY_BASE64:?}" | base64 -D > "$tmp/AuthKey.p8")
    unset SPARKLE_PRIVATE_KEY APPLE_P12_BASE64 APPLE_AUTH_KEY_BASE64
    password=$(openssl rand -hex 24)
    security create-keychain -p "$password" "$keychain"
    security set-keychain-settings -lut 3600 "$keychain"
    security unlock-keychain -p "$password" "$keychain"
    security import "$tmp/cert.p12" -k "$keychain" -P "${APPLE_P12_PASSWORD:?}" -T /usr/bin/codesign
    unset APPLE_P12_PASSWORD
    security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$password" "$keychain" >/dev/null
    security list-keychains -d user -s "$keychain"
    identity=$(security find-identity -v -p codesigning "$keychain" | awk '/"Developer ID Application:/{print $2}')
    [[ "$identity" =~ ^[A-F0-9]{40}$ ]]
    # Sign native extensions even when a wheel omits the executable bit.
    runtime="$app/Contents/Resources/python"
    find "$runtime" -type f -exec file -N -F '|' {} + > "$tmp/types"
    while IFS='|' read -r path kind; do
        if [[ "$kind" == *Mach-O* && "$kind" != *object* ]]; then seal "$path"; fi
    done < "$tmp/types"
    for binary in "$app"/Contents/Frameworks/*.dylib "$app"/Contents/MacOS/{ffmpeg,ffprobe,ffplay}; do
        seal "$binary"
    done
    seal "$app/Contents/MacOS/localcut-engine"
    framework="$app/Contents/Frameworks/Sparkle.framework"
    nested="$framework/Versions/B"
    for helper in "$nested"/XPCServices/*.xpc "$nested/Updater.app" "$nested/Autoupdate"; do
        seal --preserve-metadata=entitlements "$helper"
    done
    seal "$framework"
    seal "$app"
    ditto -c -k --keepParent "$app" "$tmp/app.zip"
    notarize "$tmp/app.zip"
    xcrun stapler staple "$app"
    spctl --assess --type execute --verbose "$app"
    ;;
preview)
    cp "$tools/test-key" "$tmp/key"
    codesign --force --sign - "$app"
    ;;
*) exit 2 ;;
esac
if [[ "${1:-preview}" != beta ]]; then
    public=$(swift packaging/public.swift "$tmp/key")
fi
[[ "$public" == "$(plutil -extract SUPublicEDKey raw "$app/Contents/Info.plist")" ]]
stage="$tmp/Disk Image"
mkdir "$stage"
ditto "$app" "$stage/localcut.app"
ln -s /Applications "$stage/Applications"
packaging/smoke.sh "$stage/localcut.app" "$tmp/home"
hdiutil create -fs HFS+ -srcfolder "$stage" -volname LocalCut -format UDZO "$dmg"
if [[ "${1:-preview}" == release ]]; then
    codesign --timestamp --sign "$identity" "$dmg"
    notarize "$dmg"
    xcrun stapler staple "$dmg"
    xcrun stapler validate "$dmg"
    spctl --assess --type open --context context:primary-signature "$dmg"
fi
hdiutil verify "$dmg"
if [[ "${1:-preview}" == release ]]; then
    sig=$("$sign" -p -f "$tmp/key" "$dmg")
    "$sign" --verify -f "$tmp/key" "$dmg" "$sig"
    python3 packaging/feed.py "$dmg" "$sig" "$version"
    "$sign" -f "$tmp/key" "$feed"
    "$sign" --verify -f "$tmp/key" "$feed"
else
    swift packaging/sign.swift "$key_source" "$public" "$sign" "$dmg" "$feed" "$version"
    if [[ "${1:-preview}" == preview ]]; then
        "$sign" --verify -f "$tmp/key" "$feed"
    fi
fi
