"""The end card library: the `endcards` folder in the server's data folder.

It works like the music library (music.py): files keep their names, anything put there in Finder shows up, and an
upload of a file that's already there reuses it. A card is a clip or still, usually with an alpha channel, that the
Mac lays over the end of a video. "Logo - Vertical.mov" beside "Logo.mov" is the same card's version for vertical
videos; a card without one is scaled to fit. The server only reads each file's details (ffprobe).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from . import music

EXT = ("mov", "png")          # what Premiere, Final Cut and After Effects export with an alpha channel
VERTICAL = " - vertical"
ALPHA_FORMATS = ("yuva", "rgba", "bgra", "argb", "abgr", "gbrap", "ya8", "ya16", "pal8")
_facts: dict[tuple[str, str], dict] = {}


def facts(p: Path) -> dict:
    """{"alpha", "duration" (None for a still), "width", "height", "sound"}, or {"error"}. Kept until the file changes."""
    key = (str(p), music.rev(p))
    if key not in _facts:
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                                  str(p)], check=True, capture_output=True, text=True, timeout=30).stdout
            data = json.loads(out)
            v = next(s for s in data["streams"] if s.get("codec_type") == "video")
            still = p.suffix.lower() == ".png"
            got = {"alpha": str(v.get("pix_fmt") or "").startswith(ALPHA_FORMATS),
                   "duration": None if still else round(float(data["format"]["duration"]), 2),
                   "width": int(v["width"]), "height": int(v["height"]),
                   "sound": any(s.get("codec_type") == "audio" for s in data["streams"])}
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, StopIteration):
            got = {"error": "can't read this file"}
        for old in [k for k in _facts if k[0] == key[0]]:
            _facts.pop(old, None)
        _facts[key] = got
    return _facts[key]


def resolve(d: Path, card_id) -> Path | None:
    return music.resolve(d, card_id, EXT)


def vertical_of(d: Path, card: Path) -> Path | None:
    """The card's version for vertical videos: the same name plus " - Vertical", in the same folder."""
    want = (card.stem + VERTICAL).casefold()
    return next((p for p in sorted(card.parent.iterdir())
                 if p.stem.casefold() == want and music.is_track(p, EXT)), None)


def cards(d: Path) -> list[dict]:
    """Every card, A to Z: {"id", "name", "bytes", facts..., "vertical": the same for its vertical version, or None}."""
    out, paired = [], set()
    files = music.tracks(d, EXT)
    for t in files:
        v = vertical_of(d, d / t["id"])
        if v:
            paired.add(v.relative_to(d).as_posix())
    for t in files:
        if t["id"] in paired:
            continue
        p = d / t["id"]
        try:
            v = vertical_of(d, p)
            out.append({**t, **facts(p),
                        "vertical": {"id": v.relative_to(d).as_posix(), **facts(v)} if v else None})
        except OSError:       # moved or deleted in Finder while listing
            continue
    return out


def save(d: Path, name: str, src, length: int, vertical_for: Path | None = None) -> dict:
    """Store an uploaded card. `vertical_for` names the card this is the vertical version of. A file that isn't a
    readable picture or clip is taken out again."""
    if vertical_for is not None:
        if vertical_of(d, vertical_for):
            raise ValueError("that card already has a vertical version; replace it in Finder")
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        name = f"{vertical_for.stem} - Vertical.{ext}"
        got = music.save(vertical_for.parent, name, src, length, EXT, "an end card", reuse=False)
        p = vertical_for.parent / got["id"]
        got["id"] = p.relative_to(d).as_posix()
    else:
        got = music.save(d, name, src, length, EXT, "an end card")
        p = d / got["id"]
    f = facts(p)
    if "error" in f:
        if not got["existing"]:
            p.unlink(missing_ok=True)
        raise ValueError("that file couldn't be read as a clip or picture")
    return {**got, **f}
