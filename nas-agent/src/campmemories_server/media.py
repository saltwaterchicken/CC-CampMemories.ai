"""Read-only file facts: the content fingerprint and ffprobe details. Nothing here writes to footage."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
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
