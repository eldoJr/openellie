#!/usr/bin/env bash
# Build Ellie for the desktop (the Option-Space launcher) into ~/Applications/Ellie.app.
#
#   scripts/build-launcher.sh          # build, install and start it
#
# It is signed with your Apple Development identity if Xcode created one (ad hoc
# otherwise). Nothing is downloaded. It starts at login; turn that off in System Settings >
# General > Login Items.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$HOME/Applications/Ellie.app"

cd "$ROOT/mac/EllieLauncher"
swift build -c release --arch arm64 >/dev/null
BIN="$(swift build -c release --arch arm64 --show-bin-path)/EllieLauncher"

# Quit a running copy so it can be replaced.
osascript -e 'tell application id "dev.openellie.launcher" to quit' >/dev/null 2>&1 || true
sleep 1

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/Ellie"

# The app icon, from the project logo.
ICONSET="$(mktemp -d)/Ellie.iconset"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
  sips -z $size $size "$ROOT/assets/logo/icon-default.png" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
  double=$((size * 2))
  sips -z $double $double "$ROOT/assets/logo/icon-default.png" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/Ellie.icns"
rm -rf "$(dirname "$ICONSET")"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>dev.openellie.launcher</string>
  <key>CFBundleName</key><string>Ellie</string>
  <key>CFBundleDisplayName</key><string>Ellie</string>
  <key>CFBundleExecutable</key><string>Ellie</string>
  <key>CFBundleIconFile</key><string>Ellie</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>15.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHumanReadableCopyright</key><string>MIT License</string>
</dict>
</plist>
PLIST

IDENTITY="$(security find-identity -v -p codesigning 2>/dev/null | sed -n 's/.*"\(Apple Development: [^"]*\)".*/\1/p' | head -1)"
codesign --force --sign "${IDENTITY:--}" --identifier dev.openellie.launcher "$APP" >/dev/null
echo "Signed with: ${IDENTITY:-ad hoc}"
echo "Installed $APP"
open "$APP"
echo "Started. Press Option-Space to open Ellie."
