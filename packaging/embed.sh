#!/bin/bash
set -euo pipefail
res=app/build/localcut.app/Contents/Resources
python3 packaging/bottles.py "$1/media"
python3 packaging/media.py "$res/.." "$1/media"
mkdir -p "$res/bin" "$res/src"
ditto "$1/runtime/cpython-3.12.12-macos-aarch64-none" "$res/python"
ditto "$1/site" "$res/python/lib/python3.12/site-packages"
cp packaging/localcut "$res/bin/"
cp -R src/localcut "$res/src/"
cp -R styles skill pyproject.toml "$res/"
find "$res" -type f -name '*.pyc' -delete
