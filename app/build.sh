#!/bin/zsh
# Build the localcut Mac app → app/build/localcut.app
#   app/build.sh                    build
#   app/build.sh --install          build and move to ~/Applications/localcut.app (one copy on the Mac)
#   app/build.sh --open [folder]    build and open (optionally a project folder)
set -e
cd "$(dirname "$0")"
swift build -c release
APP=build/localcut.app
mkdir -p build && touch build/.metadata_never_index      # keep the build copy out of Spotlight / Launchpad
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp .build/release/Localcut "$APP/Contents/MacOS/localcut"
cp .build/release/localcut-engine "$APP/Contents/MacOS/localcut-engine"   # the film engine `localcut render` uses
cp Resources/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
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
  <key>CFBundleShortVersionString</key><string>0.4.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>26.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
</dict></plist>
PLIST
codesign --force --sign - "$APP" >/dev/null 2>&1 || true
echo "built $PWD/$APP"
if [[ "$1" == "--install" ]]; then
  mkdir -p ~/Applications && rm -rf ~/Applications/localcut.app && mv "$APP" ~/Applications/
  echo "installed ~/Applications/localcut.app"
fi
if [[ "$1" == "--open" ]]; then
  if [[ -n "$2" ]]; then open "$APP" --args "$2"; else open "$APP"; fi
fi
