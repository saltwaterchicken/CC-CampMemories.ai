#!/bin/bash
# Builds "CC CampMemories.ai (mock-up).app", a window for docs/mac-app-mockup.html that can live in the Dock.
# The app carries its own copy of the mock-up (macOS won't let a new app read the Documents folder
# without asking), so run this again whenever docs/mac-app-mockup.html changes. It takes a few seconds.
#
# Usage: mac-app/mockup-viewer/build.sh [destination folder]    (default: ~/Applications)
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
dest="${1:-$HOME/Applications}"
app="$dest/CC CampMemories.ai (mock-up).app"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

mkdir -p "$dest"
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"

echo "Compiling…"
swiftc -O -o "$app/Contents/MacOS/CampMemoriesMockup" "$here/main.swift" -framework Cocoa -framework WebKit

echo "Drawing the icon…"
swift "$here/icon.swift" "$work/icon.png"
mkdir "$work/AppIcon.iconset"
for s in 16 32 128 256 512; do
  sips -z "$s" "$s" "$work/icon.png" --out "$work/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2))
  sips -z "$d" "$d" "$work/icon.png" --out "$work/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$work/AppIcon.iconset" -o "$app/Contents/Resources/AppIcon.icns"

cp "$here/Info.plist" "$app/Contents/Info.plist"
cp "$repo/docs/mac-app-mockup.html" "$app/Contents/Resources/"
codesign --force --sign - "$app" >/dev/null 2>&1 || echo "(not signed; it still runs on this Mac)"

echo "Built: $app"
