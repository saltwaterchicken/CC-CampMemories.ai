"""Fingerprinting, probing and the per-clip cache folder."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path

CHUNK = 4 * 1024 * 1024


def fingerprint(path: Path) -> str:
    """Content fingerprint: size plus three 4 MB samples. Survives renames and moves."""
    size = path.stat().st_size
    h = hashlib.blake2b(digest_size=12)
    h.update(str(size).encode())
    with path.open("rb") as f:
        for offset in (0, max(0, size // 2 - CHUNK // 2), max(0, size - CHUNK)):
            f.seek(offset)
            h.update(f.read(CHUNK))
    return h.hexdigest()


@dataclass
class Probe:
    path: str
    duration: float
    width: int
    height: int
    fps_num: int
    fps_den: int
    has_audio: bool
    audio_rate: int
    creation_time: str | None
    timecode: str | None = None  # camera start timecode, e.g. "01:00:00:00" or drop-frame "06:58:19;13"
    codec: str = ""
    model: str | None = None     # camera model tag, when the camera writes one

    @property
    def fps(self) -> float:
        return self.fps_num / self.fps_den

    @property
    def drop_frame(self) -> bool:
        return bool(self.timecode and ";" in self.timecode)

    def timecode_frames(self) -> int:
        """Start timecode as an actual frame count. Handles drop-frame (29.97/59.94 with ';')."""
        if not self.timecode:
            return 0
        parts = [int(p) for p in self.timecode.replace(";", ":").replace(".", ":").split(":")]
        if len(parts) != 4:
            return 0
        h, m, s, f = parts
        base = round(self.fps)
        frames = ((h * 60 + m) * 60 + s) * base + f
        if self.drop_frame:
            drop = 2 * round(base / 30)            # 2 frames for 29.97, 4 for 59.94
            minutes = h * 60 + m
            frames -= drop * (minutes - minutes // 10)
        return frames


def probe(path: Path) -> Probe:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    data = json.loads(out)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if video is None:
        raise ValueError(f"No video stream in {path}")
    audio = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    rate = Fraction(video.get("avg_frame_rate") or video.get("r_frame_rate") or "30/1")
    if rate == 0:
        rate = Fraction(video.get("r_frame_rate", "30/1"))
    rate = rate.limit_denominator(1001)
    # Phone footage is often stored rotated; report display dimensions.
    w, h = int(video["width"]), int(video["height"])
    rotation = 0
    for sd in video.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = abs(int(sd["rotation"]))
    if rotation in (90, 270):
        w, h = h, w
    tags = data["format"].get("tags", {})
    timecode = tags.get("timecode") or (video.get("tags") or {}).get("timecode")
    for s in data["streams"]:
        timecode = timecode or (s.get("tags") or {}).get("timecode")
    return Probe(
        path=str(path),
        duration=float(data["format"]["duration"]),
        width=w,
        height=h,
        fps_num=rate.numerator,
        fps_den=rate.denominator,
        has_audio=audio is not None,
        audio_rate=int(audio["sample_rate"]) if audio else 0,
        creation_time=tags.get("creation_time") or tags.get("com.apple.quicktime.creationdate"),
        timecode=timecode,
        codec=video.get("codec_name", ""),
        model=(tags.get("com.apple.quicktime.model") or tags.get("model") or "").strip() or None,
    )


class ClipCache:
    """One folder per fingerprint. Each stage stores a JSON result tagged with its version."""

    def __init__(self, root: Path, fp: str):
        self.dir = root / fp
        self.dir.mkdir(parents=True, exist_ok=True)

    def path(self, name: str) -> Path:
        return self.dir / name

    def load(self, stage: str, version: int):
        p = self.dir / f"{stage}.json"
        if not p.exists():
            return None
        data = json.loads(p.read_text())
        return data["result"] if data.get("version") == version else None

    def save(self, stage: str, version: int, result) -> None:
        tmp = self.dir / f".{stage}.json.tmp"
        tmp.write_text(json.dumps({"version": version, "result": result}))
        os.replace(tmp, self.dir / f"{stage}.json")


def default_cache_root() -> Path:
    return Path.home() / "Library" / "Caches" / "CampMemories"


OLD_NAME = "CCVideoSherpa"            # the folders' name before the rename to CampMemories.ai
OLD_LABEL = "com.ccvideosherpa.worker"


def move_old_folders(home: Path | None = None) -> list[str]:
    """Move this Mac's folders from the old name (CCVideoSherpa) to CampMemories, once, so the analysis cache,
    season catalogs, log and saved token carry over with nothing indexed again. A folder is moved only if the new
    one doesn't exist yet. Skipped while the old background worker is still installed: `campmemories service
    install` removes it first and then calls this."""
    home = home or Path.home()
    lib = home / "Library"
    if (lib / "LaunchAgents" / f"{OLD_LABEL}.plist").exists():
        return []
    moved = []
    for kind in ("Caches", "Logs", "Application Support"):
        old, new = lib / kind / OLD_NAME, lib / kind / "CampMemories"
        if old.is_dir() and not new.exists():
            old.rename(new)
            moved.append(str(new))
            # The worker's environment has its old location written into its scripts: drop it, and the next
            # `campmemories service install` builds a fresh one.
            env = new / "worker" / "venv"
            if kind == "Application Support" and env.is_dir():
                import shutil
                shutil.rmtree(env)
    return moved


def probe_dict(p: Probe) -> dict:
    return asdict(p)
