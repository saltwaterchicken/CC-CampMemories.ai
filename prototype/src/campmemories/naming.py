"""Read capture date, time of day and camera/shooter from filenames, then from metadata.

Conventions seen in the K&E footage:
  2026-07-09-ES_0105.MP4                              date + shooter initials + number
  A_0052C615H260807_201130LX_CANON.MP4                Canon: camera A, reel 52, clip 615, 2026-08-07 20:11:30
  2026-07-02-CL_-A_0017C117A260702_195309GE_CANON_Proxy.mov   both of the above
  DSC_2418.MOV, IMG_1234.MOV, GX010123.MP4, DJI_0001.MP4      Nikon, phone, GoPro, DJI
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path

ISO_DATE = re.compile(r"(20\d{2})-(\d{2})-(\d{2})")
SHOOTER = re.compile(r"^20\d{2}-\d{2}-\d{2}-([A-Za-z]{2,4})_")
CANON = re.compile(r"(?:^|[_-])([A-Z])_?(\d{4})C(\d{3})[A-Z]?(\d{6})_(\d{6})", re.I)
COMPACT_DATE = re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?:[_-]?(\d{2})(\d{2})(\d{2}))?(?!\d)")
BRANDS = [
    (re.compile(r"CANON", re.I), "Canon"),
    (re.compile(r"^G[HXOP]\d{6}", re.I), "GoPro"),
    (re.compile(r"^DJI_", re.I), "DJI"),
    (re.compile(r"^(IMG|VID)_", re.I), "Phone"),
    (re.compile(r"^DSC_", re.I), "Nikon"),
    (re.compile(r"^(MVI|MOV)_", re.I), "Canon"),
    (re.compile(r"^C\d{4}", re.I), "Sony"),
]


@dataclass
class ClipName:
    day: str | None          # "2026-07-09"
    shot_at: str | None      # ISO local datetime when the time of day is known
    camera: str              # grouping key for per-camera normalisation, e.g. "ES", "CL·Canon-A"
    shooter: str | None
    brand: str | None


def _valid(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_name(name: str) -> ClipName:
    stem = Path(name).stem
    day: date | None = None
    tod: time | None = None
    shooter = None
    brand = None
    cam_letter = None

    m = SHOOTER.match(stem)
    if m:
        shooter = m.group(1).upper()
    m = ISO_DATE.search(stem)
    if m:
        day = _valid(int(m[1]), int(m[2]), int(m[3]))
    m = CANON.search(stem)
    if m:
        cam_letter = m.group(1).upper()
        yymmdd, hhmmss = m.group(4), m.group(5)
        canon_day = _valid(2000 + int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:]))
        day = day or canon_day
        try:
            tod = time(int(hhmmss[:2]), int(hhmmss[2:4]), int(hhmmss[4:]))
        except ValueError:
            pass
        brand = "Canon"
    if day is None:
        m = COMPACT_DATE.search(stem)
        if m:
            day = _valid(int(m[1]), int(m[2]), int(m[3]))
            if day and m.group(4):
                try:
                    tod = time(int(m[4]), int(m[5]), int(m[6]))
                except ValueError:
                    pass
    if brand is None:
        bare = re.sub(r"^20\d{2}-\d{2}-\d{2}-[A-Za-z]{2,4}_-?", "", stem)
        for pat, label in BRANDS:
            if pat.search(bare) or pat.search(stem):
                brand = label
                break

    parts = [p for p in (shooter, f"{brand}-{cam_letter}" if brand and cam_letter else brand) if p]
    return ClipName(
        day=day.isoformat() if day else None,
        shot_at=datetime.combine(day, tod).isoformat() if day and tod else None,
        camera="·".join(parts) if parts else "unknown",
        shooter=shooter,
        brand=brand,
    )


def local_from_utc(creation_time: str | None) -> datetime | None:
    """Camera metadata creation_time is usually UTC ("...Z"); convert to this Mac's local time."""
    if not creation_time:
        return None
    try:
        dt = datetime.fromisoformat(creation_time.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().replace(tzinfo=None)


def resolve(path: Path, creation_time: str | None, model_tag: str | None = None) -> ClipName:
    """Filename first, then metadata, then file modification time."""
    cn = parse_name(path.name)
    meta = local_from_utc(creation_time)
    if cn.shot_at is None and meta is not None:
        # Trust metadata time of day only when it agrees with the filename's day (or there is none)
        if cn.day is None or meta.date().isoformat() == cn.day:
            cn.shot_at = meta.replace(microsecond=0).isoformat()
            cn.day = cn.day or meta.date().isoformat()
    if cn.day is None:
        mt = datetime.fromtimestamp(path.stat().st_mtime)
        cn.day = mt.date().isoformat()
    if cn.camera == "unknown" and model_tag:
        cn.camera = model_tag.strip() or "unknown"
    return cn
