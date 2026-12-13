"""Draws the Home Screen icons (tent under a night sky, a play button for its door) into a folder.
Run: uv run --with pillow python nas-agent/scripts/make-icons.py nas-agent/src/campmemories_server/static/icons
Pillow is only for this script; the server stays standard library only."""
import sys
from PIL import Image, ImageDraw, ImageFilter
out = sys.argv[1]
S = 2048  # draw big, scale down
def draw(size, pad=0.0):
    im = Image.new("RGB", (S, S))
    d = ImageDraw.Draw(im)
    # night-sky gradient: deep green top to the page accent green bottom
    top, bot = (22, 58, 50), (47, 111, 94)
    for y in range(S):
        t = y / S
        d.line([(0, y), (S, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bot)))
    k = 1 - 2 * pad  # shrink artwork into the maskable safe zone
    def P(x, y): return (S/2 + (x - 0.5) * S * k, S/2 + (y - 0.5) * S * k)
    # ground
    d.polygon([P(-1, 0.80), P(2, 0.80), P(2, 2), P(-1, 2)], fill=(18, 44, 38))
    # moon
    cx, cy = P(0.74, 0.24); r = 0.075 * S * k
    d.ellipse([cx-r, cy-r, cx+r, cy+r], fill=(250, 226, 160))
    cx2, cy2 = cx + r*0.45, cy - r*0.25
    # crescent: cut with sky color sampled at that height
    sky = im.getpixel((2, int(cy2)))
    d.ellipse([cx2-r*0.85, cy2-r*0.85, cx2+r*0.85, cy2+r*0.85], fill=sky)
    # stars
    for (x, y, s) in [(0.22, 0.18, 0.012), (0.36, 0.30, 0.008), (0.55, 0.14, 0.010), (0.15, 0.40, 0.007)]:
        cx, cy = P(x, y); r = s * S * k
        d.ellipse([cx-r, cy-r, cx+r, cy+r], fill=(255, 255, 255))
    # tent
    d.polygon([P(0.5, 0.30), P(0.86, 0.80), P(0.14, 0.80)], fill=(246, 245, 242))
    # tent door: a play triangle in the glow color
    d.polygon([P(0.44, 0.58), P(0.44, 0.80), P(0.59, 0.69)], fill=(244, 114, 48))
    # ridge pole tip
    return im.resize((size, size), Image.LANCZOS)
import os
os.makedirs(out, exist_ok=True)
draw(180).save(f"{out}/apple-touch-icon.png", optimize=True)
draw(192).save(f"{out}/icon-192.png", optimize=True)
draw(512).save(f"{out}/icon-512.png", optimize=True)
draw(512, pad=0.1).save(f"{out}/icon-maskable-512.png", optimize=True)
draw(32).save(f"{out}/favicon-32.png", optimize=True)
