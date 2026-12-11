#!/bin/bash
# Builds the ffmpeg and ffprobe that the Mac app carries, so no Mac needs Homebrew.
#
# - LGPL only (no --enable-gpl, no x264/x265): the worker encodes with Apple's VideoToolbox (h264/hevc) and ffmpeg's
#   own aac, and uses only LGPL filters. The app may carry an LGPL ffmpeg as long as it ships the licence and says
#   where the source is (licenses/ffmpeg in the app).
# - Static, and nothing outside macOS: --disable-autodetect stops it picking up Homebrew libraries; only macOS's own
#   frameworks and /usr/lib are used. The build checks this, like uv's.
# - Apple Silicon (arm64), macOS 14+, the same as the app.
#
# Usage: mac-app/ffmpeg/build-ffmpeg.sh [out folder]   (default: mac-app/build/ffmpeg, not in git)
# It downloads the source once (checked against its SHA-256) into the out folder and reuses it after that.
# Needs: Xcode's command-line tools (clang, make). No Homebrew.
set -euo pipefail

VERSION=9.1
SHA256=1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
URL="https://ffmpeg.org/releases/ffmpeg-$VERSION.tar.xz"

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
out="${1:-$repo/mac-app/build/ffmpeg}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
tarball="$out/ffmpeg-$VERSION.tar.xz"

if [ -x "$out/bin/ffmpeg" ] && [ "$(cat "$out/VERSION" 2>/dev/null)" = "$VERSION" ]; then
  echo "ffmpeg $VERSION is already built in $out/bin"; exit 0
fi

if [ ! -f "$tarball" ] || [ "$(shasum -a 256 "$tarball" | cut -d' ' -f1)" != "$SHA256" ]; then
  echo "Downloading ${URL}…"
  curl -fL --retry 3 -o "$tarball.part" "$URL"
  mv "$tarball.part" "$tarball"
fi
got="$(shasum -a 256 "$tarball" | cut -d' ' -f1)"
[ "$got" = "$SHA256" ] || { echo "Checksum mismatch for $tarball ($got); deleting it"; rm -f "$tarball"; exit 1; }

src="$(mktemp -d)"
trap 'rm -rf "$src"' EXIT
tar -xJf "$tarball" -C "$src"
cd "$src/ffmpeg-$VERSION"

echo "Configuring (LGPL, static, VideoToolbox)…"
# Keep PATH to macOS's own tools so nothing from Homebrew (pkg-config, nasm, libraries) is found.
PATH=/usr/bin:/bin:/usr/sbin:/sbin ./configure \
  --prefix="$out/stage" \
  --arch=arm64 --target-os=darwin --cc=clang \
  --extra-cflags="-mmacosx-version-min=14.0" --extra-ldflags="-mmacosx-version-min=14.0" \
  --disable-autodetect --disable-gpl --disable-nonfree \
  --enable-static --disable-shared \
  --enable-videotoolbox --enable-audiotoolbox --enable-zlib --enable-bzlib --disable-iconv \
  --disable-ffplay --disable-doc --disable-debug --disable-network \
  --enable-pthreads --enable-neon \
  > "$out/configure.log" 2>&1 || { tail -30 "$out/configure.log"; exit 1; }

echo "Building (a few minutes)…"
PATH=/usr/bin:/bin:/usr/sbin:/sbin make -j"$(sysctl -n hw.ncpu)" > "$out/make.log" 2>&1 || { tail -30 "$out/make.log"; exit 1; }

rm -rf "$out/bin" "$out/licenses"
mkdir -p "$out/bin" "$out/licenses"
cp ffmpeg ffprobe "$out/bin/"
strip "$out/bin/ffmpeg" "$out/bin/ffprobe"
codesign --force --sign - "$out/bin/ffmpeg" "$out/bin/ffprobe"  # Apple Silicon runs only signed code
cp COPYING.LGPLv2.1 COPYING.LGPLv3 LICENSE.md "$out/licenses/" 2>/dev/null || cp COPYING.LGPL* LICENSE.md "$out/licenses/"
"$out/bin/ffmpeg" -hide_banner -buildconf > "$out/licenses/BUILD-CONFIGURATION.txt"
cat > "$out/licenses/SOURCE.txt" <<EOF
This app carries FFmpeg $VERSION (https://ffmpeg.org), built unmodified as an LGPL (version 2.1 or later) build.
Source: $URL (SHA-256 $SHA256)
Built by mac-app/ffmpeg/build-ffmpeg.sh in https://github.com/saltwaterchicken/CC-CampMemories.ai,
with the configuration in BUILD-CONFIGURATION.txt. FFmpeg is a trademark of Fabrice Bellard.
EOF

for b in ffmpeg ffprobe; do
  if otool -L "$out/bin/$b" | tail -n +2 | grep -vqE '^\s+(/usr/lib/|/System/)'; then
    echo "$b links libraries outside macOS:"; otool -L "$out/bin/$b"; exit 1
  fi
  if "$out/bin/$b" -hide_banner -buildconf | grep -q -- '--enable-gpl\|--enable-nonfree'; then
    echo "$b is not an LGPL build"; exit 1
  fi
done
for need in h264_videotoolbox hevc_videotoolbox aac; do
  "$out/bin/ffmpeg" -hide_banner -encoders | grep -q " $need " || { echo "missing encoder $need"; exit 1; }
done
echo "$VERSION" > "$out/VERSION"
echo "Built ffmpeg $VERSION (LGPL) in $out/bin ($(du -sh "$out/bin" | cut -f1))"
