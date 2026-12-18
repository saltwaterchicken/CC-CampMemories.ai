"""Proxies: smaller copies of a recording made for editing (Premiere, Final Cut, a camera's own proxies).

A proxy and its original are the same footage under two fingerprints, so an edit that draws on both can use the
same moment twice, or the same moment again in the next video from the other copy. When both are among an
edit's clips, the edit uses only the original.

A clip counts as the proxy of another only when all three hold, so two different recordings are never merged:
- **Name:** it's marked as a proxy (the name ends in "proxy", as in GX010114_Proxy.mov, or it sits in a folder
  named Proxy or Proxies), and without that mark its name is the other clip's name (GX010114.MP4), ignoring
  spaces, dots, dashes and underscores at the end (2026-07-10-ES__Proxy.mov is the proxy of 2026-07-10-ES_.MP4).
- **Length:** the two last the same, within PROXY_LENGTH_S (about 3 frames). Real pairs in a season's footage
  agree to a few milliseconds; short generic names (2026-07-21-CL_L) repeat across days, and those with a
  bigger gap are different recordings.
- **Picture:** the proxy's picture is no larger than the original's.
File size is no guide: a ProRes proxy of compressed HEVC (a GoPro's) is often the bigger file.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

PROXY_LENGTH_S = 0.1
MARK = re.compile(r"[ _.\-]*proxy$", re.I)
FOLDER = re.compile(r"^(proxy|proxies)$", re.I)


def _stem(rel: str) -> tuple[str, bool]:
    """A file's name without its extension and proxy mark, and whether it carried one."""
    p = PurePosixPath(rel)
    stem = p.stem
    base = MARK.sub("", stem) or stem  # a file named just "Proxy" keeps its name
    marked = base != stem or any(FOLDER.match(part) for part in p.parts[:-1])
    # the mark takes the separators before "Proxy" with it, so CL__Proxy.mov must still meet CL_.MP4
    return (base.rstrip(" _.-") or base).casefold(), marked


def proxy_pairs(clips: list[dict]) -> dict[str, str]:
    """{proxy fp: original fp} among the given clips. Each clip: {"fp", "rels": [paths], "duration", "pixels"}."""
    originals: dict[str, list[dict]] = {}
    proxies: list[tuple[str, dict]] = []
    for c in clips:
        for rel in c["rels"]:
            base, marked = _stem(rel)
            if marked:
                proxies.append((base, c))
            else:
                originals.setdefault(base, []).append(c)
    out: dict[str, str] = {}
    for base, p in proxies:
        if p["fp"] in out:
            continue
        for o in originals.get(base, []):
            if o["fp"] == p["fp"]:  # the same file under two names
                continue
            same_length = abs((p.get("duration") or 0) - (o.get("duration") or -1)) <= PROXY_LENGTH_S
            if same_length and (p.get("pixels") or 0) <= (o.get("pixels") or 0):
                out[p["fp"]] = o["fp"]
                break
    return out
