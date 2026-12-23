#!/bin/bash
set -euo pipefail
app="$1"
res="$app/Contents/Resources"
export HOME="$2" LOCALCUT_HOME="$2/config" PATH=/usr/bin:/bin
mkdir -p "$HOME"
cli="$res/bin/localcut"
"$cli" --help > /dev/null
bin="$app/Contents/MacOS"
for tool in ffmpeg ffprobe ffplay; do
    "$bin/$tool" -version > "$HOME/$tool.txt"
done
"$bin/ffmpeg" -v error -f lavfi -i testsrc2=size=320x180:rate=2:duration=1 \
    -vf eq=contrast=1.03 -an -c:v libx264 "$HOME/probe.mp4"
"$bin/ffprobe" -v error -show_entries stream=codec_name "$HOME/probe.mp4" | grep -Fx 'codec_name=h264'
"$cli" app setup | "$res/python/bin/python3.12" -IB -c 'import json, sys; s=json.load(sys.stdin); assert s["engine"] and not s["missing"] and set(s["speech"]) == {"model", "aligner"}'
"$cli" app projects | grep '"projects"'
if "$cli" update --check 2>"$HOME/error"; then exit 1; fi
grep 'packaged Mac app' "$HOME/error"
"$res/python/bin/python3.12" -IB -c 'import cv2, numpy, numba, yaml, mlx.core'
"$app/Contents/MacOS/localcut" --update-probe
codesign --verify --deep --strict "$app"
