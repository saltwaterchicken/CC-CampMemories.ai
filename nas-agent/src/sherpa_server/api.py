"""The small HTTP API the Mac talks to. JSON in and out; every route except /health needs the token.

GET  /                                    no token; the status page (it asks for the token, then reads the API)
GET  /health                              no token; for Docker health checks
GET  /api/status                          counts, folders, last scan, wake settings, NAS hardware
GET  /api/clips?since=&limit=&offset=     catalog, oldest first (since = first_seen, Unix seconds); order=newest
GET  /api/clips/<fp>                      one clip, its paths and which analysis layers it has
GET  /api/clips/<fp>/results/<layer>      one analysis layer
PUT  /api/clips/<fp>/results/<layer>      {"version": "...", "data": ...}
GET  /api/jobs?state=                     the queue
POST /api/jobs/claim                      {"worker": "studio-mac", "kinds": ["analyze"]} -> job or null
POST /api/jobs/<id>/heartbeat             {"worker": ...}  keeps the claim while working
POST /api/jobs/<id>/complete              {"worker": ..., "results": {"<layer>": {"version": ..., "data": ...}}}
POST /api/jobs/<id>/fail                  {"worker": ..., "error": "..."}  retried once, then "review"
POST /api/jobs/<id>/retry                 puts a "review" or "done" job back in the queue
GET  /api/problems                        files that couldn't be read
POST /api/scan                            scan now instead of waiting for the timer
POST /api/wake                            send Wake-on-LAN to the Mac now
"""

from __future__ import annotations

import hmac
import json
import logging
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

from . import API_VERSION, __version__
from .store import now

log = logging.getLogger("sherpa.api")
MAX_BODY = 64 * 1024 * 1024
STATUS_PAGE = (Path(__file__).parent / "static" / "index.html").read_bytes()
FP = r"([0-9a-f]{24})"


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class App:
    """Routes, kept apart from the HTTP plumbing so tests can call them directly."""

    def __init__(self, store, settings, scanner_trigger: Callable[[], None], status_extra: Callable[[], dict],
                 waker: Callable[[], None] | None):
        self.store, self.settings = store, settings
        self.trigger_scan, self.status_extra, self.waker = scanner_trigger, status_extra, waker
        self.routes: list[tuple[str, re.Pattern, Callable]] = [
            ("GET", re.compile(r"/api/status"), self.status),
            ("GET", re.compile(r"/api/clips"), self.list_clips),
            ("GET", re.compile(rf"/api/clips/{FP}"), self.get_clip),
            ("GET", re.compile(rf"/api/clips/{FP}/results/([\w.-]+)"), self.get_result),
            ("PUT", re.compile(rf"/api/clips/{FP}/results/([\w.-]+)"), self.put_result),
            ("GET", re.compile(r"/api/jobs"), self.list_jobs),
            ("POST", re.compile(r"/api/jobs/claim"), self.claim),
            ("POST", re.compile(r"/api/jobs/(\d+)/heartbeat"), self.heartbeat),
            ("POST", re.compile(r"/api/jobs/(\d+)/complete"), self.complete),
            ("POST", re.compile(r"/api/jobs/(\d+)/fail"), self.fail),
            ("POST", re.compile(r"/api/jobs/(\d+)/retry"), self.retry),
            ("GET", re.compile(r"/api/problems"), self.problems),
            ("POST", re.compile(r"/api/scan"), self.scan),
            ("POST", re.compile(r"/api/wake"), self.wake),
        ]

    def handle(self, method: str, path: str, query: dict, body: dict | None):
        for m, pattern, fn in self.routes:
            match = pattern.fullmatch(path)
            if match and m == method:
                return fn(*match.groups(), query=query, body=body or {})
        if any(p.fullmatch(path) for _, p, _ in self.routes):
            raise ApiError(405, "method not allowed")
        raise ApiError(404, "not found")

    # --- routes ----------------------------------------------------------------------

    def status(self, query, body):
        return {"version": __version__, "api": API_VERSION, "catalog": self.store.counts(),
                "folders": [str(p) for p in self.settings.roots()], **self.status_extra()}

    def list_clips(self, query, body):
        since = float(query.get("since", 0))
        limit = min(int(query.get("limit", 500)), 5000)
        offset = int(query.get("offset", 0))
        return {"clips": self.store.clips(since, limit, offset, query.get("missing") == "1", query.get("order") == "newest")}

    def get_clip(self, fp, query, body):
        c = self.store.clip(fp)
        if c is None:
            raise ApiError(404, "no such clip")
        return c

    def get_result(self, fp, layer, query, body):
        r = self.store.result(fp, layer)
        if r is None:
            raise ApiError(404, "no such result")
        return r

    def put_result(self, fp, layer, query, body):
        if "data" not in body:
            raise ApiError(400, "body needs data")
        try:
            self.store.put_result(fp, layer, str(body.get("version", "")), body["data"], now())
        except KeyError:
            raise ApiError(404, "no such clip") from None
        return {"ok": True}

    def list_jobs(self, query, body):
        state = query.get("state")
        if state and state not in ("queued", "running", "done", "review"):
            raise ApiError(400, "state must be queued, running, done or review")
        return {"jobs": self.store.jobs(state)}

    def _worker(self, body) -> str:
        w = str(body.get("worker", "")).strip()
        if not w:
            raise ApiError(400, "body needs worker")
        return w[:100]

    def claim(self, query, body):
        job = self.store.claim(self._worker(body), self.settings.lease_s, now(), body.get("kinds"))
        if job is not None:
            job["clip"] = self.store.clip(job["fp"]) if job["fp"] else None
        return {"job": job, "lease_s": self.settings.lease_s}

    def _job_call(self, fn, job_id):
        try:
            return fn()
        except KeyError:
            raise ApiError(404, f"no such job {job_id}") from None
        except PermissionError as e:
            raise ApiError(409, str(e)) from None

    def heartbeat(self, job_id, query, body):
        w = self._worker(body)
        self._job_call(lambda: self.store.heartbeat(int(job_id), w, self.settings.lease_s, now()), job_id)
        return {"ok": True}

    def complete(self, job_id, query, body):
        w = self._worker(body)
        self._job_call(lambda: self.store.complete(int(job_id), w, body.get("results") or {}, now()), job_id)
        return {"ok": True}

    def fail(self, job_id, query, body):
        w = self._worker(body)
        state = self._job_call(lambda: self.store.fail(int(job_id), w, str(body.get("error", "")),
                                                       self.settings.max_attempts, now()), job_id)
        return {"state": state}

    def retry(self, job_id, query, body):
        self._job_call(lambda: self.store.retry(int(job_id), now()), job_id)
        return {"ok": True}

    def problems(self, query, body):
        return {"problems": self.store.problems()}

    def scan(self, query, body):
        self.trigger_scan()
        return {"ok": True}

    def wake(self, query, body):
        if self.waker is None:
            raise ApiError(400, "set SHERPA_MAC_ADDRESS to use Wake-on-LAN")
        self.waker()
        return {"ok": True}


def make_server(app: App, token: str, host: str = "0.0.0.0", port: int = 8750) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = f"SherpaServer/{__version__}"

        def log_message(self, fmt, *args):
            log.debug("%s %s", self.address_string(), fmt % args)

        def _send(self, status: int, payload) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send_page(self, page: bytes) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(page)

        def _do(self, method: str) -> None:
            url = urlparse(self.path)
            if method == "GET" and url.path == "/health":
                return self._send(200, {"ok": True, "version": __version__})
            if method == "GET" and url.path in ("/", "/index.html"):
                # The status page holds no data itself; it asks for the token and then reads the API.
                return self._send_page(STATUS_PAGE)
            given = self.headers.get("Authorization", "")
            if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
                return self._send(401, {"error": "missing or wrong token"})
            try:
                body = None
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_BODY:
                    raise ApiError(413, "body too large")
                if length:
                    try:
                        body = json.loads(self.rfile.read(length))
                    except json.JSONDecodeError:
                        raise ApiError(400, "body must be JSON") from None
                    if not isinstance(body, dict):
                        raise ApiError(400, "body must be a JSON object")
                query = {k: v[-1] for k, v in parse_qs(url.query).items()}
                self._send(200, app.handle(method, url.path.rstrip("/") or "/", query, body))
            except ApiError as e:
                self._send(e.status, {"error": str(e)})
            except ValueError as e:
                self._send(400, {"error": str(e)})
            except Exception:  # noqa: BLE001
                log.exception("error handling %s %s", method, url.path)
                self._send(500, {"error": "internal error"})

        def do_GET(self):
            self._do("GET")

        def do_POST(self):
            self._do("POST")

        def do_PUT(self):
            self._do("PUT")

    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    return srv
