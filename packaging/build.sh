#!/bin/bash
# Build without access to any production secrets.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(uname -m) == arm64 ]]
out="$PWD/app/build"
tools="$out/tools"
mkdir -p "$tools"
curl --fail --location --retry 3 -o "$tools/sparkle.tar.xz" https://github.com/sparkle-project/Sparkle/releases/download/2.11.0/Sparkle-2.11.0.tar.xz
echo "34940e60a4f8a0b1c3bcbb8a6ecc15a0708b55d0b667e9a3bfc732df354bb89e  $tools/sparkle.tar.xz" | shasum -a 256 -c -
tar -xf "$tools/sparkle.tar.xz" -C "$tools" ./Sparkle.framework ./LICENSE ./bin
if [[ -z "${SPARKLE_PUBLIC_KEY:-}" ]]; then
    umask 077
    openssl rand -base64 32 > "$tools/test-key"
    umask 022
    export SPARKLE_PUBLIC_KEY=$(swift packaging/public.swift "$tools/test-key")
fi
LOCALCUT_SPARKLE_DIR="$tools" app/build.sh
uv python install 3.12.12 --no-bin --install-dir "$tools/runtime"
uv pip install --target "$tools/site" --python "$tools/runtime/cpython-3.12.12-macos-aarch64-none/bin/python3" \
    --require-hashes --no-deps --link-mode copy -r packaging/requirements.lock
packaging/embed.sh "$tools"
