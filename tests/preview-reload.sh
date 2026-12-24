#!/bin/bash
# Native regression test on macOS with Xcode and FFmpeg. No project files required.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export CLANG_MODULE_CACHE_PATH="$tmp/cache"
ffmpeg -v error -f lavfi -i color=s=320x180:r=60000/1001:d=3 -an -c:v libx264 "$tmp/clip.mp4"
swiftc -swift-version 5 -emit-library -emit-module -module-name LocalcutEngine \
    -emit-module-path "$tmp/LocalcutEngine.swiftmodule" app/Sources/LocalcutEngine/*.swift \
    -o "$tmp/libLocalcutEngine.dylib"
swiftc -swift-version 5 -I "$tmp" -L "$tmp" -lLocalcutEngine \
    app/Sources/Localcut/{JSON,Models,PreviewEngine}.swift tests/PreviewReloadTests.swift -o "$tmp/test"
"$tmp/test" "$tmp/clip.mp4"
