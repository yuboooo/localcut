#!/bin/zsh
# Generate a 30 s bilingual (zh + en) sample with four shots and a silent "scenery" stretch.
# Uses macOS `say` voices and ffmpeg test sources — no real footage needed.
set -e
OUT=${1:-$HOME/localcut-quickstart}          # outside the repository on purpose
mkdir -p "$OUT"; TMP=$(mktemp -d)
for d in /opt/homebrew/opt/ffmpeg-full/bin /usr/local/opt/ffmpeg-full/bin; do [[ -x $d/ffmpeg ]] && PATH="$d:$PATH"; done
command -v ffmpeg >/dev/null || { echo "ffmpeg not found — run scripts/install.sh first"; exit 1; }
ZH=$(say -v '?' | grep -E 'zh_CN' | head -1 | sed -E 's/ +zh_CN.*//')
EN=$(say -v '?' | grep -E 'en_(US|GB)' | grep -vE 'Bad News|Bahh|Bells|Boing|Bubbles|Cellos|Wobble|Zarvox|Whisper|Jester|Organ|Trinoids|Superstar|Good News|Albert' | head -1 | sed -E 's/ +en_.*//')
[[ -n "$ZH" ]] || { echo "No Chinese (zh_CN) system voice. Add one: System Settings → Accessibility → Spoken Content → System Voice → Manage Voices → Chinese (China mainland)."; exit 1; }
echo "voices: zh='$ZH' en='$EN'"
say -v "$ZH" -o $TMP/a1.aiff "大家好，今天我们去山里拍风景。"
say -v "$EN" -o $TMP/a2.aiff "This is a quick test of the local transcription pipeline."
say -v "$ZH" -o $TMP/a3.aiff "这里的 sunset 特别漂亮，我们等一下再拍一段 timelapse。"
say -v "$EN" -o $TMP/a4.aiff "Okay, let's wrap up and head back."
ffmpeg -y -v error \
 -f lavfi -i "gradients=s=1920x1080:r=30:c0=0x1e5799:c1=0x7db9e8:speed=0.02:d=8" \
 -f lavfi -i "mandelbrot=s=1920x1080:r=30,trim=duration=5" \
 -f lavfi -i "life=s=1920x1080:r=30:mold=10:ratio=0.1:death_color=#204020:life_color=#a0e080,trim=duration=5" \
 -f lavfi -i "gradients=s=1920x1080:r=30:c0=0xff7e00:c1=0x7a1fa2:speed=0.03:d=12" \
 -i $TMP/a1.aiff -i $TMP/a2.aiff -i $TMP/a3.aiff -i $TMP/a4.aiff \
 -f lavfi -i "anoisesrc=c=pink:a=0.004:d=30:r=48000" \
 -filter_complex "[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0,format=yuv420p[v];\
[4:a]adelay=500|500[x1];[5:a]adelay=4600|4600[x2];[6:a]adelay=18500|18500[x3];[7:a]adelay=25000|25000[x4];\
[8:a][x1][x2][x3][x4]amix=inputs=5:duration=first:normalize=0,aresample=48000,pan=stereo|c0=c0|c1=c0[a]" \
 -map "[v]" -map "[a]" -t 30 -c:v libx264 -crf 18 -c:a aac -b:a 192k "$OUT/sample_0001.mp4"
rm -rf $TMP
echo "sample → $OUT/sample_0001.mp4"
