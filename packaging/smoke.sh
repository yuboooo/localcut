#!/bin/bash
set -euo pipefail
app="$1"
res="$app/Contents/Resources"
export HOME="$2" LOCALCUT_HOME="$2/config" PATH=/usr/bin:/bin
mkdir -p "$HOME"
cli="$res/bin/localcut"
"$cli" --help > /dev/null
"$cli" app setup | "$res/python/bin/python3.12" -IB -c 'import json, sys; s=json.load(sys.stdin); assert s["engine"] and set(s["speech"]) == {"model", "aligner"}'
"$cli" app projects | grep '"projects"'
if "$cli" update --check 2>"$HOME/error"; then exit 1; fi
grep 'packaged Mac app' "$HOME/error"
"$res/python/bin/python3.12" -IB -c 'import cv2, numpy, numba, yaml, mlx.core'
"$app/Contents/MacOS/localcut" --update-probe
codesign --verify --deep --strict "$app"
