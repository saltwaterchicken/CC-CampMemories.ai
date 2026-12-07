"""The hidden `.cc-index` folder beside the footage: each clip's proxy and analysis, travelling with the folder.

    2026-07-09 Woods Vid/
      A001_C003.MP4                ← never opened for writing
      .cc-index/
        A001_C003.MP4.json         ← fingerprint and analysis
        A001_C003.MP4.proxy.mp4    ← 540p proxy made by the Mac

This module is the only code that writes inside a footage share, and it can only write inside a folder
named `.cc-index` directly beside a clip. Every write goes to a temporary file in `.cc-index` first and is then
renamed into place, so a half-written file never sits beside the footage. If the share is mounted
read-only, writing fails and CampMemories.ai keeps everything in its catalog only.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import BinaryIO

FOLDER = ".cc-index"
OLD_FOLDER = ".sherpa"   # the folder's name before the rename to CampMemories.ai
SIDECAR_VERSION = 1


class SidecarError(Exception):
    pass


def _target(root: Path, rel: str, suffix: str) -> Path:
    """Where a clip's sidecar file goes. Refuses anything that could land outside `.cc-index`."""
    if not rel or rel.startswith("/") or "\\" in rel or any(p in ("", ".", "..") for p in rel.split("/")):
        raise SidecarError(f"bad clip path {rel!r}")
    if suffix not in (".json", ".proxy.mp4"):
        raise SidecarError(f"bad sidecar kind {suffix!r}")
    root = root.resolve()
    clip = root / rel
    folder = clip.parent / FOLDER
    # A symlinked .cc-index or clip folder could point anywhere, including at footage. Never follow one.
    for p in (clip.parent, folder):
        if p.is_symlink():
            raise SidecarError(f"{p} is a link; not writing there")
    if root not in clip.parent.resolve().parents and clip.parent.resolve() != root:
        raise SidecarError(f"{rel!r} is outside its share")
    target = folder / (clip.name + suffix)
    if target.is_symlink():
        raise SidecarError(f"{target} is a link; not writing there")
    return target


def _found(root: Path, rel: str, suffix: str) -> Path | None:
    """An existing sidecar file: in `.cc-index`, or still in an old `.sherpa` folder on a read-only share."""
    target = _target(root, rel, suffix)
    if target.is_file():
        return target
    old = target.parent.parent / OLD_FOLDER / target.name
    return old if old.is_file() and not old.parent.is_symlink() and not old.is_symlink() else None


def rename_old(folder: Path) -> bool:
    """Rename an old `.sherpa` folder beside the clips to `.cc-index`. Only that hidden folder is renamed, never a
    clip or anything else; and not when `.cc-index` is already there, or the share is read-only (then the old
    one is still read)."""
    old, new = folder / OLD_FOLDER, folder / FOLDER
    if not old.is_dir() or old.is_symlink() or new.exists() or new.is_symlink():
        return False
    try:
        os.rename(old, new)
    except OSError:
        return False
    return True


def _write(target: Path, fill) -> None:
    target.parent.mkdir(exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fill(fh)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(root: Path, rel: str, fp: str, results: dict) -> Path:
    """results: {layer: {"version": ..., "data": ...}}"""
    target = _target(root, rel, ".json")
    proxy = _target(root, rel, ".proxy.mp4")
    body = {"cc_index": SIDECAR_VERSION, "fp": fp, "clip": Path(rel).name,
            "proxy": proxy.name if proxy.exists() else None, "results": results}
    _write(target, lambda fh: fh.write(json.dumps(body).encode()))
    return target


def write_proxy(root: Path, rel: str, src: BinaryIO, length: int) -> Path:
    target = _target(root, rel, ".proxy.mp4")

    def fill(fh):
        left = length
        while left > 0:
            chunk = src.read(min(left, 1024 * 1024))
            if not chunk:
                raise SidecarError("upload ended early")
            fh.write(chunk)
            left -= len(chunk)
    _write(target, fill)
    return target


def copy_proxy(src: Path, root: Path, rel: str) -> Path:
    target = _target(root, rel, ".proxy.mp4")
    with src.open("rb") as fh:
        _write(target, lambda out: shutil.copyfileobj(fh, out, 1024 * 1024))
    return target


def read_json(root: Path, rel: str) -> dict | None:
    """A clip's sidecar, if there is one and it's readable."""
    try:
        target = _found(root, rel, ".json")
        data = json.loads(target.read_text()) if target else None
    except (OSError, ValueError, SidecarError):
        return None
    return data if isinstance(data, dict) and (data.get("cc_index") or data.get("sherpa")) == SIDECAR_VERSION else None


def has_json(root: Path, rel: str) -> bool:
    try:
        return _found(root, rel, ".json") is not None
    except SidecarError:
        return False


def proxy_path(root: Path, rel: str) -> Path | None:
    try:
        return _found(root, rel, ".proxy.mp4")
    except SidecarError:
        return None


def writable(root: Path) -> bool:
    return os.access(root, os.W_OK)
