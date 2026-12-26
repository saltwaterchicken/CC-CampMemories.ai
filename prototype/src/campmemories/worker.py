"""The Mac's side of the overnight queue: take index jobs from the CampMemories.ai server on the NAS, analyze each clip
here, and send the results back.

For each job:
  1. find the clip on the share as the Mac has it mounted, and check its fingerprint matches;
  2. analyze it with the same engine as `campmemories ingest` (proxy, shots, visual, audio, speech, moments),
     and add it to this Mac's season catalog so reels can use it;
  3. upload the 540p proxy, then the results. The server keeps them in its catalog and writes both into
     the hidden .cc-index folder beside the clip. The original file is only ever read.

With an edits folder (--edits-out, usually a NAS share mounted on the Mac), it also takes edit jobs once the
indexing is done: it cuts the queued video from the clips the server names, renders it, and writes the MP4,
the Final Cut/Resolve XML and a report into "<edits folder>/<date> <title>/<title> <variant>/". A clip this
Mac never indexed is rebuilt from the server's copy of its analysis instead of being analyzed again.

A failed job is reported to the server, which retries it once and then holds it for review.

While it runs, a reporter tells the server every 30 seconds what this Mac is doing and how the link to the
NAS is doing (response time, a small speed test every 15 minutes, footage read speed and proxy upload speed).
That feeds the server's live status page. Reporting never stops or slows a job: if it fails, it says so once
in the log and tries again next time.

Several Macs can work from one server. Each says what it can do (`capabilities`: Whisper, SigLIP, Apple Vision,
an edits folder, and what machine it is) when it claims a job and in its reports, and the server hands it only
jobs it can do in full. A Mac without Whisper or SigLIP never indexes, because clips are indexed only once.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import resource
import signal
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from . import analyze as A
from .catalog import Catalog
from .config import Config
from .ingest import analysis_version, analyze_clip
from . import __version__
from .media import ClipCache, fingerprint, probe

EDIT_RESULT_VERSION = "1"

LAYERS_VERSION = 1


class ServerError(Exception):
    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


class JobTakenBack(BaseException):
    """The server gave this job to another Mac (no progress here for too long, or handed on from the page).
    A BaseException, so the job's own error handling doesn't swallow it; the worker loop catches it."""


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
            raise ServerError(f"{method} {path}: {e.code} {msg}".strip(), e.code) from None
        except (urllib.error.URLError, OSError) as e:
            raise ServerError(f"can't reach the server at {self.url}: {getattr(e, 'reason', e)}") from None

    def call(self, method: str, path: str, body=None):
        return self._req(method, path, body=body)

    def rtt_ms(self, tries: int = 3) -> float:
        """The best of a few round trips to /health, in milliseconds."""
        best = None
        for _ in range(tries):
            t = time.perf_counter()
            self._req("GET", "/health", timeout=min(self.timeout, 10))
            ms = (time.perf_counter() - t) * 1000
            best = ms if best is None else min(best, ms)
        return best

    def speed_test(self, n: int) -> tuple[float, float]:
        """Download and upload n bytes; Mbps each way. The server throws the bytes away."""
        h = {"Authorization": f"Bearer {self.token}"}
        url = self.url.rstrip("/") + "/api/speedtest"
        try:
            t = time.perf_counter()
            with urllib.request.urlopen(urllib.request.Request(f"{url}?bytes={n}", headers=h), timeout=60) as r:
                got = 0
                while chunk := r.read(1 << 20):
                    got += len(chunk)
            down = got * 8 / 1e6 / max(time.perf_counter() - t, 1e-6)
            data = os.urandom(n)
            t = time.perf_counter()
            req = urllib.request.Request(url, data=data, method="PUT",
                                         headers={**h, "Content-Type": "application/octet-stream"})
            with urllib.request.urlopen(req, timeout=60) as r:
                r.read()
            up = n * 8 / 1e6 / max(time.perf_counter() - t, 1e-6)
        except urllib.error.HTTPError as e:
            raise ServerError(f"speed test: {e.code}") from None
        except (urllib.error.URLError, OSError) as e:
            raise ServerError(f"speed test: {getattr(e, 'reason', e)}") from None
        return down, up

    def download(self, path: str, dest: Path) -> Path:
        req = urllib.request.Request(self.url.rstrip("/") + path, headers={"Authorization": f"Bearer {self.token}"})
        tmp = dest.with_name(f".{dest.name}.part")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r, tmp.open("wb") as fh:
                while chunk := r.read(1 << 20):
                    fh.write(chunk)
        except urllib.error.HTTPError as e:
            raise ServerError(f"GET {path}: {e.code}") from None
        except (urllib.error.URLError, OSError) as e:
            raise ServerError(f"can't reach the server at {self.url}: {getattr(e, 'reason', e)}") from None
        tmp.rename(dest)
        return dest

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
    out = {"clip": {"version": v, "data": shared},
           "moments": {"version": v, "data": encode_rows(rows)},
           "cache": {"version": f"files{LAYERS_VERSION}", "data": cache_files(cache)}}
    from . import describe as D
    described = cache.load("describe", D.DESCRIBE_VERSION)
    if isinstance(described, dict):  # one description per shot (describe.py); the server needs it to call a clip indexed
        out["describe"] = {"version": f"{D.MODEL}@{D.DESCRIBE_VERSION}", "data": described["shots"]}
    return out


# --- what this Mac can do -------------------------------------------------------------------

def _sysctl(name: str) -> str:
    try:
        return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def machine_info() -> dict:
    """What machine this is, for the server's pages: chip, memory, cores."""
    out = {"os": platform.system(), "arch": platform.machine(), "cores": os.cpu_count() or 0}
    if sys.platform == "darwin":
        out["chip"] = _sysctl("machdep.cpu.brand_string") or None
        out["apple_silicon"] = _sysctl("hw.optional.arm64") == "1"
        mem = _sysctl("hw.memsize")
        if mem.isdigit():
            out["memory_gb"] = round(int(mem) / 1024 ** 3)
    if "memory_gb" not in out:
        try:
            out["memory_gb"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3)
        except (ValueError, OSError, AttributeError):
            pass
    return {k: v for k, v in out.items() if v is not None}


def capabilities(transcribe: bool, edits_out: Path | None) -> dict:
    """What this Mac can do, sent with each claim so the server only hands it jobs it can do in full:
    speech (Whisper), vision (SigLIP picture search), describe (Qwen3-VL shot descriptions), subjects (Apple Vision, for vertical crops), edits (an
    edits folder), endcard and fades (this version can add them). Checked once at start: installing an extra means restarting the worker anyway."""
    from . import describe as D
    from . import embed as E
    from . import subjects as S

    return {"can": {"speech": bool(transcribe and A.speech_available()), "vision": E.available(),
                    "describe": D.available(), "subjects": S.available(), "edits": edits_out is not None,
                    "endcard": True, "fades": True},
            "machine": machine_info()}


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


def read_speed(src: Path, n: int = 64 * 1024 * 1024) -> float | None:
    """MB/s reading n bytes from the middle of a clip on the share (the start was just read for the
    fingerprint, so it may be cached). Only for clips big enough to give a fair number."""
    size = src.stat().st_size
    if size < 4 * n:
        return None
    with src.open("rb") as fh:
        fh.seek((size // 2) & ~0xFFFF)
        t, got = time.perf_counter(), 0
        while got < n and (chunk := fh.read(min(1 << 22, n - got))):
            got += len(chunk)
    return got / 1e6 / max(time.perf_counter() - t, 1e-6)


def build_info() -> str:
    """Which build of the worker this is, for the pages: the commit the Mac app was built from (written by its
    build.sh into _build.py), or, run from a checkout, "dev <commit>"."""
    try:
        from ._build import BUILD  # type: ignore[import-not-found]
        return str(BUILD)
    except ImportError:
        pass
    here = str(Path(__file__).resolve().parent)
    try:
        h = subprocess.run(["git", "-C", here, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5)
        if h.returncode == 0 and h.stdout.strip():
            dirty = subprocess.run(["git", "-C", here, "status", "--porcelain", "--", "."], capture_output=True,
                                   text=True, timeout=5).stdout.strip()
            return f"dev {h.stdout.strip()}" + (" + local changes" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def expected_server_code() -> str | None:
    """The fingerprint of the server code this worker was built with (see campmemories_server.code_id), or,
    run from a checkout, that of the checkout's nas-agent."""
    try:
        from ._build import SERVER_CODE  # type: ignore[import-not-found]
        return str(SERVER_CODE)
    except ImportError:
        pass
    src = Path(__file__).resolve().parents[3] / "nas-agent" / "src"
    if not (src / "campmemories_server" / "__init__.py").is_file():
        return None
    try:
        r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                            "import campmemories_server as s; print(s.code_id())", str(src)],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def hf_cache() -> Path:
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    return Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface") / "hub"


def models_state(models: list[tuple[str, str]]) -> list[dict]:
    """The AI models this worker uses (role, Hugging Face name) and whether each is downloaded yet. A model
    downloads the first time a clip needs it."""
    out = []
    for role, name in models:
        snaps = hf_cache() / f"models--{name.replace('/', '--')}" / "snapshots"
        try:
            have = snaps.is_dir() and any(snaps.iterdir())
        except OSError:
            have = False
        out.append({"role": role, "model": name, "downloaded": have})
    return out


class Reporter:
    """Tells the server what this Mac is doing and how the link is, every `every` seconds, for the live
    status page. Everything here swallows its own errors: a job never stops because reporting failed."""

    def __init__(self, server: Server, worker: str, disk: Path, every: float = 30.0, speed_every: float = 900.0,
                 speed_bytes: int = 32 * 1024 * 1024, caps: dict | None = None,
                 models: list[tuple[str, str]] | None = None):
        self.server, self.worker, self.disk, self.caps = server, worker, disk, caps
        self.models = models or []
        self.build = build_info()
        self.server_code = expected_server_code()
        self.every, self.speed_every, self.speed_bytes = every, speed_every, speed_bytes
        self.lock = threading.Lock()
        self.status, self.job = "idle", None
        self.link: dict[str, float] = {}
        self.samples: list[dict] = []
        self.last_speed = 0.0
        self.last_error = ""
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="reporter")

    # what the worker loop tells it
    def working(self, job_id: int, clip: str, stage: str, status: str = "indexing") -> None:
        with self.lock:
            self.status = status
            since = self.job["since"] if self.job and self.job["id"] == job_id and self.job["stage"] == stage else time.time()
            self.job = {"id": job_id, "clip": clip, "stage": stage, "since": since}

    def progress(self, job_id: int, fraction: float) -> None:
        """How far along the current step is (rendering), shown on the live page."""
        with self.lock:
            if self.job and self.job["id"] == job_id:
                self.job["progress"] = round(fraction, 3)

    def idle(self) -> None:
        with self.lock:
            self.status, self.job = "idle", None

    def waiting(self, why: str) -> None:
        with self.lock:
            self.status, self.job = f"waiting: {why}", None

    def measured(self, kind: str, value: float | None) -> None:
        if value is None:
            return
        with self.lock:
            self.link[kind] = round(value, 2)
            self.samples.append({"kind": kind, "value": round(value, 2)})

    # the loop
    def mac_state(self) -> dict:
        out: dict = {}
        try:
            out["disk_free_gb"] = round(shutil.disk_usage(self.disk).free / 1e9, 1)
        except OSError:
            pass
        try:
            out["load"] = round(os.getloadavg()[0], 2)
        except OSError:
            pass
        try:
            out["memory_gb"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3)
        except (ValueError, OSError):
            pass
        return out

    def send(self, status: str | None = None) -> bool:
        try:
            self.measured("rtt_ms", self.server.rtt_ms())
            if self.speed_bytes and time.time() - self.last_speed >= self.speed_every:
                self.last_speed = time.time()
                down, up = self.server.speed_test(self.speed_bytes)
                self.measured("down_mbps", down)
                self.measured("up_mbps", up)
        except ServerError as e:
            self._log(str(e))
        with self.lock:
            body = {"worker": self.worker, "status": status or self.status, "job": self.job, "link": dict(self.link),
                    "mac": self.mac_state(), "version": __version__, "build": self.build,
                    "server_code": self.server_code,
                    "models": models_state(self.models), "samples": list(self.samples)}
            if self.caps:
                body["caps"] = self.caps
            sent = len(self.samples)
        try:
            self.server._req("POST", "/api/workers/report", body=body, timeout=min(self.server.timeout, 15))
        except ServerError as e:
            self._log(str(e))
            with self.lock:  # keep only the newest few for next time
                self.samples = self.samples[-20:]
            return False
        with self.lock:
            del self.samples[:sent]
        self.last_error = ""
        return True

    def _log(self, msg: str) -> None:
        if msg != self.last_error:
            A.log(f"status report: {msg}")
            self.last_error = msg

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.send()
            except Exception as e:  # noqa: BLE001 - reporting must never take the worker down
                self._log(f"{type(e).__name__}: {e}")
            self.stop_event.wait(self.every)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop_event.set()
        self.speed_bytes = 0
        # A report the thread already has on its way must land first, or the server could hear "stopped" and then
        # "idle". A few seconds at most: launchd allows a stopping worker about 20.
        if self.thread.is_alive() and self.thread is not threading.current_thread():
            self.thread.join(timeout=5)
        try:
            self.send("stopped")
        except Exception:  # noqa: BLE001
            pass


class _NoReport:
    def working(self, *a, **k): pass
    def progress(self, *a): pass
    def idle(self): pass
    def waiting(self, why): pass
    def measured(self, *a): pass


def progress_mark() -> str:
    """What has moved since the job began: ticks (steps logged, video encoded, clips restored) and this
    process's CPU time in 10 s steps (Whisper and SigLIP run in-process). The server only compares marks:
    the same mark for long enough means the job is stuck, not slow."""
    ru = resource.getrusage(resource.RUSAGE_SELF)
    return f"{A.ticks()}.{int((ru.ru_utime + ru.ru_stime) // 10)}"


# The job the main thread is working on, and one the server has taken back. A signal from the heartbeat
# thread makes the main thread drop it (raising JobTakenBack) wherever it is, even inside a long encode.
_drop_lock = threading.Lock()
_current_job: list = [None]
_drop_job: list = [None]


def _on_drop(signum, frame):
    with _drop_lock:
        hit = _drop_job[0] is not None and _drop_job[0] == _current_job[0]
        _drop_job[0] = None
    if hit:
        raise JobTakenBack()


def install_drop_handler() -> bool:
    """Call once from the main thread. Returns False where signals can't be used (then a taken-back job
    simply runs on, and the server refuses its result)."""
    try:
        signal.signal(signal.SIGUSR1, _on_drop)
        return True
    except (ValueError, AttributeError):
        return False


class Heartbeat:
    """Keeps the job's claim alive while a long clip is analyzed, and tells the server how far it got.
    If the server says the job is no longer this Mac's (409), the job is dropped."""

    def __init__(self, server: Server, job_id: int, worker: str, every: float):
        self.server, self.job_id, self.worker, self.every = server, job_id, worker, every
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.main = threading.main_thread().ident

    def run(self):
        while not self.stop.wait(self.every):
            try:
                self.server.call("POST", f"/api/jobs/{self.job_id}/heartbeat",
                                 {"worker": self.worker, "progress": progress_mark()})
            except ServerError as e:
                if e.status == 409:
                    print(f"  ! the server gave job {self.job_id} to another Mac (no progress here for too long, "
                          "or handed on from the server page); dropping it", flush=True)
                    with _drop_lock:
                        if _current_job[0] != self.job_id:
                            return
                        _drop_job[0] = self.job_id
                    try:
                        signal.pthread_kill(self.main, signal.SIGUSR1)
                    except (OSError, AttributeError, ValueError):
                        pass
                    return
                A.log(f"heartbeat: {e}")

    def __enter__(self):
        with _drop_lock:
            _current_job[0] = self.job_id
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        with _drop_lock:
            _current_job[0] = None


def run_job(job: dict, server: Server, worker: str, shares: dict[str, Path], catalog: Catalog,
            cache_root: Path, cfg: Config, transcribe: bool, lease_s: float, report=None) -> str:
    report = report or _NoReport()
    fp = job["fp"]
    first = (job.get("paths") or [{}])[0]
    name = f"{first.get('root', '')}/{first.get('rel', '')}" if first else str(fp)
    report.working(job["id"], name, "checking the file")
    src = local_path(job, shares)
    if fingerprint(src) != fp:
        raise ValueError(f"{src} doesn't match the server's clip (it changed, or the --share points elsewhere)")
    print(f"  {src.name}", flush=True)
    try:
        report.measured("read_MBps", read_speed(src))
    except OSError:
        pass
    with Heartbeat(server, job["id"], worker, max(10.0, min(lease_s / 3, 300.0))):
        report.working(job["id"], name, "analyzing")
        info = probe(src)
        A.on_step(lambda s: report.working(job["id"], name, A.STEPS.get(s, s)))
        try:
            clip, rows = analyze_clip(src, info, fp, cache_root, cfg, transcribe and A.speech_available())
        finally:
            A.on_step(None)
        catalog.put_clip(clip, rows)
        cache = ClipCache(cache_root, fp)
        proxy = cache.path("proxy.mp4")
        if proxy.exists():
            report.working(job["id"], name, "uploading the proxy")
            try:
                t = time.perf_counter()
                server.upload(f"/api/clips/{fp}/proxy", proxy)
                if proxy.stat().st_size >= 8 * 1024 * 1024:
                    report.measured("upload_MBps", proxy.stat().st_size / 1e6 / max(time.perf_counter() - t, 1e-6))
            except ServerError as e:  # e.g. the share is read-only: the results still go to the catalog
                A.log(f"proxy not saved on the server: {e}")
        report.working(job["id"], name, "sending results")
        reply = server.call("POST", f"/api/jobs/{job['id']}/complete",
                            {"worker": worker, "results": results_for(clip, rows, cache)})
    A.log(f"sent to the server ({reply.get('sidecars_written', 0)} .cc-index folder(s) written)")
    return src.name


# --- edits ------------------------------------------------------------------------------------

def restore_clip(server: Server, fp: str, path: Path, catalog: Catalog, cache_root: Path) -> None:
    """Put a clip another Mac (or an older catalog) indexed into this Mac's catalog and cache, from the
    server's copy of its analysis, so it can be cut without analyzing it again."""
    clip = server.call("GET", f"/api/clips/{fp}/results/clip")["data"]
    rows = decode_rows(server.call("GET", f"/api/clips/{fp}/results/moments")["data"])
    try:
        files = server.call("GET", f"/api/clips/{fp}/results/cache")["data"]
    except ServerError:
        files = {}
    cache = ClipCache(cache_root, fp)
    for name, data in files.items():
        if "/" in name or name.startswith("."):
            continue
        if name.endswith(".npy"):
            (cache.dir / name).write_bytes(base64.b64decode(data["base64"]))
        elif name.endswith(".json"):
            (cache.dir / name).write_text(json.dumps(data))
    catalog.put_clip({**clip, "path": str(path), "name": path.name}, rows)


def cloud_session(job: dict, server: Server, worker: str):
    """Claude for this edit (cloud.py), when the video asked for it and the server gave a key and money left.
    Each call's cost goes to the server at once, which keeps the month's spend against the cap."""
    c = job.get("cloud")
    if not (job["params"].get("cloud") and isinstance(c, dict) and c.get("key")):
        return None
    from . import cloud as C

    def tell(call: dict) -> None:
        server.call("POST", "/api/cloud/usage", {"job": job["id"], "worker": worker, **call})
    return C.Session(c["key"], float(c.get("left_usd") or 0), tell)


def safe_name(s: str) -> str:
    """A title as a folder name on any share (no slashes or characters SMB refuses)."""
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", s).strip(" .")
    return re.sub(r"\s+", " ", s)[:80] or "Untitled"


def fetch(server: Server, kind: str, item: str, rev: str | None, d: Path) -> Path:
    """This Mac's copy of a file in one of the NAS's libraries ("music" or "endcards"). An item is named by its
    path in the library, which may hold folders and spaces; the copy here is keyed by the name and its version, so
    a file replaced under the same name is fetched again."""
    d.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(f"{item}|{rev or ''}".encode()).hexdigest()[:16]
    f = d / f"{key}{Path(item).suffix.lower()}"
    if not f.exists():
        server.download(f"/api/{kind}/{urllib.parse.quote(item)}", f)
    return f


def fetch_card(server: Server, card: dict, cache_root: Path, out_root: Path, cfg: Config) -> dict:
    """A video's end card for each shape, from the NAS. A copy goes into the edits folder's "End Cards", where the
    Premiere and Final Cut files point, so they open with the card on any Mac."""
    from . import endcard as EC
    from .render import no_ampersand   # Premiere can't open a file that names a card with one

    def one(ref: dict, name: str) -> dict:
        f = fetch(server, "endcards", ref["id"], ref.get("rev"), cache_root / "endcards")
        return EC.load(EC.keep_copy(f, out_root / "End Cards", safe_name(no_ampersand(name))), name, cfg)

    main = one(card, card["name"])
    v = card.get("vertical")
    return {"horizontal": main, "vertical": one(v, f"{card['name']} - Vertical") if v else main}


def run_edit(job: dict, server: Server, worker: str, shares: dict[str, Path], catalog: Catalog, cache_root: Path,
             cfg: Config, out_root: Path, lease_s: float, report=None) -> str:
    from .cli import ReelError, SameCut, cut_reel  # the CLI owns the reel pipeline; imported here to keep startup light

    report = report or _NoReport()
    p = job["params"]
    title, variant = p.get("title") or f"Edit {job['id']}", p.get("variant") or "A"
    label = f"{title} {variant}"
    report.working(job["id"], label, "gathering clips", "exporting")
    print(f"  {label}: {len(job.get('clips') or [])} clip(s) to draw from", flush=True)
    with Heartbeat(server, job["id"], worker, max(10.0, min(lease_s / 3, 300.0))):
        clips, missing, restored = {}, [], 0
        for c in job.get("clips") or []:
            try:
                src = local_path(c, shares)
            except FileNotFoundError:
                missing.append(c["paths"][0]["rel"] if c.get("paths") else c["fp"])
                continue
            have = catalog.clip(c["fp"])
            if have is None:
                restore_clip(server, c["fp"], src, catalog, cache_root)
                restored += 1
                A.tick()
            elif have["path"] != str(src):
                catalog.update_path(c["fp"], str(src))
            # The server reads drone tags, and keywords and stars (CC Media Sherpa, Premiere) from the files
            clips[c["fp"]] = {**catalog.clip(c["fp"]), "drone": bool(c.get("drone")),
                              "keywords": c.get("keywords") or [], "stars": c.get("stars")}
        if restored:
            A.log(f"rebuilt {restored} clip(s) from the server's analysis")
        if missing:
            A.log(f"{len(missing)} clip(s) not found on this Mac's shares, left out: {', '.join(missing[:5])}")
        if not clips:
            raise FileNotFoundError("none of this edit's clips are indexed and reachable from this Mac"
                                    + (f" (not found: {', '.join(missing[:5])})" if missing else ""))
        music = None
        if p.get("music"):
            report.working(job["id"], label, "fetching the music", "exporting")
            music = fetch(server, "music", p["music"], p.get("music_rev"), cache_root / "music")
        end_card = None
        if p.get("end_card"):
            report.working(job["id"], label, "fetching the end card", "exporting")
            end_card = fetch_card(server, p["end_card"], cache_root, out_root, cfg)
        when = datetime.fromtimestamp(job.get("created") or time.time()).strftime("%Y-%m-%d")
        group = p.get("group") or f"job{job['id']}"
        folder = Path(video_folder(out_root, f"{when} {safe_name(title)}", group)) / safe_name(label)
        out_dir = out_root / folder
        report.working(job["id"], label, "planning and rendering", "exporting")
        if "earlier" in job:
            # The server's record of this video's finished variants, whichever Mac made them
            earlier_cuts = [(f"{title} {e['variant']}", [tuple(u) for u in e["uses"]]) for e in job["earlier"]]
        else:  # an older server: only what this Mac made itself
            earlier_cuts = catalog.cuts_for_group(group)
        used = [u for _, uses in earlier_cuts for u in uses]
        kw = dict(length=float(p.get("length") or 60), label=label, music=str(music) if music else None,
                  camp_sound=p.get("camp_sound") or "duck", crop=False, seed=int(p.get("seed") or 0),
                  name=safe_name(label), drone_max=p.get("drone_max"),
                  edit_for=p.get("edit_for") or "horizontal", export_both=bool(p.get("export_both")),
                  prompt=p.get("prompt"), interpreter=p.get("interpreter") or "simple",
                  title=title, description=p.get("description") or "",
                  keyword_counts={k["name"]: int(k["clips"]) for k in job.get("keyword_counts") or []},
                  recent=job.get("recent") or [], proxies_left_out=int(job.get("proxies_left_out") or 0),
                  cloud=cloud_session(job, server, worker), cloud_off=job.get("cloud_off"), end_card=end_card,
                  fade_in=float(p.get("fade_in") or 0), fade_out=float(p.get("fade_out") or 0),
                  progress=lambda f: report.progress(job["id"], f), log=lambda m: print(f"  {m}", flush=True))
        reused = False
        try:
            made = cut_reel(catalog, clips, cfg, cache_root, out_dir, used=used, **kw)
            # A small pool: avoiding earlier variants' moments leaves a short cut. Share them instead.
            reused = bool(used) and made["length"] < cfg.variant_min_share * kw["length"]
        except ReelError:
            if not used:
                raise
            reused = True  # the earlier variants took every usable moment; share them rather than fail
        if reused:
            print("  too few unused moments; sharing the earlier variants' moments", flush=True)
            earlier = [(n, _cut_key(u)) for n, u in earlier_cuts]

            def same_as(picks):
                key = _cut_key([(c["fp"], c["src_in"], c["src_out"]) for c in picks])
                return next((n for n, k in earlier if k == key), None)

            try:
                made = cut_reel(catalog, clips, cfg, cache_root, out_dir, used=[], same_as=same_as, **kw)
            except SameCut as e:
                # A copy of an earlier variant is no use to anyone: say so instead of saving it.
                # Remove what the first, shorter try wrote (only CampMemories.ai's own files), and the folder if empty.
                n = kw["name"]
                for f in ("edl.json", "edl - Horizontal.json", "edl - Vertical.json", "report.md", f"{n}.mp4",
                          f"{n}.fcpxml", f"{n} - Premiere.xml", f"{n} - Vertical.mp4", f"{n} - Vertical - Premiere.xml"):
                    (out_dir / f).unlink(missing_ok=True)
                if out_dir.is_dir() and not any(out_dir.iterdir()):
                    out_dir.rmdir()
                print(f"  not saved: it would be the same as {e.args[0]} (too little footage for another cut)",
                      flush=True)
                server.call("POST", f"/api/jobs/{job['id']}/complete", {"worker": worker, "results": {"edit": {
                    "version": EDIT_RESULT_VERSION,
                    "data": {"folder": None, "files": [], "length": 0, "clips": 0, "sources": 0,
                             "missing": len(missing), "restored": restored, "reused": True,
                             "same_as": e.args[0]}}}})
                return label
        catalog.record_edit(label, made["length"], str(out_dir), {"group": group, "variant": variant, "title": title},
                            made["clips"])
        brief = [f"# {title}, variant {variant}", ""]
        if made["length"] < cfg.variant_min_share * kw["length"]:
            st = made.get("stats") or {}
            brief += [f"**Shorter than asked: {made['length']:.0f} s of {kw['length']:.0f} s.** The sources hold "
                      f"{_dur(made.get('pool_s') or 0)} of footage in {len(clips)} clip(s), and only "
                      f"{len(made['clips'])} moment(s) passed the checks (no near-repeats, at most "
                      f"{cfg.max_per_shot} per shot, picks spread apart). Add more folders to its sources, "
                      "or ask for a shorter video.", ""]
        brief += [f"- Length asked: {kw['length']:.0f} s; made: {made['length']:.1f} s from {len(made['clips'])} clips",
                 f"- Seed: {kw['seed']}" + (" (the plain cut)" if not kw["seed"] else ""),
                 f"- Music: {p.get('music_name') or 'none'}" + (f"; camp sound: {kw['camp_sound']}" if music else ""),
                 f"- Clips drawn from: {len(clips)}" + (f"; {len(missing)} not found on this Mac" if missing else "")
                 + (f"; {restored} rebuilt from the server" if restored else ""),
                 "- Shares moments with earlier variants (there weren't enough for a different cut)" if reused else
                 "- Avoids the moments earlier variants of this video used"]
        if p.get("description"):
            brief += ["", "## Description", "", p["description"]]
        if p.get("prompt"):
            brief += ["", "## Prompt", "", p["prompt"]]
        rp = out_dir / "report.md"
        rp.write_text("\n".join(brief) + "\n\n" + rp.read_text())
        report.working(job["id"], label, "sending results", "exporting")
        mp4 = next((f for f in made["files"] if f.endswith(".mp4")), None)
        server.call("POST", f"/api/jobs/{job['id']}/complete", {"worker": worker, "results": {"edit": {
            "version": EDIT_RESULT_VERSION,
            "poster": poster_jpeg(out_dir / mp4, made["length"]) if mp4 else None,
            "data": {"folder": str(folder), "files": made["files"], "length": made["length"],
                     "clips": len(made["clips"]), "sources": made["sources"], "missing": len(missing),
                     "restored": restored, "reused": reused,
                     "uses": [[c["fp"], round(c["src_in"], 3), round(c["src_out"], 3)] for c in made["clips"]]}}}})
    A.log(f"edit saved in {out_dir}")
    return label


VIDEO_MARK = ".campmemories-video"


def video_folder(out_root: Path, name: str, group: str) -> str:
    """The folder for one video's variants: its date and title, unless another video (a copy queued the same
    day with the same title) already has it, then "<name> (2)" and so on. A mark file says whose it is, so a
    video's later variants and retries find their own folder again."""
    n = 1
    while True:
        cand = name if n == 1 else f"{name} ({n})"
        d = out_root / cand
        mark = d / VIDEO_MARK
        if not d.exists() or (d.is_dir() and not any(d.iterdir())):
            d.mkdir(parents=True, exist_ok=True)
            mark.write_text(group)
            return cand
        if mark.is_file() and mark.read_text().strip() == group:
            return cand
        n += 1


def poster_jpeg(video: Path, length: float, width: int = 320) -> str | None:
    """A small still from a finished video for the mesh view's Videos cluster: one frame a third of the way in,
    320 px wide, as base64 JPEG (about 15 to 30 KB). None if it can't be made; the edit is fine without it."""
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, length / 3):.2f}", "-i", str(video),
                            "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "5", "-f", "image2", "-c:v", "mjpeg",
                            "pipe:1"], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0 or not r.stdout.startswith(b"\xff\xd8") or len(r.stdout) > 200_000:
        return None
    return base64.b64encode(r.stdout).decode("ascii")


def _cut_key(uses) -> frozenset:
    """A cut's moments, to 0.1 s, so two variants with the same picks compare equal."""
    return frozenset((fp, round(a, 1), round(b, 1)) for fp, a, b in uses)


def _dur(s: float) -> str:
    s = round(s)
    return f"{s} s" if s < 120 else f"{s / 60:.0f} min" if s < 7200 else f"{s / 3600:.1f} h"


class KeepAwake:
    """Holds off idle sleep while a job runs (macOS caffeinate), so the Mac sleeps again when the queue is empty."""

    def __enter__(self):
        self.p = None
        if sys.platform == "darwin" and shutil.which("caffeinate"):
            try:
                self.p = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            except OSError:
                self.p = None
        return self

    def __exit__(self, *exc):
        if self.p:
            self.p.terminate()


WAKE_HOLD_S = 300      # after the Mac wakes from sleep, stay awake this long to remount and look for work
WAKE_JUMP_S = 30       # the wall clock ran this much ahead of the process's own clock: the Mac was asleep
IDLE_STEP_S = 5        # idle waits are cut into steps this short, so a woken Mac asks for work within seconds


def hold_awake(seconds: float) -> None:
    """Keeps the Mac from idle sleep for a while (a timed caffeinate that ends on its own)."""
    if sys.platform == "darwin" and shutil.which("caffeinate"):
        try:
            subprocess.Popen(["caffeinate", "-i", "-t", str(int(seconds))])
        except OSError:
            pass


def _awake_clock() -> float:
    """Seconds the Mac has been awake: macOS's uptime clock stops while it sleeps (elsewhere, monotonic)."""
    if hasattr(time, "CLOCK_UPTIME_RAW"):
        return time.clock_gettime(time.CLOCK_UPTIME_RAW)
    return time.monotonic()


def idle_wait(seconds: float, step: float = IDLE_STEP_S, clock=time.time, mono=_awake_clock,
              sleep=time.sleep) -> bool:
    """Waits between looks for work. Returns True early when the Mac has just woken from sleep.

    A Mac woken by the NAS (Wake-on-LAN) often wakes only briefly and sleeps again within a minute unless
    something holds it awake. The uptime clock stops while the Mac sleeps and the wall
    clock doesn't, so a gap between them means it slept: then hold it awake and look for work at once."""
    end = mono() + seconds
    while True:
        w0, m0 = clock(), mono()
        left = end - m0
        if left <= 0:
            return False
        sleep(min(step, left))
        if (clock() - w0) - (mono() - m0) > WAKE_JUMP_S:
            print(f"  woke from sleep: staying awake {WAKE_HOLD_S // 60} min to look for work", flush=True)
            hold_awake(WAKE_HOLD_S)
            return True


def shares_missing(shares: dict[str, Path]) -> list[str]:
    """Shares that aren't mounted right now (an empty mount point counts as not mounted)."""
    out = []
    for name, p in shares.items():
        try:
            if not p.is_dir() or not any(p.iterdir()):
                out.append(name)
        except OSError:
            out.append(name)
    return out


def work(server: Server, shares: dict[str, Path], catalog: Catalog, cache_root: Path, cfg: Config, *,
         worker: str | None = None, transcribe: bool = True, watch: bool = False, limit: int = 0,
         idle_s: float = 60.0, report_every: float = 30.0, edits_out: Path | None = None) -> WorkerReport:
    """Work through the server's index jobs, and its edit jobs too when edits_out is set. Stops when the
    queue is empty, unless watch is set. report_every=0 turns off status reports to the server."""
    worker = worker or socket.gethostname().split(".")[0]
    caps = capabilities(transcribe, edits_out)
    names = {"speech": "Whisper", "vision": "SigLIP", "describe": "Qwen3-VL (describing)", "subjects": "Apple Vision",
             "edits": "an edits folder", "endcard": "end cards", "fades": "fades"}
    has = [n for k, n in names.items() if caps["can"][k]]
    print(f"  this Mac has: {', '.join(has) or 'none of Whisper, SigLIP, Apple Vision'}; the server hands it only "
          "jobs it can do in full", flush=True)
    if threading.current_thread() is threading.main_thread():
        install_drop_handler()
    args = (server, shares, catalog, cache_root, cfg, worker, transcribe, watch, limit, idle_s, edits_out, caps)
    if not report_every:
        return _work(*args, _NoReport())
    from . import describe as D
    from . import embed as E
    models = ([("Whisper", cfg.whisper_model)] if caps["can"]["speech"] else []) + \
             ([("SigLIP", E.MODEL)] if caps["can"]["vision"] else []) + \
             ([("Qwen3-VL", D.MODEL)] if caps["can"]["describe"] else [])
    with Reporter(server, worker, cache_root, every=report_every, caps=caps, models=models) as reporter:
        return _work(*args, reporter)


def _work(server, shares, catalog, cache_root, cfg, worker, transcribe, watch, limit, idle_s, edits_out, caps,
          reporter) -> WorkerReport:
    rep = WorkerReport()
    kinds = ["index", "edit"] if edits_out else ["index"]
    told = ""
    while not limit or len(rep.done) + len(rep.failed) < limit:
        gone = shares_missing({**shares, **({"edits folder": edits_out} if edits_out else {})}) if watch else []
        if edits_out and not watch and not edits_out.is_dir():
            gone = ["edits folder"]
        if gone:
            # A share that isn't mounted (after a reboot, or a network drop) would fail every job: wait instead.
            msg = "not mounted: " + ", ".join(gone)
            if msg != told:
                print(f"  waiting: {msg}", flush=True)
                told = msg
            reporter.waiting(msg)
            if not watch:
                break
            idle_wait(idle_s)
            continue
        told = ""
        got = server.call("POST", "/api/jobs/claim", {"worker": worker, "kinds": kinds, "caps": caps})
        job = got.get("job")
        if job is None:
            reporter.idle()
            if not watch:
                break
            idle_wait(idle_s)
            continue
        n = len(rep.done) + len(rep.failed) + 1
        print(f"[{n}] {job.get('kind', 'index')} job {job['id']}", flush=True)
        lease = float(got.get("lease_s", 1800))
        try:
            with KeepAwake():
                if job.get("kind") == "edit":
                    rep.done.append(run_edit(job, server, worker, shares, catalog, cache_root, cfg, edits_out, lease,
                                             reporter))
                else:
                    rep.done.append(run_job(job, server, worker, shares, catalog, cache_root, cfg, transcribe, lease,
                                            reporter))
        except JobTakenBack:
            print(f"  · job {job['id']} is with another Mac now; moving on", flush=True)
        except Exception as e:  # noqa: BLE001 - one bad clip must not stop the night
            msg = f"{type(e).__name__}: {e}"
            print(f"  ! {msg}", flush=True)
            rep.failed.append((str(job["id"]), msg))
            try:
                state = server.call("POST", f"/api/jobs/{job['id']}/fail", {"worker": worker, "error": msg})["state"]
                print(f"  ! the server will {'retry it' if state == 'queued' else 'hold it for review'}", flush=True)
            except ServerError as e2:
                print(f"  ! couldn't report the failure: {e2}", flush=True)
        reporter.idle()
    return rep
