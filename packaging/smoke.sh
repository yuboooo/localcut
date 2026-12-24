#!/bin/bash
set -euo pipefail
# Build tools need Homebrew. Restrict only the staged app and its subprocesses.
if [[ ${LOCALCUT_ISOLATE_MEDIA:-} == 1 ]]; then
    control=/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg
    if [[ ${3:-} != --isolated ]]; then
        "$control" -version >/dev/null
        exec /usr/bin/sandbox-exec -p '(version 1)(allow default)
            (deny file-read* (subpath "/opt/homebrew") (subpath "/usr/local"))' \
            /bin/bash "$0" "$1" "$2" --isolated
    fi
    if [[ -r "$control" ]] || "$control" -version >/dev/null 2>&1; then
        echo "Media isolation failed: Homebrew is still accessible" >&2
        exit 1
    fi
    echo "Verified Homebrew isolation"
fi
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
# Use a relative subtitle path so spaces and filter syntax in HOME are harmless.
(
    cd "$HOME"
    printf '1\n00:00:00,000 --> 00:00:01,000\nLocalCut\n' > caption.srt
    "$bin/ffmpeg" -v error -f lavfi -i testsrc2=size=320x180:rate=2:duration=1 \
        -vf eq=contrast=1.03,subtitles=caption.srt -an -c:v libx264 "$HOME/probe.mp4"
    "$bin/ffprobe" -v error -show_entries stream=codec_name "$HOME/probe.mp4" | grep -Fx 'codec_name=h264'
    "$bin/ffmpeg" -v error -i probe.mp4 -vf zscale=w=160:h=90 -frames:v 1 scaled.png
    test -s scaled.png
)
"$cli" app setup | "$res/python/bin/python3.12" -IB -c 'import json, sys; s=json.load(sys.stdin); assert s["engine"] and not s["missing"] and not s["mediaError"] and set(s["speech"]) == {"model", "aligner"}'
"$cli" app projects | grep '"projects"'
if "$cli" update --check 2>"$HOME/error"; then exit 1; fi
grep 'packaged Mac app' "$HOME/error"
"$res/python/bin/python3.12" -IB -c 'import cv2, numpy, numba, yaml, mlx.core'
"$app/Contents/MacOS/localcut" --update-probe
codesign --verify --deep --strict "$app"
