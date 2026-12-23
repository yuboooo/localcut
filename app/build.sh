#!/bin/zsh
# Build the localcut Mac app → app/build/localcut.app
#   app/build.sh                    build
#   app/build.sh --install          build and move to ~/Applications/localcut.app (one copy on the Mac)
#   app/build.sh --open [folder]    build and open (optionally a project folder)
set -e
cd "$(dirname "$0")"
if [[ -n "${LOCALCUT_SPARKLE_DIR:-}" ]]; then
  swift build -c release --disable-automatic-resolution \
    -Xswiftc -DLOCALCUT_DMG -Xswiftc "-F$LOCALCUT_SPARKLE_DIR" \
    -Xlinker "-F$LOCALCUT_SPARKLE_DIR" -Xlinker -rpath -Xlinker @executable_path/../Frameworks
else
  swift build -c release
fi
APP=build/localcut.app
mkdir -p build && touch build/.metadata_never_index      # keep the build copy out of Spotlight / Launchpad
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp .build/release/Localcut "$APP/Contents/MacOS/localcut"
cp .build/release/localcut-engine "$APP/Contents/MacOS/localcut-engine"   # the film engine `localcut render` uses
cp Resources/WhatsNew.txt "$APP/Contents/Resources/"
cp Resources/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
# licenses travel with the app: localcut's own (GPLv3) and those of the code it includes (SwiftTerm, video-use);
# Credits.html is what the standard "About localcut" window shows
cp ../LICENSE "$APP/Contents/Resources/LICENSE.txt"
cp ../THIRD_PARTY_NOTICES.md "$APP/Contents/Resources/THIRD_PARTY_NOTICES.md"
{
  echo '<html><body style="font: 11px -apple-system; white-space: pre-wrap">'
  echo 'localcut — GNU General Public License v3.0 only. Commercial licences are available from the author.'
  echo 'The full licence and the third-party notices are inside the app (Contents/Resources) and in the repository.'
  echo ''
  sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' ../THIRD_PARTY_NOTICES.md
  echo '</body></html>'
} > "$APP/Contents/Resources/Credits.html"
VERSION=$(awk -F'"' '/^version = / {print $2; exit}' ../pyproject.toml)
[[ -n "$VERSION" ]] || exit 1
BUILD="$VERSION"
FEED=https://github.com/yuboooo/localcut/releases/latest/download/appcast.xml
if [[ -n "${LOCALCUT_BETA:-}" ]]; then
  [[ -n "$LOCALCUT_SPARKLE_DIR" && "$LOCALCUT_BETA" == <1-255> ]] || exit 1
  BUILD="${VERSION}b${LOCALCUT_BETA}"
  VERSION="$VERSION-beta.$LOCALCUT_BETA"
  FEED=https://raw.githubusercontent.com/yuboooo/localcut/beta-feed/appcast.xml
  cp ../packaging/BetaNotes.txt "$APP/Contents/Resources/WhatsNew.txt"
fi
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>localcut</string>
  <key>CFBundleDisplayName</key><string>localcut</string>
  <key>CFBundleIdentifier</key><string>dev.localcut.app</string>
  <key>CFBundleExecutable</key><string>localcut</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$BUILD</string>
  <key>LSMinimumSystemVersion</key><string>26.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
</dict></plist>
PLIST
if [[ -n "${LOCALCUT_SPARKLE_DIR:-}" ]]; then
  [[ -z "$1" ]] || exit 1
  mkdir -p "$APP/Contents/Frameworks"
  ditto "$LOCALCUT_SPARKLE_DIR/Sparkle.framework" "$APP/Contents/Frameworks/Sparkle.framework"
  cp "$LOCALCUT_SPARKLE_DIR/LICENSE" "$APP/Contents/Resources/Sparkle-LICENSE.txt"
  plist="$APP/Contents/Info.plist"
  plutil -insert SUFeedURL -string "$FEED" "$plist"
  plutil -insert SUPublicEDKey -string "${SPARKLE_PUBLIC_KEY:?}" "$plist"
  plutil -insert SUEnableAutomaticChecks -bool YES "$plist"
  plutil -insert SUAutomaticallyUpdate -bool NO "$plist"
  plutil -insert SUAllowsAutomaticUpdates -bool YES "$plist"
  plutil -insert SUVerifyUpdateBeforeExtraction -bool YES "$plist"
  plutil -insert SURequireSignedFeed -bool YES "$plist"
else
  plutil -insert LocalcutSource -string "$(cd .. && pwd -P)" "$APP/Contents/Info.plist"
fi
codesign --force --sign - "$APP"
codesign --verify "$APP"
echo "built $PWD/$APP"
if [[ "$1" == "--install" ]]; then
  if plutil -extract SUFeedURL raw ~/Applications/localcut.app/Contents/Info.plist > /dev/null 2>&1; then
    echo "Move the packaged app aside before installing a source build." >&2
    exit 1
  fi
  mkdir -p ~/Applications && rm -rf ~/Applications/localcut.app && mv "$APP" ~/Applications/
  echo "installed ~/Applications/localcut.app"
fi
if [[ "$1" == "--open" ]]; then
  if [[ -n "$2" ]]; then open "$APP" --args "$2"; else open "$APP"; fi
fi
