#!/bin/bash
# Checks the built app's non-window parts against a running server (see SelfTest.swift). Everything goes in a
# throwaway folder: the real install, its settings and the background worker are never touched.
#
# Usage: mac-app/CampMemories/selftest/selftest.sh <server address> <token file> <footage folder>
#   e.g. against nas-agent/scripts/test-nas.sh:  selftest.sh localhost:8750 "<test-nas data>/token.txt" <copies>
# Run build.sh first. The worker install takes a minute or two (uv reuses what it already downloaded).
set -euo pipefail
[ $# -eq 3 ] || { sed -n 2,7p "$0"; exit 2; }
here="$(cd "$(dirname "$0")/.." && pwd)"
app="$here/../build/CC CampMemories.ai.app"
[ -d "$app" ] || { echo "Build the app first: mac-app/CampMemories/build.sh"; exit 1; }
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cp -R "$app" "$work/"
t="$work/CC CampMemories.ai.app"
echo "Compiling the self-test…"
swiftc -swift-version 6 -parse-as-library -target arm64-apple-macos14 \
  -o "$t/Contents/MacOS/selftest" "$here/Sources/Config.swift" "$here/Sources/Server.swift" \
  "$here/Sources/Worker.swift" "$here/Sources/License.swift" "$here/Sources/Uninstall.swift" "$here/selftest/SelfTest.swift" -framework NetFS
mkdir -p "$work/root" "$work/edits"
CAMPMEMORIES_APP_ROOT="$work/root" SELFTEST_SERVER="$1" SELFTEST_TOKEN_FILE="$2" SELFTEST_FOOTAGE="$3" \
  SELFTEST_EDITS="$work/edits" "$t/Contents/MacOS/selftest"
