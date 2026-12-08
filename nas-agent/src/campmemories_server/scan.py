"""Finds new footage by walking the footage folders on a timer.

Polling instead of file-system events is deliberate: it works the same on Synology, UGREEN and Unraid
(Unraid's /mnt/user shares don't reliably report changes), on SMB-written files, and after the NAS reboots.
A file is indexed only after its size and date have stayed the same for `settle_s`, so a card copy
still in progress is never fingerprinted half-written.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import sidecar
from .media import fingerprint, probe
from .settings import SKIP_DIRS, VIDEO_EXT, Settings
from .store import Store

log = logging.getLogger("campmemories.scan")
PROBLEM_RETRY_S = 6 * 3600


@dataclass
class ScanReport:
    root: str
    files: int = 0
    added: int = 0
    new_clips: int = 0
    waiting: int = 0
    problems: int = 0
    missing: int = 0
    skipped_root: str | None = None
    errors: list[str] = field(default_factory=list)


def root_name(root: Path) -> str:
    """The label a folder is known by. The Mac maps each label to where it has that share mounted."""
    return root.name or str(root)


def walk(root: Path):
    """Video files under root, as (relative path, size, mtime). Skips NAS system folders and hidden files.
    An old `.sherpa` folder met on the way is renamed to `.cc-index` (sidecar.rename_old; nothing else moves)."""
    for dirpath, dirnames, filenames in os.walk(root):
        if sidecar.OLD_FOLDER in dirnames and sidecar.rename_old(Path(dirpath)):
            log.info("renamed %s/%s to %s", dirpath, sidecar.OLD_FOLDER, sidecar.FOLDER)
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for name in filenames:
            if name.startswith(".") or Path(name).suffix.lower() not in VIDEO_EXT:
                continue
            full = Path(dirpath) / name
            try:
                st = full.stat()
            except OSError:
                continue
            yield str(full.relative_to(root)), st.st_size, st.st_mtime


class Scanner:
    def __init__(self, store: Store, settings: Settings,
                 on_new_path: Callable[[str, str, str, float], object] | None = None):
        self.store = store
        self.settings = settings
        self.on_new_path = on_new_path  # (root, rel, fp, now) for each file indexed: reads its .cc-index folder
        # (root, rel) -> (size, mtime, first time we saw it like this)
        self.pending: dict[tuple[str, str], tuple[int, float, float]] = {}

    def scan_all(self, now: float) -> list[ScanReport]:
        roots = self.settings.roots()
        if not roots:
            log.warning("no footage folders found in %s", ", ".join(map(str, self.settings.footage)))
        names = [root_name(r) for r in roots]
        if len(set(names)) != len(names):
            raise ValueError(f"two footage folders share a name: {names}; map each share to its own /footage/<name>")
        reports = [self.scan_root(r, now) for r in roots]
        self.backfill(dict(zip(names, roots)))
        return reports

    def backfill(self, roots: dict[str, Path], batch: int = 200) -> int:
        """Clips found before the probe learned something new (drone or not, keywords and stars) are read again,
        a batch per scan.
        ffprobe only reads; nothing is re-indexed."""
        done = 0
        seen = set()
        for key in ("drone", "xmp"):  # each detail the probe learned later; older clips lack it
            for c in self.store.probes_missing(key, batch):
                if c["fp"] in seen:
                    continue
                seen.add(c["fp"])
                root = roots.get(c["root"] or "")
                try:
                    if root is None:
                        raise FileNotFoundError("its share isn't mapped")
                    self.store.update_probe(c["fp"], probe(root / c["rel"]))
                    done += 1
                except Exception as e:  # noqa: BLE001 - leave it unknown rather than retry every scan
                    self.store.mark_probe_unknown(c["fp"], key)
                    log.warning("%s/%s: can't read it again: %s", c["root"], c["rel"], e)
        if done:
            log.info("read %d older clip(s) again for new details", done)
        return done

    def scan_root(self, root: Path, now: float) -> ScanReport:
        name = root_name(root)
        rep = ScanReport(name)
        known = self.store.known_paths(name)
        if not root.is_dir():
            rep.skipped_root = "folder not found (is the share mapped into the container?)"
            log.warning("%s: %s", root, rep.skipped_root)
            return rep
        seen_unchanged: list[str] = []
        listed: set[str] = set()
        try:
            for rel, size, mtime in walk(root):
                rep.files += 1
                listed.add(rel)
                if known.get(rel) == (size, mtime):
                    seen_unchanged.append(rel)
                    continue
                key = (name, rel)
                prev = self.pending.get(key)
                if prev is None or prev[:2] != (size, mtime):
                    self.pending[key] = (size, mtime, now)  # first sight, or still changing
                    rep.waiting += 1
                    continue
                if now - prev[2] < self.settings.settle_s or size == 0:
                    rep.waiting += 1
                    continue
                problem = self.store.problem(name, rel)
                if problem is not None and now - problem["at"] < PROBLEM_RETRY_S:
                    rep.problems += 1  # couldn't read it recently; try again later, not every scan
                    continue
                self._index(root, name, rel, size, mtime, now, rep)
        except OSError as e:
            rep.errors.append(str(e))
            log.error("%s: scan stopped: %s", root, e)
            return rep
        self.store.touch_paths(name, seen_unchanged, now)
        self.pending = {k: v for k, v in self.pending.items() if k[0] != name or k[1] in listed}
        if rep.files == 0 and known:
            # An empty folder that used to hold footage is far more likely an unmounted share than a
            # deleted season. Keep everything as it was.
            rep.skipped_root = "folder is empty but held footage before; not marking anything missing"
            log.warning("%s: %s", root, rep.skipped_root)
            return rep
        rep.missing = self.store.forget_unseen(name, now, listed)
        return rep

    def _index(self, root: Path, name: str, rel: str, size: int, mtime: float, now: float, rep: ScanReport) -> None:
        full = root / rel
        try:
            fp = fingerprint(full)
            info = probe(full)
        except Exception as e:  # noqa: BLE001 - one unreadable file must never stop the scan
            self.store.note_problem(name, rel, f"{type(e).__name__}: {e}", now)
            rep.problems += 1
            log.warning("%s: can't read: %s", full, e)
            return
        if self.store.add_file(name, rel, fp, size, mtime, info, now):
            rep.new_clips += 1
            log.info("new clip %s (%s)", rel, fp)
        if self.on_new_path is not None:
            try:
                self.on_new_path(name, rel, fp, now)
            except Exception:  # noqa: BLE001
                log.exception("%s: reading its .cc-index folder failed", rel)
        rep.added += 1
        self.pending.pop((name, rel), None)
