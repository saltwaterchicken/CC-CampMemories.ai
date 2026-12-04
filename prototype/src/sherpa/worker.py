"""The Mac's side of the overnight queue: take index jobs from the Sherpa server on the NAS, analyze each clip
here, and send the results back.

For each job:
  1. find the clip on the share as the Mac has it mounted, and check its fingerprint matches;
  2. analyze it with the same engine as `sherpa ingest` (proxy, shots, visual, audio, speech, moments),
     and add it to this Mac's season catalog so reels can use it;
  3. upload the 540p proxy, then the results. The server keeps them in its catalog and writes both into
     the hidden .sherpa folder beside the clip. The original file is only ever read.

A failed job is reported to the server, which retries it once and then holds it for review.
"""

from __future__ import annotations

import base64
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import analyze as A
from .catalog import Catalog
from .config import Config
from .ingest import analysis_version, analyze_clip
from .media import ClipCache, fingerprint, probe

LAYERS_VERSION = 1


class ServerError(Exception):
    pass


@dataclass
class Server:
    url: str
    token: str
    timeout: float = 60.0

    def _req(self, method: str, path: str, body=None, data=None, headers=None, timeout=None):
        h = {"Authorization": f"Bearer {self.token}", **(headers or {})}
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url.rstrip("/") + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error", "")
            except ValueError:
                msg = ""
            raise ServerError(f"{method} {path}: {e.code} {msg}".strip()) from None
        except (urllib.error.URLError, OSError) as e:
            raise ServerError(f"can't reach the server at {self.url}: {getattr(e, 'reason', e)}") from None

    def call(self, method: str, path: str, body=None):
        return self._req(method, path, body=body)

    def upload(self, path: str, file: Path):
        with file.open("rb") as fh:
            return self._req("PUT", path, data=fh, timeout=600,
                             headers={"Content-Type": "video/mp4", "Content-Length": str(file.stat().st_size)})


# --- turning analysis into JSON and back ----------------------------------------------------

def _plain(v):
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, np.ndarray):
        return v.tolist()
    return v


def encode_rows(rows: list[dict]) -> list[dict]:
    """Moment rows as JSON. Each SigLIP description vector becomes base64 float16, as the catalog stores it."""
    out = []
    for r in rows:
        d = {k: _plain(v) for k, v in r.items() if k != "desc"}
        desc = r.get("desc")
        d["desc"] = None if desc is None else base64.b64encode(np.asarray(desc, dtype=np.float16).tobytes()).decode()
        out.append(d)
    return out


def decode_rows(rows: list[dict]) -> list[dict]:
    return [{**r, "desc": None if r.get("desc") is None else np.frombuffer(base64.b64decode(r["desc"]), dtype=np.float16)}
            for r in rows]


def cache_files(cache: ClipCache) -> dict:
    """Every stage result in the clip's cache folder (small JSON and NumPy files), so another Mac, or this
    one after its cache is cleared, can rebuild the clip without analyzing it again. Not the proxy or audio."""
    out = {}
    for p in sorted(cache.dir.iterdir()):
        if p.suffix == ".json" and not p.name.startswith("."):
            out[p.name] = json.loads(p.read_text())
        elif p.suffix == ".npy":
            out[p.name] = {"base64": base64.b64encode(p.read_bytes()).decode()}
    return out


def results_for(clip: dict, rows: list[dict], cache: ClipCache) -> dict:
    v = clip["analysis_version"]
    shared = {k: val for k, val in clip.items() if k != "path"}  # the Mac's own path means nothing to the server
    return {"clip": {"version": v, "data": shared},
            "moments": {"version": v, "data": encode_rows(rows)},
            "cache": {"version": f"files{LAYERS_VERSION}", "data": cache_files(cache)}}


# --- the loop ---------------------------------------------------------------------------------

@dataclass
class WorkerReport:
    done: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)


def local_path(job: dict, shares: dict[str, Path]) -> Path:
    tried = []
    for p in job.get("paths") or []:
        base = shares.get(p["root"])
        if base is None:
            tried.append(f"{p['root']} (no --share for it)")
            continue
        f = base / p["rel"]
        if f.is_file():
            return f
        tried.append(str(f))
    raise FileNotFoundError("can't find the clip on this Mac; tried: " + "; ".join(tried or ["no paths"]))


class Heartbeat:
    """Keeps the job's claim alive while a long clip is analyzed."""

    def __init__(self, server: Server, job_id: int, worker: str, every: float):
        self.server, self.job_id, self.worker, self.every = server, job_id, worker, every
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def run(self):
        while not self.stop.wait(self.every):
            try:
                self.server.call("POST", f"/api/jobs/{self.job_id}/heartbeat", {"worker": self.worker})
            except ServerError as e:
                A.log(f"heartbeat: {e}")

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()


def run_job(job: dict, server: Server, worker: str, shares: dict[str, Path], catalog: Catalog,
            cache_root: Path, cfg: Config, transcribe: bool, lease_s: float) -> str:
    fp = job["fp"]
    src = local_path(job, shares)
    if fingerprint(src) != fp:
        raise ValueError(f"{src} doesn't match the server's clip (it changed, or the --share points elsewhere)")
    print(f"  {src.name}", flush=True)
    with Heartbeat(server, job["id"], worker, max(10.0, min(lease_s / 3, 300.0))):
        info = probe(src)
        clip, rows = analyze_clip(src, info, fp, cache_root, cfg, transcribe and A.speech_available())
        catalog.put_clip(clip, rows)
        cache = ClipCache(cache_root, fp)
        proxy = cache.path("proxy.mp4")
        if proxy.exists():
            try:
                server.upload(f"/api/clips/{fp}/proxy", proxy)
            except ServerError as e:  # e.g. the share is read-only: the results still go to the catalog
                A.log(f"proxy not saved on the server: {e}")
        reply = server.call("POST", f"/api/jobs/{job['id']}/complete",
                            {"worker": worker, "results": results_for(clip, rows, cache)})
    A.log(f"sent to the server ({reply.get('sidecars_written', 0)} .sherpa folder(s) written)")
    return src.name


def work(server: Server, shares: dict[str, Path], catalog: Catalog, cache_root: Path, cfg: Config, *,
         worker: str | None = None, transcribe: bool = True, watch: bool = False, limit: int = 0,
         idle_s: float = 60.0) -> WorkerReport:
    """Work through the server's index jobs. Stops when the queue is empty, unless watch is set."""
    worker = worker or socket.gethostname().split(".")[0]
    rep = WorkerReport()
    while not limit or len(rep.done) + len(rep.failed) < limit:
        got = server.call("POST", "/api/jobs/claim", {"worker": worker, "kinds": ["index"]})
        job = got.get("job")
        if job is None:
            if not watch:
                break
            time.sleep(idle_s)
            continue
        n = len(rep.done) + len(rep.failed) + 1
        print(f"[{n}] job {job['id']}", flush=True)
        try:
            rep.done.append(run_job(job, server, worker, shares, catalog, cache_root, cfg, transcribe,
                                    float(got.get("lease_s", 1800))))
        except Exception as e:  # noqa: BLE001 - one bad clip must not stop the night
            msg = f"{type(e).__name__}: {e}"
            print(f"  ! {msg}", flush=True)
            rep.failed.append((str(job["id"]), msg))
            try:
                state = server.call("POST", f"/api/jobs/{job['id']}/fail", {"worker": worker, "error": msg})["state"]
                print(f"  ! the server will {'retry it' if state == 'queued' else 'hold it for review'}", flush=True)
            except ServerError as e2:
                print(f"  ! couldn't report the failure: {e2}", flush=True)
    return rep
