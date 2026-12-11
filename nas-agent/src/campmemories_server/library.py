"""The footage as people see it: browsing the shares, adding to the pool, and keeping each clip's
`.cc-index` folder in step with the catalog.

The catalog and the `.cc-index` folders hold the same results and cover for each other:
- a clip the catalog has no results for, whose `.cc-index` file has them (a new server, a restored share,
  an old catalog), takes them from there, so it is never indexed again;
- a pooled clip the catalog already knows (a copy, a moved folder) gets its `.cc-index` file written from
  the catalog, without the Mac doing anything.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import BinaryIO

from . import sidecar
from .scan import root_name
from .settings import SKIP_DIRS, VIDEO_EXT, Settings
from .store import INDEX_LAYER, Store

log = logging.getLogger("campmemories.library")


class LibraryError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Library:
    def __init__(self, store: Store, settings: Settings):
        self.store, self.settings = store, settings

    def roots(self) -> dict[str, Path]:
        return {root_name(r): r for r in self.settings.roots()}

    def _root(self, name: str) -> Path:
        root = self.roots().get(name)
        if root is None or not root.is_dir():
            raise LibraryError(404, f"no footage folder called {name!r}")
        return root

    @staticmethod
    def _clean(rel: str) -> str:
        rel = (rel or "").strip().strip("/")
        if "\\" in rel or any(p in (".", "..") or p.startswith(".") for p in rel.split("/") if p):
            raise LibraryError(400, f"bad path {rel!r}")
        return "/".join(p for p in rel.split("/") if p)

    def _inside(self, root: Path, rel: str) -> Path:
        full = (root / rel) if rel else root
        real, base = full.resolve(), root.resolve()
        if real != base and base not in real.parents:
            raise LibraryError(400, f"{rel!r} is outside its share")
        if not full.exists():
            raise LibraryError(404, f"{rel!r} not found")
        return full

    # --- browsing --------------------------------------------------------------------------

    def browse(self, root_label: str | None, rel: str | None, pooled_only: bool = False) -> dict:
        """One folder's folders and clips with their state. With pooled_only (choosing a video's sources), only
        what's in the pool: folders holding pooled clips, and pooled clips."""
        if not root_label:
            out = []
            for name, root in self.roots().items():
                if pooled_only and not self.store.folder_summary(name, "")["pooled_clips"]:
                    continue
                out.append({"name": name, "found": root.is_dir(), "writable": root.is_dir() and sidecar.writable(root),
                            "pooled": self.store.is_pooled(name, ""), **self.store.folder_summary(name, "")})
            return {"roots": out}
        root = self._root(root_label)
        rel = self._clean(rel or "")
        folder = self._inside(root, rel)
        if not folder.is_dir():
            raise LibraryError(400, f"{rel!r} is not a folder")
        dirs, files = [], []
        with os.scandir(folder) as it:
            for e in sorted(it, key=lambda e: e.name.lower()):
                if e.name.startswith(".") or e.name in SKIP_DIRS:
                    continue
                sub = f"{rel}/{e.name}" if rel else e.name
                if e.is_dir(follow_symlinks=False):
                    summary = self.store.folder_summary(root_label, sub)
                    if pooled_only and not summary["pooled_clips"]:
                        continue
                    dirs.append({"name": e.name, "path": sub, "pooled": self.store.is_pooled(root_label, sub),
                                 **summary})
                elif e.is_file() and Path(e.name).suffix.lower() in VIDEO_EXT:
                    files.append((e.name, sub, e.stat().st_size))
        states = self.store.file_states(root_label, [f[1] for f in files])
        problems = {p["rel"] for p in self.store.problems(10_000) if p["root"] == root_label}
        out_files = []
        for name, sub, size in files:
            st = states.get(sub)
            if st is None:
                st = {"fp": None, "state": "can't read" if sub in problems else "waiting",
                      "pooled": self.store.is_pooled(root_label, sub), "duration": None}
            if pooled_only and not st.get("pooled"):
                continue
            out_files.append({"name": name, "path": sub, "size": size, **st})
        return {"root": root_label, "path": rel, "writable": sidecar.writable(root),
                "pooled": self.store.is_pooled(root_label, rel), "folders": dirs, "files": out_files}

    # --- the pool ----------------------------------------------------------------------------

    def add_to_pool(self, root_label: str, rels: list[str], now: float) -> dict:
        root = self._root(root_label)
        clean = []
        for r in rels:
            c = self._clean(r)
            self._inside(root, c)
            clean.append(c)
        if not clean:
            raise LibraryError(400, "nothing selected")
        self.adopt_all(now)  # results already in .cc-index folders are taken, not queued
        queued = self.store.pool_add(root_label, clean, now)
        written = self.fill_sidecars(now)  # clips already indexed elsewhere get their .cc-index file right away
        return {"added": len(clean), "queued": queued, "sidecars_written": written}

    def remove_from_pool(self, root_label: str, rels: list[str], now: float) -> dict:
        self._root(root_label)
        dropped = self.store.pool_remove(root_label, [self._clean(r) for r in rels], now)
        return {"jobs_dropped": dropped}

    # --- .cc-index folders ----------------------------------------------------------------------

    def adopt(self, root_label: str, rel: str, fp: str, now: float) -> bool:
        """A file just found: if its clip isn't indexed yet but its .cc-index file has results, take them."""
        if self.store.is_indexed(fp):
            return False
        root = self.roots().get(root_label)
        data = sidecar.read_json(root, rel) if root else None
        if not data or data.get("fp") != fp or not set(self.store.index_layers) <= set(data.get("results") or {}):
            return False
        self.store.put_results(fp, data["results"], now)
        log.info("%s: results read from its .cc-index folder; not indexing again", rel)
        return True

    def adopt_all(self, now: float) -> int:
        """Every listed clip without results whose .cc-index file has them. Run when the server starts (an
        older or rebuilt catalog) and before queuing, so nothing already indexed is sent to the Mac again."""
        roots, n = self.roots(), 0
        for p in self.store.unindexed_paths():
            root = roots.get(p["root"])
            if root is not None and sidecar.has_json(root, p["rel"]) and self.adopt(p["root"], p["rel"], p["fp"], now):
                n += 1
        return n

    def write_sidecars(self, fp: str, now: float) -> int:
        """Write a clip's .cc-index file beside every pooled copy. Returns how many were written."""
        results = self.store.results_for(fp)
        if INDEX_LAYER not in results:
            return 0
        roots, n = self.roots(), 0
        paths = self.store.pooled_paths(fp)
        proxy = next((p for p in (sidecar.proxy_path(roots[x["root"]], x["rel"]) for x in paths if x["root"] in roots)
                      if p), None)
        for p in paths:
            root = roots.get(p["root"])
            if root is None:
                continue
            try:
                if proxy is not None and sidecar.proxy_path(root, p["rel"]) is None:
                    sidecar.copy_proxy(proxy, root, p["rel"])
                sidecar.write_json(root, p["rel"], fp, results)
                n += 1
            except (OSError, sidecar.SidecarError) as e:
                self.store.note_problem(p["root"], p["rel"], f"can't write .cc-index: {e}", now)
                log.warning("%s: can't write .cc-index: %s", p["rel"], e)
        return n

    def fill_sidecars(self, now: float) -> int:
        """Pooled, indexed clips with no .cc-index file beside them yet (a copy, a moved folder, a file
        someone deleted). Checked after every scan; it only looks whether the file exists."""
        roots, n = self.roots(), 0
        for fp in self.store.pooled_indexed():
            for p in self.store.pooled_paths(fp):
                root = roots.get(p["root"])
                if root is None or not sidecar.writable(root):
                    continue
                if not sidecar.has_json(root, p["rel"]) and not self._failed_recently(p, now):
                    self.write_sidecars(fp, now)
                    n += 1
                    break
        return n

    def _failed_recently(self, p: dict, now: float) -> bool:
        prob = self.store.problem(p["root"], p["rel"])
        return prob is not None and prob["error"].startswith("can't write .cc-index") and now - prob["at"] < 6 * 3600

    def put_proxy(self, fp: str, src: BinaryIO, length: int, now: float) -> dict:
        """The Mac's 540p proxy for a clip, saved in the .cc-index folder beside each pooled copy."""
        roots = self.roots()
        paths = [p for p in self.store.pooled_paths(fp) if p["root"] in roots] or \
                [p for p in (self.store.clip(fp) or {}).get("paths", []) if p["root"] in roots]
        if not paths:
            raise LibraryError(404, "no such clip")
        paths.sort(key=lambda p: not sidecar.writable(roots[p["root"]]))  # the upload can only be read once
        first = None
        for p in paths:
            root = roots[p["root"]]
            try:
                if first is None:
                    first = sidecar.write_proxy(root, p["rel"], src, length)
                else:
                    sidecar.copy_proxy(first, root, p["rel"])
            except (OSError, sidecar.SidecarError) as e:
                if first is None:
                    raise LibraryError(409, f"can't write .cc-index beside {p['rel']}: {e}") from None
                log.warning("%s: can't copy proxy: %s", p["rel"], e)
        return {"ok": True, "saved": len(paths)}
