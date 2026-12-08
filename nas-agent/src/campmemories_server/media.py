"""Read-only file facts: the content fingerprint and ffprobe details. Nothing here writes to footage."""

from __future__ import annotations

import hashlib
import json
import re
import struct
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

CHUNK = 4 * 1024 * 1024


def fingerprint(path: Path) -> str:
    """Content fingerprint: size plus three 4 MB samples. Survives renames and moves.
    Must stay identical to the Mac's (prototype/src/campmemories/media.py), so both sides name a clip the same."""
    size = path.stat().st_size
    h = hashlib.blake2b(digest_size=12)
    h.update(str(size).encode())
    with path.open("rb") as f:
        for offset in (0, max(0, size // 2 - CHUNK // 2), max(0, size - CHUNK)):
            f.seek(offset)
            h.update(f.read(CHUNK))
    return h.hexdigest()


def probe(path: Path, timeout: float = 60.0) -> dict:
    """A compact summary of ffprobe's output. ffprobe only reads; the NAS never transcodes."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        check=True, capture_output=True, text=True, timeout=timeout,
    ).stdout
    data = json.loads(out)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError("no video stream")
    audio = next((s for s in data["streams"] if s.get("codec_type") == "audio"), None)
    tags = data.get("format", {}).get("tags", {}) or {}
    vtags = video.get("tags", {}) or {}
    timecode = tags.get("timecode") or vtags.get("timecode")
    for s in data["streams"]:
        timecode = timecode or (s.get("tags") or {}).get("timecode")
    return {
        "duration": float(data["format"].get("duration") or 0.0),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "codec": video.get("codec_name", ""),
        "frame_rate": video.get("avg_frame_rate") or video.get("r_frame_rate") or "",
        "has_audio": audio is not None,
        "creation_time": tags.get("creation_time") or tags.get("com.apple.quicktime.creationdate"),
        "timecode": timecode,
        "model": (tags.get("com.apple.quicktime.model") or tags.get("model") or "").strip() or None,
        "drone": is_drone(data),
        "xmp": read_xmp(path),
    }


# Drones name themselves in the file's metadata, which survives renaming: a DJI Neo writes "DJI NEO" as its
# encoder and adds "DJI meta" streams. DJI's handheld cameras (Osmo, Pocket, Action) write DJI tags too, so
# they are left out by name.
DRONE = re.compile(r"\bDJI\b|mavic|phantom|inspire|autel|skydio|parrot anafi", re.I)
NOT_DRONE = re.compile(r"osmo|pocket|action|ronin", re.I)
DRONE_KEYS = ("encoder", "handler_name", "make", "model", "com.apple.quicktime.make", "com.apple.quicktime.model")


def is_drone(data: dict) -> bool:
    values = []
    for tags in [data.get("format", {}).get("tags") or {}] + [s.get("tags") or {} for s in data.get("streams", [])]:
        values += [str(v) for k, v in tags.items() if k.lower() in DRONE_KEYS]
    text = " ".join(values)
    return bool(DRONE.search(text)) and not NOT_DRONE.search(text)


# --- keywords and stars (XMP), as CC Media Sherpa or Premiere write them ----------------------------------
# Inside the clip: MP4 keeps an XMP packet in a top-level `uuid` box with Adobe's UUID; QuickTime keeps it in
# moov/udta/XMP_. Formats that can't hold one (MXF, MTS, ...) get a `<base name>.xmp` beside the clip.
# Only box headers are read, so this costs a few reads however big the clip is.

XMP_UUID = bytes.fromhex("BE7ACFCB97A942E89C71999491E3AFAC")
XMP_MAX = 4 * 1024 * 1024
NS = {"rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#", "dc": "http://purl.org/dc/elements/1.1/",
      "xmp": "http://ns.adobe.com/xap/1.0/"}


def _boxes(f, start: int, end: int):
    """(type, payload offset, payload size) for each box between start and end."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        head = f.read(8)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I4s", head)
        header = 8
        if size == 1:
            big = f.read(8)
            if len(big) < 8:
                return
            size, header = struct.unpack(">Q", big)[0], 16
        elif size == 0:
            size = end - pos
        if size < header:
            return
        yield kind.decode("latin-1"), pos + header, size - header
        pos += size


def _embedded_xmp(path: Path) -> bytes | None:
    if path.suffix.lower() not in (".mp4", ".m4v", ".mov"):
        return None
    with path.open("rb") as f:
        end = path.stat().st_size
        for kind, off, size in _boxes(f, 0, end):
            if kind == "uuid" and size > 16:
                f.seek(off)
                if f.read(16) == XMP_UUID and size - 16 <= XMP_MAX:
                    return f.read(size - 16)
            elif kind == "moov":
                for k2, off2, size2 in _boxes(f, off, off + size):
                    if k2 == "udta":
                        for k3, off3, size3 in _boxes(f, off2, off2 + size2):
                            if k3 == "XMP_" and size3 <= XMP_MAX:
                                f.seek(off3)
                                return f.read(size3)
    return None


def parse_xmp(data: bytes) -> dict:
    """Keywords (dc:subject) and stars (xmp:Rating) from an XMP packet."""
    start, stop = data.find(b"<x:xmpmeta"), data.rfind(b"</x:xmpmeta>")
    if start < 0 or stop < 0:
        start, stop = data.find(b"<rdf:RDF"), data.rfind(b"</rdf:RDF>")
        if start < 0 or stop < 0:
            return {"keywords": [], "stars": None}
        stop += len(b"</rdf:RDF>")
    else:
        stop += len(b"</x:xmpmeta>")
    try:
        root = ET.fromstring(data[start:stop])
    except ET.ParseError:
        return {"keywords": [], "stars": None}
    keywords = []
    for li in root.iterfind(".//dc:subject//rdf:li", NS):
        k = (li.text or "").strip()
        if k and k not in keywords:
            keywords.append(k)
    stars = None
    rating = f"{{{NS['xmp']}}}Rating"
    for d in root.iter(f"{{{NS['rdf']}}}Description"):
        v = d.get(rating)
        if v is None:
            el = d.find("xmp:Rating", NS)
            v = el.text if el is not None else None
        if v is not None:
            try:
                stars = max(-1, min(5, int(float(v))))
            except ValueError:
                pass
            break
    return {"keywords": keywords, "stars": stars}


def read_xmp(path: Path) -> dict:
    """The clip's keywords and stars: from inside it, else from its .xmp sidecar. Never raises."""
    found = {"keywords": [], "stars": None}
    try:
        data = _embedded_xmp(path)
        if data:
            found = parse_xmp(data)
        for side in (path.with_suffix(".xmp"), path.with_suffix(".XMP"), path.with_name(path.name + ".xmp")):
            if (found["keywords"] or found["stars"] is not None) or not side.is_file():
                continue
            if side.stat().st_size <= XMP_MAX:
                found = parse_xmp(side.read_bytes())
    except OSError:
        pass
    return found
