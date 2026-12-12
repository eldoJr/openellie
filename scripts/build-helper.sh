#!/usr/bin/env bash
# Build "Ellie Helper.app" (calendars and contacts) and install it in ~/.openellie/helper.
#
#   scripts/build-helper.sh
#
# The app bundle gives macOS a name to show in its permission prompts ("Ellie Helper wants
# access to your calendars"). It is signed on this Mac; nothing is downloaded.
set -euo pipefail
cd "$(dirname "$0")/../mac/EllieHelper"
STATE="${OPENELLIE_HOME:-$HOME/.openellie}"
APP="$STATE/helper/Ellie Helper.app"

swift build -c release --arch arm64 >/dev/null
BIN="$(swift build -c release --arch arm64 --show-bin-path)/EllieHelper"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"
cp "$BIN" "$APP/Contents/MacOS/Ellie Helper"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>dev.openellie.helper</string>
  <key>CFBundleName</key><string>Ellie Helper</string>
  <key>CFBundleDisplayName</key><string>Ellie Helper</string>
  <key>CFBundleExecutable</key><string>Ellie Helper</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSCalendarsFullAccessUsageDescription</key>
  <string>Ellie reads your calendars to answer questions about your schedule, and adds events only after you approve them.</string>
  <key>NSAppleEventsUsageDescription</key>
  <string>Ellie reads your email and Apple Notes when you ask, and sends an email or changes a note only after you approve the exact text.</string>
  <key>NSContactsUsageDescription</key>
  <string>Ellie looks up people in your contacts when you ask, for example to find an email address.</string>
</dict>
</plist>
PLIST
# Sign with your Apple Development identity if Xcode created one, so macOS keeps the
# calendar and contacts permission across rebuilds. Otherwise sign ad hoc (permission is
# asked again after each rebuild).
IDENTITY="$(security find-identity -v -p codesigning 2>/dev/null | sed -n 's/.*"\(Apple Development: [^"]*\)".*/\1/p' | head -1)"
codesign --force --sign "${IDENTITY:--}" --identifier dev.openellie.helper "$APP" >/dev/null
echo "Signed with: ${IDENTITY:-ad hoc}"
chmod 700 "$STATE/helper"
echo "Installed $APP"
