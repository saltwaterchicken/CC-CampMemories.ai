#!/bin/bash
# Builds "CC CampMemories.ai.app", the Mac's menu-bar app (setup, shares, background worker, status).
#
# The app carries what the Mac needs besides ffmpeg:
#   - the worker's code (prototype/: pyproject.toml, uv.lock, src), which it installs into Application Support;
#   - uv, which sets up Python 3.12 and the worker's packages there. It's copied from this Mac's uv (Homebrew's
#     is a single file that uses only macOS's own libraries; the build checks that), with its licences.
# ffmpeg still comes from Homebrew for now (brew install ffmpeg).
#
# Usage: mac-app/CampMemories/build.sh [destination folder] [--zip]
#   default destination: mac-app/build (not in git). Drag the app from there into Applications.
#   --zip also makes "CC CampMemories.ai.zip" beside it, to copy to another Mac.
# Needs: Xcode's command-line tools (swiftc), uv.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
dest="$repo/mac-app/build"
zip=0
for a in "$@"; do
  case "$a" in
    --zip) zip=1 ;;
    *) dest="$a" ;;
  esac
done
app="$dest/CC CampMemories.ai.app"
res="$app/Contents/Resources"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

uv="${UV_BIN:-$(command -v uv || true)}"
[ -n "$uv" ] || { echo "uv isn't installed (brew install uv)"; exit 1; }
uv="$(cd "$(dirname "$uv")" && pwd -P)/$(basename "$uv")"
uv="$(readlink -f "$uv")"
if otool -L "$uv" | tail -n +2 | grep -vqE '^\s+(/usr/lib/|/System/)'; then
  echo "This uv needs libraries outside macOS, so it can't travel inside the app:"; otool -L "$uv"; exit 1
fi

mkdir -p "$dest"
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$res/bin" "$res/licenses/uv" "$res/worker"

echo "Compiling…"
swiftc -swift-version 6 -parse-as-library -target arm64-apple-macos14 -O \
  -o "$app/Contents/MacOS/CampMemories" "$here"/Sources/*.swift -framework NetFS

echo "Adding uv ($("$uv" --version))…"
cp "$uv" "$res/bin/uv"
chmod 755 "$res/bin/uv"
for f in "$(dirname "$uv")"/../LICENSE*; do [ -f "$f" ] && cp "$f" "$res/licenses/uv/"; done
ls "$res/licenses/uv" | grep -q . || echo "uv is MIT or Apache-2.0 licensed: https://github.com/astral-sh/uv" \
  > "$res/licenses/uv/README.txt"

echo "Adding the worker…"
cp "$repo/prototype/pyproject.toml" "$repo/prototype/uv.lock" "$res/worker/"
rsync -a --exclude '__pycache__' --exclude '*.pyc' "$repo/prototype/src" "$res/worker/"
# The app installs the worker again whenever this changes, i.e. whenever the worker's files change.
(cd "$res/worker" && find . -type f -not -name .stamp | LC_ALL=C sort | xargs shasum | shasum | cut -c1-12) \
  > "$res/worker/.stamp"

echo "Drawing the icon…"
swift "$repo/mac-app/mockup-viewer/icon.swift" "$work/icon.png"
mkdir "$work/AppIcon.iconset"
for s in 16 32 128 256 512; do
  sips -z "$s" "$s" "$work/icon.png" --out "$work/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2))
  sips -z "$d" "$d" "$work/icon.png" --out "$work/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$work/AppIcon.iconset" -o "$res/AppIcon.icns"

cp "$here/Info.plist" "$app/Contents/Info.plist"
# Signed for this Mac only (no Apple Developer account): other Macs open it with right-click → Open the first time.
codesign --force --deep --sign - "$app" >/dev/null 2>&1 || echo "(not signed; it still runs on this Mac)"

if [ "$zip" = 1 ]; then
  rm -f "$dest/CC CampMemories.ai.zip"
  (cd "$dest" && ditto -c -k --keepParent "CC CampMemories.ai.app" "CC CampMemories.ai.zip")
  echo "Zipped: $dest/CC CampMemories.ai.zip"
fi
echo "Built: $app ($(du -sh "$app" | cut -f1))"
