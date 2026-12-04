"""The hidden `.sherpa` folder beside the footage: each clip's proxy and analysis, travelling with the folder.

    2026-07-09 Woods Vid/
      A001_C003.MP4                ← never opened for writing
      .sherpa/
        A001_C003.MP4.json         ← fingerprint and analysis
        A001_C003.MP4.proxy.mp4    ← 540p proxy made by the Mac

This module is the only code that writes inside a footage share, and it can only write inside a folder
named `.sherpa` directly beside a clip. Every write goes to a temporary file in `.sherpa` first and is then
renamed into place, so a half-written file never sits beside the footage. If the share is mounted
read-only, writing fails and Sherpa keeps everything in its catalog only.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import BinaryIO

FOLDER = ".sherpa"
SIDECAR_VERSION = 1


class SidecarError(Exception):
    pass


def _target(root: Path, rel: str, suffix: str) -> Path:
    """Where a clip's sidecar file goes. Refuses anything that could land outside `.sherpa`."""
    if not rel or rel.startswith("/") or "\\" in rel or any(p in ("", ".", "..") for p in rel.split("/")):
        raise SidecarError(f"bad clip path {rel!r}")
    if suffix not in (".json", ".proxy.mp4"):
        raise SidecarError(f"bad sidecar kind {suffix!r}")
    root = root.resolve()
    clip = root / rel
    folder = clip.parent / FOLDER
    # A symlinked .sherpa or clip folder could point anywhere, including at footage. Never follow one.
    for p in (clip.parent, folder):
        if p.is_symlink():
            raise SidecarError(f"{p} is a link; not writing there")
    if root not in clip.parent.resolve().parents and clip.parent.resolve() != root:
        raise SidecarError(f"{rel!r} is outside its share")
    target = folder / (clip.name + suffix)
    if target.is_symlink():
        raise SidecarError(f"{target} is a link; not writing there")
    return target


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
    body = {"sherpa": SIDECAR_VERSION, "fp": fp, "clip": Path(rel).name,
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
        target = _target(root, rel, ".json")
        data = json.loads(target.read_text())
    except (OSError, ValueError, SidecarError):
        return None
    return data if isinstance(data, dict) and data.get("sherpa") == SIDECAR_VERSION else None


def has_json(root: Path, rel: str) -> bool:
    try:
        return _target(root, rel, ".json").is_file()
    except SidecarError:
        return False


def proxy_path(root: Path, rel: str) -> Path | None:
    try:
        p = _target(root, rel, ".proxy.mp4")
    except SidecarError:
        return None
    return p if p.is_file() else None


def writable(root: Path) -> bool:
    return os.access(root, os.W_OK)
