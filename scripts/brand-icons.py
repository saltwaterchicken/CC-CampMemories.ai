"""Make the web-page icons from the logo, which stays out of this public repo.

    uv run --project prototype --no-sync python -I scripts/brand-icons.py

Reads brand/icon-1024.png (the Mac app icon: a rounded square with Apple's margin, 824 px inside 1024) and writes
the icons the NAS serves beside its pages into nas-agent/src/campmemories_server/static/brand/ (also ignored):

  apple-touch-icon.png  180 px  iPhone and iPad "Add to Home Screen": full bleed, no transparency (iOS rounds it)
  icon-192.png          192 px  the web app manifest (Android, Chrome): full bleed
  icon-512.png          512 px
  favicon.png            64 px  browser tabs: the rounded square, corners transparent

The Mac app's icon is made from the same file by mac-app/CampMemories/build.sh. Nothing happens without the file.
"""

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "brand" / "icon-1024.png"
OUT = ROOT / "nas-agent" / "src" / "campmemories_server" / "static" / "brand"
INNER = (100, 100, 924, 924)   # Apple's icon grid: the artwork's square inside the 1024 px canvas


def main() -> int:
    if not SRC.is_file():
        print(f"no logo at {SRC.relative_to(ROOT)}: the pages keep no icon")
        return 0
    im = Image.open(SRC).convert("RGBA")
    if im.size != (1024, 1024):
        print(f"{SRC.name} must be 1024 x 1024 px (it is {im.size[0]} x {im.size[1]})", file=sys.stderr)
        return 1
    square = im.crop(INNER)
    # Full bleed: fill the rounded corners with the colour just inside the edge, so no seam shows when iOS
    # or Android round the icon their own way.
    edge = [square.getpixel((x, y)) for x in range(40, 784, 8) for y in (6, 817)] + \
           [square.getpixel((x, y)) for y in range(40, 784, 8) for x in (6, 817)]
    fill = tuple(round(sum(p[i] for p in edge) / len(edge)) for i in range(3))
    flat = Image.new("RGB", square.size, fill)
    flat.paste(square, mask=square.getchannel("A"))
    OUT.mkdir(parents=True, exist_ok=True)
    for name, size in (("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)):
        flat.resize((size, size), Image.LANCZOS).save(OUT / name, optimize=True)
    square.resize((64, 64), Image.LANCZOS).save(OUT / "favicon.png", optimize=True)
    print(f"web icons written to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
