"""The music library: the `music` folder in the server's data folder.

Tracks keep their own names, so the folder makes sense in Finder, and anything put there by hand (subfolders too)
is in the page's list the next time it loads. A track's id is its path inside the folder ("Summer/The Dance.mp3").
An upload of a song that's already there (the same bytes) uses that track instead of adding a copy; a different
song with a taken name gets " (2)".

Before 2026-12-18 uploads were saved under random names (a0d05c660938119b.mp3). `tidy` renames those once to the
name they were uploaded with (kept with the videos that used them) and drops repeat copies; `.renamed.json`
remembers the old ids, so a video queued before still finds its track.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath

EXT = ("mp3", "m4a", "aac", "wav", "aif", "aiff", "flac")
OLD_ID = re.compile(rf"[0-9a-f]{{16}}\.(?:{'|'.join(EXT)})")
RENAMED = ".renamed.json"
NAME_MAX = 150


def is_track(p: Path, ext=EXT) -> bool:
    return p.is_file() and not p.name.startswith(".") and p.suffix[1:].lower() in ext


def tracks(d: Path, ext=EXT) -> list[dict]:
    """Every track in the library, A to Z: {"id", "name" (without extension, "Folder / Song"), "bytes"}."""
    if not d.is_dir():
        return []
    out = []
    for p in d.rglob("*"):
        rel = p.relative_to(d)
        if any(part.startswith(".") for part in rel.parts) or not is_track(p, ext):
            continue
        name = " / ".join([*rel.parts[:-1], p.stem])
        out.append({"id": rel.as_posix(), "name": name, "bytes": p.stat().st_size})
    return sorted(out, key=lambda t: t["name"].casefold())


def resolve(d: Path, track_id, ext=EXT) -> Path | None:
    """The file for a track id, or None. Only plain paths inside the folder, never hidden files or "..";
    an old random id goes to the name it was given."""
    if not isinstance(track_id, str) or not track_id or track_id.startswith("/") or "\\" in track_id:
        return None
    parts = PurePosixPath(track_id).parts
    if any(part in ("", ".", "..") or part.startswith(".") for part in parts):
        return None
    p = d.joinpath(*parts)
    if is_track(p, ext) and p.resolve().is_relative_to(d.resolve()):
        return p
    if OLD_ID.fullmatch(track_id):
        new = _renamed(d).get(track_id)
        return resolve(d, new) if new and new != track_id else None
    return None


def rev(p: Path) -> str:
    """Changes when the file does (a track replaced in Finder under the same name), so a Mac re-downloads it."""
    st = p.stat()
    return f"{st.st_size}-{st.st_mtime_ns}"


def safe_name(name: str, ext: str) -> str:
    """A file name for an uploaded track: no folders, no control or path characters, not hidden."""
    stem = PurePosixPath(str(name).replace("\\", "/")).name
    stem = stem[: -(len(ext) + 1)] if stem.lower().endswith("." + ext) else stem
    stem = re.sub(r"[\x00-\x1f/:]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip().lstrip(".").strip()[:NAME_MAX] or "Track"
    return f"{stem}.{ext}"


def _hash(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _same(d: Path, p: Path, digest: str, named_only: bool = False, ext=EXT) -> Path | None:
    """A track already in the library with p's bytes (size first, so few files are read). named_only skips
    tracks still under an old random name."""
    size = p.stat().st_size
    for o in sorted(d.rglob("*")):
        if o == p or not is_track(o, ext) or o.stat().st_size != size or (named_only and OLD_ID.fullmatch(o.name)):
            continue
        if any(part.startswith(".") for part in o.relative_to(d).parts):
            continue
        if _hash(o) == digest:
            return o
    return None


def _free(d: Path, name: str) -> Path:
    p = d / name
    stem, ext = p.stem, p.suffix
    n = 2
    while p.exists():
        p = d / f"{stem} ({n}){ext}"
        n += 1
    return p


def save(d: Path, name: str, src, length: int, allowed=EXT, what: str = "music", reuse: bool = True) -> dict:
    """Store an uploaded track (length bytes from src). Returns {"id", "name", "bytes", "existing"}.
    The end card library (endcards.py) uses it too, with its own `allowed` extensions."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in allowed:
        raise ValueError(f"{what} must be one of: {', '.join(allowed)}")
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".upload-{hashlib.sha256(name.encode()).hexdigest()[:8]}-{length}.part"
    h = hashlib.sha256()
    left = length
    with tmp.open("wb") as fh:
        while left > 0:
            chunk = src.read(min(left, 1 << 20))
            if not chunk:
                fh.close()
                tmp.unlink(missing_ok=True)
                raise EOFError("upload ended early")
            fh.write(chunk)
            h.update(chunk)
            left -= len(chunk)
    there = _same(d, tmp, h.hexdigest(), ext=allowed) if reuse else None
    if there:
        tmp.unlink()
        p, existing = there, True
    else:
        p = _free(d, safe_name(name, ext))
        tmp.rename(p)
        existing = False
    rel = p.relative_to(d)
    return {"id": rel.as_posix(), "name": " / ".join([*rel.parts[:-1], p.stem]), "bytes": length, "existing": existing}


def _renamed(d: Path) -> dict:
    try:
        return json.loads((d / RENAMED).read_text())
    except (OSError, ValueError):
        return {}


def tidy(d: Path, names: dict[str, str]) -> dict[str, str]:
    """Rename old random-named tracks to the names they were uploaded with ({old id: name} from the videos),
    keeping one copy of each song. Returns {old id: new id}. Safe to run at every start."""
    if not d.is_dir():
        return {}
    done = _renamed(d)
    moved: dict[str, str] = {}
    # a name that is itself an old random id (a track re-uploaded from a Mac's cache) says nothing
    names = {k: v for k, v in names.items() if v and not OLD_ID.fullmatch(PurePosixPath(v).name.lower())}
    old = [p for p in sorted(d.iterdir()) if OLD_ID.fullmatch(p.name) and is_track(p)]
    old.sort(key=lambda p: p.name not in names)       # named ones first, so their copies find the real name
    for p in old:
        ext = p.suffix[1:].lower()
        twin = _same(d, p, _hash(p), named_only=True)
        if twin:                                       # the song is already there under a real name
            p.unlink()
            moved[p.name] = twin.relative_to(d).as_posix()
            continue
        name = names.get(p.name)
        if not name:                                   # no video says what it was: leave it be
            continue
        new = _free(d, safe_name(name, ext))
        p.rename(new)
        moved[p.name] = new.name
    if moved:
        done.update(moved)
        (d / RENAMED).write_text(json.dumps(done, indent=1))
    return moved
