"""The small HTTP API the Mac talks to. JSON in and out; every route except /health needs the token.

GET  /                                    no token; the status page (it asks for the token, then reads the API)
GET  /live                                no token; the live status page (asks for the token here)
GET  /mesh                                no token; the mesh view, the landing page (asks for the token here)
GET  /health                              no token; for Docker health checks
GET  /manifest.webmanifest, /favicon.png, /apple-touch-icon.png, /icon-192.png, /icon-512.png
                                          no token, both ports; the web app manifest and the logo's icons (if built in)
GET  /api/live                            everything the live page shows: Macs, link speed, ingest, edits, problems
POST /api/workers/report                  the Mac every 30 s: {"worker", "status", "job", "mac", "link", "samples",
                                          "caps"}  (caps: what it can do, see matching.py)
POST /api/workers/forget                  {"worker": name}  drop a Mac that's gone for good from the pages
POST /api/workers/label                   {"worker": name, "label": "Office mini"}  the name people see; "" for its own
POST /api/workers/pause                   {"worker": name, "paused": true|false}  the mesh view's Pause / Resume: a paused
                                          Mac gets no jobs, and its app freezes the worker on the job it holds
GET  /api/videos/<id>/poster.jpg          a finished video's still (the mesh view's Videos cluster)
POST /api/workers/stop                    {"worker": name}  Stop and return to queue: pauses it, its job back to the queue
GET  /api/speedtest?bytes=N               N bytes (up to 64 MB) for the Mac to time a download
PUT  /api/speedtest                       the Mac sends up to 64 MB to time an upload; they are thrown away
GET  /api/status                          counts, folders, last scan, wake settings, NAS hardware
GET  /api/clips?since=&limit=&offset=     catalog, oldest first (since = first_seen, Unix seconds); order=newest
GET  /api/clips/<fp>                      one clip, its paths and which analysis layers it has
GET  /api/clips/<fp>/results/<layer>      one analysis layer
PUT  /api/clips/<fp>/results/<layer>      {"version": "...", "data": ...}
PUT  /api/clips/<fp>/proxy                the Mac's 540p proxy, raw video bytes; saved in .cc-index beside the clip
GET  /api/browse?root=&path=[&pooled=1]   no root: the shares; else one folder's folders and clips, with their state
                                          (pooled=1: only what's in the pool, for choosing a video's sources)
GET  /api/pool                            what has been added to the pool
POST /api/pool                            {"root": "Footage", "paths": ["2026-07-09", "x/A001.MP4"]} add and queue
POST /api/pool/remove                     {"root": ..., "paths": [...]}  stop including; results are kept
GET  /api/jobs?state=                     the queue
POST /api/jobs                            {"kind": "edit", "params": {...}}  edits run after all indexing
POST /api/jobs/claim                      {"worker": "studio-mac", "kinds": ["index"], "caps": {...}} -> job or null
                                          With several Macs, each gets only jobs it can do in full (caps
                                          {"can": {"speech", "vision", "subjects", "edits"}}; none sent = any job)
POST /api/jobs/<id>/heartbeat             {"worker": ..., "progress": "<mark>"}  keeps the claim while working; a
                                          job whose mark doesn't change for CAMPMEMORIES_STALL goes to another Mac
                                          (the old Mac's next heartbeat gets 409 and drops it)
POST /api/jobs/<id>/handon                takes a running job from its Mac for another one (the page's button)
POST /api/jobs/<id>/complete              {"worker": ..., "results": {"<layer>": {"version": ..., "data": ...}}}
                                          index jobs: the results are also written to .cc-index beside the clip
POST /api/jobs/<id>/fail                  {"worker": ..., "error": "..."}  retried once, then "review"
POST /api/jobs/<id>/retry                 puts a "review", "dismissed" or "done" job back in the queue
POST /api/jobs/<id>/dismiss               sets a "review" job aside: not a problem, not queued again, still retryable
POST /api/jobs/<id>/cancel                takes a waiting (or held) job out of the queue
GET  /api/edits                           tonight's videos and their variants, newest first
POST /api/edits                           {"title", "description", "prompt", "length", "sources": [{"root", "path"}],
                                           "variants": 1-5, "music": id or null, "camp_sound",
                                           "drone_max": {"unit": "pct"|"min", "value"} or null; left out = the default,
                                           "edit_for": "horizontal"|"vertical", "export_both": bool,
                                           "keywords": [...] (only clips tagged with any of them; "only #tag"
                                           in the prompt adds to these),
                                           "interpreter": "simple" | "model" (how the Mac reads the prompt;
                                           "model" also reads the title and description, and needs a Mac
                                           with the describer's model),
                                           "run_on": a Mac's worker name, or null for any Mac,
                                           "end_card": id or null (left out = the default),
                                           "fade_in", "fade_out": seconds from and to black: 0, 0.5, 1 or 2
                                           (left out = the default),
                                           "cloud": bool (Claude reads the Prompt and plans the cut, from text,
                                           with the key and cap below; made on the Mac as usual if it can't)}
                                           Clips rated as rejects (-1 stars) are never used.
GET  /api/keywords                        {"keywords": [{"name", "clips"}]}: keywords on pooled clips
                                           one job per variant; every video's A runs before any B, and one variant
                                           of a video at a time. Claimed edit jobs carry their clips (with a drone
                                           flag; a proxy whose original is there too is left out, proxies.py),
                                           "earlier": the moments finished variants used, and "recent": the
                                           moments the last few other videos used (CAMPMEMORIES_COOLDOWN_VIDEOS).
GET  /api/settings                        {"drone_default", "end_card_default", "fade_default", "ntfy", "licence_key"}
POST /api/settings                        {"drone_default": {"unit", "value"} or null,
                                           "fade_default": {"in", "out"} (seconds), "ntfy": {server, topic, events},
                                           "licence_key": "CI1-..." or ""}
POST /api/notify/test                     send a test alert to the ntfy topic now
GET  /api/cloud                           Claude (cloud AI): {"has_key", "key_hint", "cap_usd", "month", "spent_usd",
                                           "left_usd", "estimate": {"read_usd", "plan_usd", "measured"}}; never the key
POST /api/cloud                           {"key": "sk-ant-..." or "" (removes it), "cap_usd": 0-1000 a month}
POST /api/cloud/usage                     a Mac reports one Claude call: {"job", "worker", "what", "model", "usd",
                                           "input_tokens", "output_tokens", "cache_read", "cache_write"}
                                          A claimed edit that asked for Claude carries "cloud": {"key", "left_usd"}
                                          or, when there's no key or the month's cap is reached, "cloud_off": why.
GET  /download/<job>/<n>/<until>/<sig>/<name>.mp4   a finished edit's MP4 from the edits share (CAMPMEMORIES_EDITS);
                                          no token: the link is signed and expires (the Videos page's Save MP4)
GET  /api/music                          the music library (music.py) -> {"tracks": [{"id", "name", "bytes"}]}
PUT  /api/music?name=song.mp3             add a track, raw bytes (up to 300 MB) -> {"id", "name", "existing"}
GET  /api/music/<id>                      the track, for the Mac (id = its path in the library, URL-encoded)
GET  /api/endcards                       the end card library (endcards.py) -> {"cards": [{"id", "name", "alpha",
                                           "duration", "width", "height", "sound", "vertical"}], "default": id or null}
PUT  /api/endcards?name=logo.mov          add a card, raw bytes (up to 2 GB); &vertical_for=<id> adds it as that card's
                                           version for vertical videos
GET  /api/endcards/<id>                   the card, for the Mac
GET  /api/problems                        files that couldn't be read
POST /api/scan                            scan now instead of waiting for the timer
POST /api/wake                            send Wake-on-LAN to every Mac now (CAMPMEMORIES_MAC_ADDRESS, comma-separated)

The view-only port (CAMPMEMORIES_VIEW_PORT, off unless set) serves only /, /mesh, /live, /health, /api/live, the icons and the manifest, with no
token, and listens on 127.0.0.1 unless CAMPMEMORIES_VIEW_HOST says otherwise. It is for a Cloudflare tunnel on the
same NAS, published behind Cloudflare Access. Never publish it without Access in front.
"""

from __future__ import annotations

import hmac
import json
import secrets
import logging
import math
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import API_VERSION, __version__, code_id, endcards, matching, music as library_music, notify, proxies
from .library import LibraryError
from .live import ONLINE_S, job_title, live_view, plain_reason
from .store import JOB_STATES, SPEED_KINDS, now

log = logging.getLogger("campmemories.api")
MAX_BODY = 256 * 1024 * 1024
MAX_PROXY = 16 * 1024 ** 3
STATUS_PAGE = (Path(__file__).parent / "static" / "index.html").read_bytes()
LIVE_PAGE = (Path(__file__).parent / "static" / "live.html").read_bytes()
MESH_PAGE = (Path(__file__).parent / "static" / "mesh.html").read_bytes()
# The logo's icons (static/brand/, kept out of the public repo; none in a build without them) and the web app
# manifest, so "Add to Home Screen" on an iPhone or iPad gets the icon and opens the mesh view full screen.
BRAND = {f"/{p.name}": p.read_bytes() for p in sorted((Path(__file__).parent / "static" / "brand").glob("*.png"))}
MANIFEST = json.dumps({
    "name": "CampMemories.ai", "short_name": "CampMemories", "start_url": "/mesh", "scope": "/",
    "display": "standalone", "background_color": "#04060b", "theme_color": "#04060b",
    "icons": [{"src": f"/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (192, 512)
              if f"/icon-{n}.png" in BRAND],
}).encode()
MAX_SPEEDTEST = 64 * 1024 * 1024
MAX_REPORT = 32 * 1024
FP = r"([0-9a-f]{24})"
PROXY_ROUTE = re.compile(rf"/api/clips/{FP}/proxy")
MUSIC_EXT = library_music.EXT
DOWNLOAD_HOURS = 6
DOWNLOAD_ROUTE = re.compile(r"/download/(\d+)/(\d+)/(\d+)/([0-9a-f]{32})/[^/]+")
MUSIC_ROUTE = re.compile(r"/api/music/(.+)")
POSTER_ROUTE = re.compile(r"/api/videos/(\d+)/poster\.jpg")
FADES = (0, 0.5, 1, 2)   # seconds, as the page offers them
CARD_ROUTE = re.compile(r"/api/endcards/(.+)")
MAX_MUSIC = 300 * 1024 * 1024
MAX_CARD = 2 * 1024 ** 3
VARIANTS = "ABCDE"
CAMP_SOUND = ("duck", "low", "mute")
SHAPES = ("horizontal", "vertical")
CLOUD_CAP = 25.0          # dollars a month for Claude (cloud AI), until the admin sets another (Settings → Cloud AI)
CLOUD_MIN_LEFT = 0.75     # no Claude for a video with less than this left (cloud.MIN_LEFT_USD on the Mac)
# What a call costs until enough real ones have been made to average (Opus 5.5, text only)
CLOUD_GUESS = {"read the Prompt": 0.06, "plan the cut": 0.20}
INTERPRETERS = ("simple", "model")  # how the Mac reads a video's Prompt: phrases only, or the language model
TAG = re.compile(r"#([^\s,;.!?#]+)")
PHRASES = re.compile(r"[,;.\n!?]+|\bthen\b")
ONLY = re.compile(r"^(?:(?:and|also|plus)\s+)*only\s+(.+)$")


def tag_key(tag: str) -> str:
    """One spelling for a keyword: "#Color War", "color-war" and "color_war" are all "color-war".
    The Mac's brief.tag_key uses the same rule."""
    return re.sub(r"[\s_-]+", "-", tag.strip().lstrip("#").casefold()).strip("-")


def only_tags(prompt: str) -> list[str]:
    """The tags of every "only #tag" phrase in a Prompt (the hard filter); the Mac's interpreter reads the same."""
    out: list[str] = []
    for part in PHRASES.split(prompt.lower()):
        m = ONLY.match(part.strip(" -–—:'\""))
        for t in TAG.findall(m.group(1)) if m else []:
            if tag_key(t) and tag_key(t) not in out:
                out.append(tag_key(t))
    return out
DRONE_DEFAULT = {"unit": "pct", "value": 20.0}  # until someone saves their own default


# Random bytes, so nothing along the way can compress the speed test and flatter the result.
_NOISE = os.urandom(1 << 20)


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class App:
    """Routes, kept apart from the HTTP plumbing so tests can call them directly."""

    def __init__(self, store, settings, scanner_trigger: Callable[[], None], status_extra: Callable[[], dict],
                 waker: Callable[[], None] | None, library=None):
        self.store, self.settings, self.library = store, settings, library
        self.trigger_scan, self.status_extra, self.waker = scanner_trigger, status_extra, waker
        self.started = now()
        self.code = code_id()
        try:  # once: old random-named uploads get their song names back
            library_music.tidy(self._music_dir(), store.music_names())
        except OSError as e:
            log.warning("couldn't tidy the music folder: %s", e)
        self.routes: list[tuple[str, re.Pattern, Callable]] = [
            ("GET", re.compile(r"/api/status"), self.status),
            ("GET", re.compile(r"/api/clips"), self.list_clips),
            ("GET", re.compile(rf"/api/clips/{FP}"), self.get_clip),
            ("GET", re.compile(rf"/api/clips/{FP}/results/([\w.-]+)"), self.get_result),
            ("PUT", re.compile(rf"/api/clips/{FP}/results/([\w.-]+)"), self.put_result),
            ("GET", re.compile(r"/api/browse"), self.browse),
            ("GET", re.compile(r"/api/pool"), self.pool),
            ("POST", re.compile(r"/api/pool"), self.pool_add),
            ("POST", re.compile(r"/api/pool/remove"), self.pool_remove),
            ("GET", re.compile(r"/api/jobs"), self.list_jobs),
            ("POST", re.compile(r"/api/jobs"), self.add_job),
            ("POST", re.compile(r"/api/jobs/claim"), self.claim),
            ("POST", re.compile(r"/api/jobs/(\d+)/heartbeat"), self.heartbeat),
            ("POST", re.compile(r"/api/jobs/(\d+)/complete"), self.complete),
            ("POST", re.compile(r"/api/jobs/(\d+)/fail"), self.fail),
            ("POST", re.compile(r"/api/jobs/(\d+)/retry"), self.retry),
            ("POST", re.compile(r"/api/jobs/(\d+)/dismiss"), self.dismiss),
            ("POST", re.compile(r"/api/jobs/(\d+)/handon"), self.hand_on),
            ("POST", re.compile(r"/api/jobs/(\d+)/cancel"), self.cancel),
            ("GET", re.compile(r"/api/edits"), self.edits),
            ("POST", re.compile(r"/api/edits"), self.add_edit),
            ("GET", re.compile(r"/api/problems"), self.problems),
            ("POST", re.compile(r"/api/scan"), self.scan),
            ("POST", re.compile(r"/api/wake"), self.wake),
            ("GET", re.compile(r"/api/live"), self.live),
            ("GET", re.compile(r"/api/settings"), self.settings_get),
            ("GET", re.compile(r"/api/music"), self.music_list),
            ("GET", re.compile(r"/api/endcards"), self.card_list),
            ("GET", re.compile(r"/api/keywords"), self.keywords),
            ("POST", re.compile(r"/api/settings"), self.settings_set),
            ("POST", re.compile(r"/api/notify/test"), self.notify_test),
            ("GET", re.compile(r"/api/cloud"), self.cloud_get),
            ("POST", re.compile(r"/api/cloud"), self.cloud_set),
            ("POST", re.compile(r"/api/cloud/usage"), self.cloud_usage),
            ("POST", re.compile(r"/api/workers/report"), self.report),
            ("POST", re.compile(r"/api/workers/forget"), self.forget_worker),
            ("POST", re.compile(r"/api/workers/label"), self.label_worker),
            ("POST", re.compile(r"/api/workers/pause"), self.pause_worker),
            ("POST", re.compile(r"/api/workers/stop"), self.stop_worker),
        ]

    def handle(self, method: str, path: str, query: dict, body: dict | None):
        for m, pattern, fn in self.routes:
            match = pattern.fullmatch(path)
            if match and m == method:
                try:
                    return fn(*match.groups(), query=query, body=body or {})
                except LibraryError as e:
                    raise ApiError(e.status, str(e)) from None
        if any(p.fullmatch(path) for _, p, _ in self.routes):
            raise ApiError(405, "method not allowed")
        raise ApiError(404, "not found")

    # --- routes ----------------------------------------------------------------------

    def status(self, query, body):
        self._sweep()
        return {"version": __version__, "api": API_VERSION, "code": self.code, "catalog": self.store.counts(),
                "folders": [str(p) for p in self.settings.roots()], "workers": self._workers(),
                **self.status_extra()}

    def _workers(self) -> list[dict]:
        """Each Mac that has reported in, and what work it takes, for the server page."""
        t = now()
        out = []
        labels, paused = self.store.labels(), self.store.paused()
        for w in self.store.workers():
            r = w["report"]
            caps = r.get("caps") or {}
            out.append({"name": w["name"], "label": labels.get(w["name"]), "last_seen": w["last_seen"], "status": r.get("status"),
                        "paused": w["name"] in paused,
                        "online": t - w["last_seen"] <= ONLINE_S and r.get("status") != "stopped",
                        "machine": caps.get("machine") or {},
                        "build": r.get("build"), "server_code": r.get("server_code"), "models": r.get("models") or [],
                        "takes": matching.takes(caps, self.settings.index_needs)})
        return out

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

    def put_proxy(self, fp, src, length):
        try:
            return self.library.put_proxy(fp, src, length, now())
        except LibraryError as e:
            raise ApiError(e.status, str(e)) from None

    def browse(self, query, body):
        return self.library.browse(query.get("root"), query.get("path"), pooled_only=query.get("pooled") == "1")

    def pool(self, query, body):
        return {"pool": self.store.pool_entries()}

    def _pool_args(self, body):
        root, paths = body.get("root"), body.get("paths")
        if not isinstance(root, str) or not isinstance(paths, list) or not all(isinstance(x, str) for x in paths):
            raise ApiError(400, "body needs root and a list of paths")
        return root, paths

    def pool_add(self, query, body):
        return self.library.add_to_pool(*self._pool_args(body), now())

    def pool_remove(self, query, body):
        return self.library.remove_from_pool(*self._pool_args(body), now())

    def add_job(self, query, body):
        params = body.get("params") or {}
        if not isinstance(params, dict):
            raise ApiError(400, "params must be an object")
        return {"id": self.store.add_job(str(body.get("kind", "")), body.get("fp"), params, now())}

    def list_jobs(self, query, body):
        state = query.get("state")
        if state and state not in JOB_STATES:
            raise ApiError(400, f"state must be one of {', '.join(JOB_STATES)}")
        jobs = self.store.jobs(state)
        for j in jobs:  # which file a clip's job is about, which video an edit is, and why it failed, for the page
            if j.get("fp"):
                j["paths"] = self.store.paths_for(j["fp"])[:3]
            j["title"] = job_title(j)
            if j["state"] in ("review", "dismissed"):
                j["reason"] = plain_reason(j["error"])
        return {"jobs": jobs}

    def _worker(self, body) -> str:
        w = str(body.get("worker", "")).strip()
        if not w:
            raise ApiError(400, "body needs worker")
        return w[:100]

    def claim(self, query, body):
        caps = body.get("caps")
        need = self.settings.index_needs

        def can_do(kind, params):
            return matching.can_do(caps, kind, params, need)

        me = self._worker(body)
        self._sweep()
        if me in self.store.paused():          # paused from the mesh view: nothing until it's resumed
            return {"job": None, "lease_s": self.settings.lease_s, "paused": True}

        def others_can(row) -> bool:
            """Whether a connected Mac other than this one, and not one the job stalled on, could take it."""
            skip = set(json.loads(row["skip"] or "[]"))
            return any(w["name"] != me and w["name"] not in skip and w["online"]
                       and matching.can_do(w["caps"], row["kind"], row["params"], need) for w in self._macs())

        job = self.store.claim(me, self.settings.lease_s, now(), body.get("kinds"),
                               can_do if matching.has(caps) is not None else None, others_can)
        if job is not None:
            job["clip"] = self.store.clip(job["fp"]) if job["fp"] else None
            job["params"] = json.loads(job["params"]) if job.get("params") else {}
            # Pooled copies first: those are the ones someone chose, and where .cc-index gets written.
            if job["clip"]:
                pooled = self.store.pooled_paths(job["fp"])
                job["paths"] = pooled + [p for p in job["clip"]["paths"] if p not in pooled]
            if job["kind"] == "edit":
                found = self.store.indexed_clips_under(job["params"].get("sources") or [])
                # A proxy and its original are the same footage: use the original only (proxies.py)
                left_out = proxies.proxy_pairs(self.store.clip_facts(list(found)))
                for fp in left_out:
                    found.pop(fp, None)
                job["proxies_left_out"] = len(left_out)
                drones = self.store.drone_fps(list(found))
                tags = self.store.tags_for(list(found))
                wanted = {tag_key(k) for k in job["params"].get("keywords") or []}
                job["clips"] = []
                for fp, paths in found.items():
                    t = tags.get(fp, {"keywords": [], "stars": None})
                    if t["stars"] == -1:  # marked as a reject in Media Sherpa or Premiere
                        continue
                    if wanted and not wanted & {tag_key(k) for k in t["keywords"]}:
                        continue
                    job["clips"].append({"fp": fp, "paths": paths, "drone": fp in drones, **t})
                if job["params"].get("interpreter") == "model" or job["params"].get("cloud"):
                    job["keyword_counts"] = self.store.keyword_counts()  # the language model reads the keyword list
                if job["params"].get("cloud"):
                    self._cloud_for(job)
                # What the finished variants of this video used, whichever Mac made them
                job["earlier"] = self.store.earlier_variants({**job, "params": json.dumps(job["params"])})
                # What the last few other videos used: the Mac lowers those moments so videos don't repeat
                job["recent"] = self.store.recent_uses(job["params"].get("group"), self.settings.cooldown_videos)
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
        progress = body.get("progress")
        progress = str(progress)[:200] if progress is not None else None
        self._sweep()
        self._job_call(lambda: self.store.heartbeat(int(job_id), w, self.settings.lease_s, now(), progress), job_id)
        return {"ok": True}

    def _sweep(self) -> None:
        """Give stalled jobs to another Mac (see Store.release_stalled)."""
        for r in self.store.release_stalled(now(), self.settings.stall_s):
            log.warning("job %s: no progress on %s for %.0f min; %s", r["id"], r["worker"], self.settings.stall_s / 60,
                        "queued for another Mac" if r["state"] == "queued" else "held for review")

    def hand_on(self, job_id, query, body):
        self._job_call(lambda: self.store.hand_on(int(job_id), now()), job_id)
        return {"ok": True}

    def _macs(self) -> list[dict]:
        t, paused = now(), self.store.paused()
        return [{"name": w["name"], "caps": w["report"].get("caps"),
                 "online": t - w["last_seen"] <= ONLINE_S and w["report"].get("status") != "stopped"
                           and w["name"] not in paused}
                for w in self.store.workers()]

    def complete(self, job_id, query, body):
        w = self._worker(body)
        results = body.get("results") or {}
        if not isinstance(results, dict) or not all(isinstance(v, dict) for v in results.values()):
            raise ApiError(400, "results must be {layer: {version, data}}")
        self._job_call(lambda: self.store.complete(int(job_id), w, results, now()), job_id)
        job = self.store.job(int(job_id))
        written = self.library.write_sidecars(job["fp"], now()) if self.library and job and job["fp"] else 0
        return {"ok": True, "sidecars_written": written}

    def fail(self, job_id, query, body):
        w = self._worker(body)
        state = self._job_call(lambda: self.store.fail(int(job_id), w, str(body.get("error", "")),
                                                       self.settings.max_attempts, now()), job_id)
        return {"state": state}

    def retry(self, job_id, query, body):
        self._job_call(lambda: self.store.retry(int(job_id), now()), job_id)

    def dismiss(self, job_id, query, body):
        self._job_call(lambda: self.store.dismiss(int(job_id), now()), job_id)
        return {"ok": True}

    def cancel(self, job_id, query, body):
        self._job_call(lambda: self.store.cancel(int(job_id)), job_id)
        return {"ok": True}

    # --- edits -------------------------------------------------------------------------

    def keywords(self, query, body):
        return {"keywords": self.store.keyword_counts()}

    @staticmethod
    def _drone_max(v):
        """{"unit": "pct" | "min", "value": n}, or None for no limit."""
        if v in (None, "", {}):
            return None
        try:
            unit, value = v["unit"], float(v["value"])
        except (TypeError, KeyError, ValueError):
            raise ApiError(400, 'drone_max is {"unit": "pct" or "min", "value": number}') from None
        if unit not in ("pct", "min") or value < 0 or (unit == "pct" and value > 100) or (unit == "min" and value > 30):
            raise ApiError(400, "drone_max: 0 to 100 %, or 0 to 30 minutes")
        return {"unit": unit, "value": value}

    @staticmethod
    def _fade(v) -> float:
        """Seconds from or to black: one of FADES."""
        try:
            s = float(v or 0)
        except (TypeError, ValueError):
            s = None
        if s not in FADES:
            raise ApiError(400, "a fade is 0 (none), 0.5, 1 or 2 seconds")
        return s

    def _fade_default(self) -> dict:
        return self.store.get_meta("fade_default", None) or {"in": 0.0, "out": 0.0}

    def settings_get(self, query, body):
        return {"drone_default": self.store.get_meta("drone_default", DRONE_DEFAULT),
                "end_card_default": self._card_default(),
                "fade_default": self._fade_default(),
                "ntfy": notify.settings_of(self.store),
                # Kept here for every Mac; each Mac's app checks it (an Ed25519 signature) itself
                "licence_key": self.store.get_meta("licence_key", None)}

    def settings_set(self, query, body):
        if "end_card_default" in body:
            card = self._card(body["end_card_default"])
            self.store.set_meta("end_card_default", card["id"] if card else None)
        if "fade_default" in body:
            f = body["fade_default"] or {}
            if not isinstance(f, dict):
                raise ApiError(400, 'fade_default is {"in": seconds, "out": seconds}')
            self.store.set_meta("fade_default", {"in": self._fade(f.get("in")), "out": self._fade(f.get("out"))})
        if "drone_default" in body:
            self.store.set_meta("drone_default", self._drone_max(body["drone_default"]))
        if "ntfy" in body:
            if not isinstance(body["ntfy"], dict):
                raise ApiError(400, "ntfy is {server, topic, events}")
            try:
                self.store.set_meta("ntfy", notify.clean(body["ntfy"], notify.settings_of(self.store)))
            except ValueError as e:
                raise ApiError(400, str(e)) from None
        if "licence_key" in body:
            key = "".join(str(body["licence_key"] or "").split())
            if len(key) > 2000:
                raise ApiError(400, "that licence key is too long")
            self.store.set_meta("licence_key", key or None)
        return self.settings_get(query, {})

    # --- Claude (cloud AI): the user's own API key, kept here for every Mac, and a monthly cap ------------------

    def _cloud_state(self) -> dict:
        key = self.store.get_meta("cloud_key", None)
        cap = float(self.store.get_meta("cloud_cap", CLOUD_CAP))
        month = self.store.month()
        spent = self.store.cloud_spent(month)
        est, measured = {}, True
        for what, guess in CLOUD_GUESS.items():
            avg, n = self.store.cloud_average(what)
            est[what] = round(avg, 4) if n >= 3 else guess
            measured = measured and n >= 3
        return {"has_key": bool(key), "key_hint": ("…" + key[-4:]) if key else None, "cap_usd": cap,
                "month": month, "spent_usd": round(spent, 2), "left_usd": round(max(0.0, cap - spent), 2),
                "estimate": {"read_usd": est["read the Prompt"], "plan_usd": est["plan the cut"],
                             "measured": measured}}

    def cloud_get(self, query, body):
        return self._cloud_state()

    def cloud_set(self, query, body):
        if "key" in body:
            key = "".join(str(body["key"] or "").split())
            if key and (not key.startswith("sk-ant-") or len(key) > 400):
                raise ApiError(400, "That doesn't look like an Anthropic API key (they start with sk-ant-).")
            self.store.set_meta("cloud_key", key or None)
        if "cap_usd" in body:
            try:
                cap = float(body["cap_usd"])
            except (TypeError, ValueError):
                raise ApiError(400, "cap_usd is dollars a month") from None
            if not 0 <= cap <= 1000:
                raise ApiError(400, "the monthly cap is 0 to 1000 dollars")
            self.store.set_meta("cloud_cap", round(cap, 2))
        return self._cloud_state()

    def cloud_usage(self, query, body):
        try:
            usd = float(body["usd"])
            job = int(body["job"]) if body.get("job") is not None else None
            tokens = {k: int(body.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_read", "cache_write")}
        except (KeyError, TypeError, ValueError):
            raise ApiError(400, "usage is {job, worker, what, model, usd, input_tokens, output_tokens, ...}") from None
        if not 0 <= usd < 100:
            raise ApiError(400, "usd must be 0 to 100")
        self.store.add_cloud_usage(job, str(body.get("worker") or "")[:100], str(body.get("what") or "")[:60],
                                   str(body.get("model") or "")[:80], usd, tokens, now())
        return {"spent_usd": round(self.store.cloud_spent(self.store.month()), 2)}

    def _cloud_for(self, job: dict) -> None:
        """An edit that asked for Claude gets the key and what's left this month, or the reason it can't."""
        key = self.store.get_meta("cloud_key", None)
        st = self._cloud_state()
        if not key:
            job["cloud_off"] = "no Anthropic API key is set (Settings → Cloud AI on a Mac)"
        elif st["left_usd"] < CLOUD_MIN_LEFT:
            job["cloud_off"] = (f"this month's ${st['cap_usd']:.2f} cloud AI cap is reached "
                                f"(${st['spent_usd']:.2f} spent)")
        else:
            job["cloud"] = {"key": key, "left_usd": st["left_usd"]}

    def notify_test(self, query, body):
        """Settings window → Send a test: sends one alert now and says if it went."""
        cfg = notify.settings_of(self.store)
        if not cfg["topic"]:
            raise ApiError(400, "Set a topic first.")
        try:
            notify.send(cfg, "CampMemories.ai test", "Alerts from your NAS reach this phone.", tags="tada")
        except Exception as e:  # noqa: BLE001
            raise ApiError(502, f"ntfy didn't take it: {e}") from None
        return {"ok": True}

    def add_edit(self, query, body):
        """One video for tonight: one edit job per variant. Variant A of every video runs before any B."""
        title = str(body.get("title") or "").strip()
        if not title:
            raise ApiError(400, "an edit needs a title")
        try:
            length = float(body.get("length") or 60)
            variants = int(body.get("variants") or 1)
        except (TypeError, ValueError):
            raise ApiError(400, "length and variants must be numbers") from None
        if not 5 <= length <= 1800:
            raise ApiError(400, "length must be 5 to 1800 seconds")
        if not 1 <= variants <= len(VARIANTS):
            raise ApiError(400, f"variants must be 1 to {len(VARIANTS)}")
        shares = {p.name for p in self.settings.roots()}
        sources = []
        for src in body.get("sources") or []:
            if not isinstance(src, dict) or src.get("root") not in shares or not isinstance(src.get("path", ""), str):
                raise ApiError(400, f"unknown source {src!r}")
            if ".." in src.get("path", "").split("/"):
                raise ApiError(400, "bad source path")
            sources.append({"root": src["root"], "path": src.get("path", "").strip("/")})
        music = body.get("music") or None
        track = library_music.resolve(self._music_dir(), music) if music is not None else None
        if music is not None and track is None:
            raise ApiError(400, "unknown music track; pick one from the list or upload it")
        if track is not None:  # an old random id becomes the track's name now
            music = track.relative_to(self._music_dir()).as_posix()
        card = self._card(body["end_card"] if "end_card" in body else self._card_default())
        fades = {k: self._fade(body[f"fade_{k}"]) if f"fade_{k}" in body else v
                 for k, v in self._fade_default().items()}
        camp = body.get("camp_sound") or "mute"
        if camp not in CAMP_SOUND:
            raise ApiError(400, f"camp_sound must be one of {', '.join(CAMP_SOUND)}")
        drone = (self._drone_max(body["drone_max"]) if "drone_max" in body
                 else self.store.get_meta("drone_default", DRONE_DEFAULT))
        keywords = body.get("keywords") or []
        if not (isinstance(keywords, list) and len(keywords) <= 20
                and all(isinstance(k, str) and 0 < len(k.strip()) <= 100 for k in keywords)):
            raise ApiError(400, "keywords is a list of up to 20 words or phrases")
        keywords = list(dict.fromkeys([k.strip() for k in keywords] + only_tags(str(body.get("prompt") or "")[:4000])))
        if len(keywords) > 20:
            raise ApiError(400, "only up to 20 tags can limit a video")
        interpreter = body.get("interpreter") or "simple"
        if interpreter not in INTERPRETERS:
            raise ApiError(400, f"interpreter must be one of {', '.join(INTERPRETERS)}")
        edit_for = body.get("edit_for") or "horizontal"
        if edit_for not in SHAPES:
            raise ApiError(400, f"edit_for must be one of {', '.join(SHAPES)}")
        run_on = body.get("run_on") or None
        if run_on is not None and run_on not in {w["name"] for w in self.store.workers()}:
            raise ApiError(400, "run_on must be the name of a Mac that has reported in (or empty for any Mac)")
        group = secrets.token_hex(4)
        shared = {"group": group, "title": title[:120], "description": str(body.get("description") or "")[:4000],
                  "prompt": str(body.get("prompt") or "")[:4000], "length": length, "sources": sources,
                  "variants": variants, "music": music, "music_rev": library_music.rev(track) if track else None, "music_name": str(body.get("music_name") or "")[:200] or (track.name if track else None),
                  "camp_sound": camp, "drone_max": drone, "edit_for": edit_for, "keywords": keywords,
                  "interpreter": interpreter, "run_on": run_on, "cloud": bool(body.get("cloud")),
                  "end_card": card, "fade_in": fades["in"], "fade_out": fades["out"],
                  "export_both": bool(body.get("export_both"))}
        ids = []
        for i in range(variants):
            seed = 0 if i == 0 else secrets.randbelow(2 ** 31)
            ids.append(self.store.add_job("edit", None, {**shared, "variant": VARIANTS[i], "seed": seed}, now(),
                                          priority=10 + i))
        return {"group": group, "jobs": ids}

    def edits(self, query, body):
        groups: dict[str, dict] = {}
        cloud_usd = self.store.cloud_by_job()
        for j in self.store.edit_jobs():
            p = json.loads(j["params"] or "{}")
            g = groups.setdefault(p.get("group") or f"job{j['id']}", {
                "group": p.get("group"), "title": p.get("title"), "description": p.get("description"),
                "prompt": p.get("prompt"), "length": p.get("length"), "sources": p.get("sources") or [],
                "music": self._music_id(p.get("music")), "music_name": p.get("music_name"), "camp_sound": p.get("camp_sound"),
                "drone_max": p.get("drone_max"),
                "edit_for": p.get("edit_for") or "horizontal", "export_both": bool(p.get("export_both")),
                "keywords": p.get("keywords") or [], "interpreter": p.get("interpreter") or "simple",
                "run_on": p.get("run_on"), "cloud": bool(p.get("cloud")),
                "end_card": p.get("end_card"),
                "fade_in": p.get("fade_in") or 0, "fade_out": p.get("fade_out") or 0,
                "created": j["created"],
                "variants": []})
            g["created"] = min(g["created"], j["created"])
            g["variants"].append({"id": j["id"], "variant": p.get("variant"), "seed": p.get("seed"), "state": j["state"],
                                  "worker": j["worker"], "updated": j["updated"], "error": j["error"],
                                  "reason": plain_reason(j["error"]) if j["state"] == "review" else None,
                                  "output": json.loads(j["output"]) if j.get("output") else None,
                                  **({"cloud_usd": round(cloud_usd[j["id"]], 3)} if j["id"] in cloud_usd else {})})
            if j["state"] == "done":
                g["variants"][-1]["downloads"] = self._download_links(j)
        out = sorted(groups.values(), key=lambda g: -g["created"])
        for g in out:
            g["variants"].sort(key=lambda v: v["variant"] or "")
        return {"edits": out, "downloads": self.settings.edits is not None}

    # --- Save MP4: a finished edit's MP4, straight from the edits share --------------------------------
    # A plain link can't carry the page's token, so each link is signed with a key kept in the catalog and
    # expires after DOWNLOAD_HOURS (rounded up to the hour, so the page's links don't change every refresh).

    def _download_key(self) -> bytes:
        key = self.store.get_meta("download_key")
        if not key:
            key = secrets.token_hex(32)
            self.store.set_meta("download_key", key)
        return bytes.fromhex(key)

    def _sign(self, job: int, n: int, until: int) -> str:
        return hmac.new(self._download_key(), f"{job}:{n}:{until}".encode(), "sha256").hexdigest()[:32]

    def _edit_mp4s(self, job: dict) -> list[Path]:
        """The MP4s a finished edit saved, as found on the edits share now."""
        root = self.settings.edits
        data = ((json.loads(job["output"] or "{}").get("edit") or {}).get("data") or {}) if job.get("output") else {}
        if root is None or not data.get("folder"):
            return []
        out = []
        for name in data.get("files") or []:
            if not str(name).lower().endswith(".mp4"):
                continue
            f = root / data["folder"] / name
            try:
                if f.is_file() and f.resolve().is_relative_to(root.resolve()):
                    out.append(f)
            except OSError:
                continue
        return out

    def _download_links(self, job: dict) -> list[dict]:
        until = (int(now()) // 3600 + DOWNLOAD_HOURS + 1) * 3600
        return [{"name": f.name, "bytes": f.stat().st_size,
                 "url": f"/download/{job['id']}/{n}/{until}/{self._sign(job['id'], n, until)}/{quote(f.name)}"}
                for n, f in enumerate(self._edit_mp4s(job))]

    def download_file(self, job_id: int, n: int, until: int, sig: str) -> Path | None:
        """The file a Save MP4 link names, if its signature is right and it hasn't expired."""
        if until < now() or not hmac.compare_digest(sig, self._sign(job_id, n, until)):
            return None
        job = self.store.get_job(job_id)
        if not job or job.get("kind") != "edit" or job.get("state") != "done":
            return None
        files = self._edit_mp4s(job)
        return files[n] if 0 <= n < len(files) else None

    def _music_dir(self) -> Path:
        return self.settings.data / "music"

    def _music_id(self, track_id):
        """A track's id as the library names it now (an old random id becomes its song's name)."""
        f = library_music.resolve(self._music_dir(), track_id) if track_id else None
        return f.relative_to(self._music_dir()).as_posix() if f else track_id

    def music_list(self, query, body):
        return {"tracks": library_music.tracks(self._music_dir())}

    def put_music(self, name: str, src, length: int) -> dict:
        try:
            return library_music.save(self._music_dir(), name, src, length)
        except ValueError as e:
            raise ApiError(400, str(e)) from None
        except EOFError as e:
            raise ApiError(400, str(e)) from None

    # --- end cards: a clip or still laid over the end of a video ----------------------------------------------

    def _cards_dir(self) -> Path:
        return self.settings.data / "endcards"

    def _card_default(self) -> str | None:
        """The card new videos start with, or None (also when its file is gone)."""
        card_id = self.store.get_meta("end_card_default", None)
        return card_id if endcards.resolve(self._cards_dir(), card_id) else None

    def _card(self, card_id) -> dict | None:
        """What an edit job carries about its card: {"id", "rev", "name", "vertical": {"id", "rev"} or None}."""
        if not card_id:
            return None
        d = self._cards_dir()
        f = endcards.resolve(d, card_id)
        if f is None:
            raise ApiError(400, "unknown end card; pick one from the list or upload it")
        if "error" in endcards.facts(f):
            raise ApiError(400, "that end card can't be read; pick another or upload it again")
        v = endcards.vertical_of(d, f)
        ref = lambda p: {"id": p.relative_to(d).as_posix(), "rev": library_music.rev(p)}
        return {**ref(f), "name": f.stem, "vertical": ref(v) if v else None}

    def card_list(self, query, body):
        return {"cards": endcards.cards(self._cards_dir()), "default": self._card_default()}

    def put_card(self, name: str, src, length: int, vertical_for: str | None = None) -> dict:
        d = self._cards_dir()
        base = None
        if vertical_for:
            base = endcards.resolve(d, vertical_for)
            if base is None:
                raise ApiError(400, "that card isn't in the library any more")
        try:
            return endcards.save(d, name, src, length, base)
        except (ValueError, EOFError) as e:
            raise ApiError(400, str(e)) from None

    def problems(self, query, body):
        return {"problems": self.store.problems()}

    def scan(self, query, body):
        self.trigger_scan()
        return {"ok": True}

    def live(self, query, body):
        self._sweep()
        return live_view(self.store, self.settings, self.status_extra(), self.started, now())

    def report(self, query, body):
        """A Mac checking in: what it is doing, its own state, and new measurements of the link."""
        w = self._worker(body)
        keep = {k: body.get(k) for k in ("status", "job", "mac", "link", "version", "caps") if body.get(k) is not None}
        for k, n in (("build", 120), ("server_code", 16)):   # which build the Mac runs, and the server code it expects
            if isinstance(body.get(k), str):
                keep[k] = body[k][:n]
        if isinstance(body.get("models"), list):              # its AI models, and whether each is downloaded
            keep["models"] = [{"role": str(m.get("role", ""))[:40], "model": str(m.get("model", ""))[:120],
                               "downloaded": bool(m.get("downloaded"))}
                              for m in body["models"][:8] if isinstance(m, dict)]
        if len(json.dumps(keep)) > MAX_REPORT:
            raise ApiError(413, "report too large")
        samples = []
        for x in body.get("samples") or []:
            if not isinstance(x, dict) or x.get("kind") not in SPEED_KINDS:
                continue
            try:
                v = float(x.get("value"))
            except (TypeError, ValueError):
                continue
            if math.isfinite(v) and 0 <= v < 1e6:
                samples.append((x["kind"], round(v, 2)))
        self.store.report_worker(w, keep, samples[:50], now())
        return {"ok": True}

    def forget_worker(self, query, body):
        if not self.store.forget_worker(self._worker(body)):
            raise ApiError(404, "no Mac by that name")
        return {"ok": True}

    def label_worker(self, query, body):
        """Rename a Mac on the pages. Its computer name stays its identity for jobs and Run on."""
        name = self._worker(body)
        label = " ".join(str(body.get("label") or "").split())
        if len(label) > 40:
            raise ApiError(400, "a label is at most 40 characters")
        if label == name:
            label = ""
        self.store.set_label(name, label, now())
        return {"ok": True, "label": label or None}

    def pause_worker(self, query, body):
        """The mesh view's Pause and Resume for a Mac."""
        name, paused = self._worker(body), body.get("paused")
        if not isinstance(paused, bool):
            raise ApiError(400, "paused must be true or false")
        self.store.set_paused(name, paused, now(), self.settings.lease_s)
        return {"ok": True, "paused": paused}

    def stop_worker(self, query, body):
        """Stop and return to queue: the Mac is paused and the job it was on goes back for any Mac."""
        return {"ok": True, "paused": True, "returned": self.store.stop_worker(self._worker(body), now())}

    def wake(self, query, body):
        if self.waker is None:
            raise ApiError(400, "set CAMPMEMORIES_MAC_ADDRESS to use Wake-on-LAN")
        self.waker()
        return {"ok": True}


def make_server(app: App, token: str, host: str = "0.0.0.0", port: int = 8750,
                view_only: bool = False) -> ThreadingHTTPServer:
    """The API server. With view_only, a second server that answers only the live page and its data,
    with no token: for a tunnel behind Cloudflare Access."""

    class Handler(BaseHTTPRequestHandler):
        server_version = f"CampMemoriesServer/{__version__}"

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

        def _send_path(self, f: Path, kind: str, name: str) -> None:
            """A file from disk, streamed, as a download named name."""
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(f.stat().st_size))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name)}")
            self.end_headers()
            try:
                with f.open("rb") as fh:
                    while chunk := fh.read(1 << 20):
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass   # the phone or browser stopped the download

        def _send_file(self, data: bytes, kind: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(data)

        def _do(self, method: str) -> None:
            url = urlparse(self.path)
            if method == "GET" and url.path == "/health":
                return self._send(200, {"ok": True, "version": __version__})
            # Icons and the web app manifest: no token on either port (pictures and names only, no data)
            if method == "GET" and url.path in BRAND:
                return self._send_file(BRAND[url.path], "image/png")
            if method == "GET" and url.path == "/manifest.webmanifest":
                return self._send_file(MANIFEST, "application/manifest+json")
            if view_only:
                self.close_connection = True
                if method != "GET":
                    return self._send(405, {"error": "this port is view-only"})
                if url.path in ("/", "/mesh"):       # the team link opens on the mesh view
                    return self._send_page(MESH_PAGE)
                if url.path == "/live":
                    return self._send_page(LIVE_PAGE)
                if url.path == "/api/live":
                    try:
                        return self._send(200, {**app.live({}, {}), "view_only": True})
                    except Exception:  # noqa: BLE001
                        log.exception("live view failed")
                        return self._send(500, {"error": "internal error"})
                return self._send(404, {"error": "this port only shows the live page"})
            if method == "GET" and url.path in ("/", "/index.html"):
                # The status page holds no data itself; it asks for the token and then reads the API.
                return self._send_page(STATUS_PAGE)
            if method == "GET" and url.path == "/live":
                return self._send_page(LIVE_PAGE)
            if method == "GET" and url.path == "/mesh":
                return self._send_page(MESH_PAGE)
            dl = DOWNLOAD_ROUTE.fullmatch(url.path)
            if dl and method == "GET":   # signed instead of the token: a plain link a phone can open
                f = app.download_file(int(dl.group(1)), int(dl.group(2)), int(dl.group(3)), dl.group(4))
                if f is None:
                    return self._send(404, {"error": "this link has expired or the video isn't there; "
                                                    "open the Videos page again for a fresh one"})
                return self._send_path(f, "video/mp4", f.name)
            given = self.headers.get("Authorization", "")
            if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
                return self._send(401, {"error": "missing or wrong token"})
            if url.path == "/api/speedtest":
                return self._speedtest(method, url)
            if url.path == "/api/music" and method == "PUT":
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    if not 0 < length <= MAX_MUSIC:
                        raise ApiError(400 if not length else 413, "music needs a Content-Length up to 300 MB")
                    name = (parse_qs(url.query).get("name") or [""])[-1]
                    return self._send(200, app.put_music(name, self.rfile, length))
                except ApiError as e:
                    self.close_connection = True
                    return self._send(e.status, {"error": str(e)})
            if url.path == "/api/endcards" and method == "PUT":
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    if not 0 < length <= MAX_CARD:
                        raise ApiError(400 if not length else 413, "an end card needs a Content-Length up to 2 GB")
                    q = parse_qs(url.query)
                    return self._send(200, app.put_card((q.get("name") or [""])[-1], self.rfile, length,
                                                        (q.get("vertical_for") or [None])[-1]))
                except ApiError as e:
                    self.close_connection = True
                    return self._send(e.status, {"error": str(e)})
            poster = POSTER_ROUTE.fullmatch(url.path)
            if poster and method == "GET":
                jpeg = app.store.poster(int(poster.group(1)))
                return self._send_file(jpeg, "image/jpeg") if jpeg else self._send(404, {"error": "no poster"})
            track, card = MUSIC_ROUTE.fullmatch(url.path), CARD_ROUTE.fullmatch(url.path)
            if (track or card) and method == "GET":
                f = (library_music.resolve(app._music_dir(), unquote(track.group(1))) if track
                     else endcards.resolve(app._cards_dir(), unquote(card.group(1))))
                if f is None:
                    return self._send(404, {"error": "no such track" if track else "no such end card"})
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(f.stat().st_size))
                self.end_headers()
                with f.open("rb") as fh:
                    while chunk := fh.read(1 << 20):
                        self.wfile.write(chunk)
                return None
            proxy = PROXY_ROUTE.fullmatch(url.path)
            if method == "PUT" and proxy:
                # A video upload: streamed straight into .cc-index, never held in memory.
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    if not 0 < length <= MAX_PROXY:
                        raise ApiError(400 if not length else 413, "proxy needs a Content-Length up to 16 GB")
                    return self._send(200, app.put_proxy(proxy.group(1), self.rfile, length))
                except ApiError as e:
                    self.close_connection = True
                    return self._send(e.status, {"error": str(e)})
                except Exception:  # noqa: BLE001
                    log.exception("proxy upload for %s failed", proxy.group(1))
                    self.close_connection = True
                    return self._send(500, {"error": "internal error"})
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

        def _speedtest(self, method: str, url) -> None:
            """Raw bytes both ways so the Mac can time the link. Nothing is stored."""
            if method == "GET":
                q = parse_qs(url.query)
                try:
                    n = max(0, min(int((q.get("bytes") or ["8388608"])[-1]), MAX_SPEEDTEST))
                except ValueError:
                    return self._send(400, {"error": "bytes must be a number"})
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(n))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                block = _NOISE
                while n > 0:
                    self.wfile.write(block[:n])
                    n -= len(block)
                return None
            if method == "PUT":
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= MAX_SPEEDTEST:
                    self.close_connection = True
                    return self._send(400 if not length else 413, {"error": "send 1 byte to 64 MB"})
                t0, left = now(), length
                while left > 0:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    left -= len(chunk)
                return self._send(200, {"bytes": length - left, "seconds": round(now() - t0, 3)})
            return self._send(405, {"error": "method not allowed"})

        def do_GET(self):
            self._do("GET")

        def do_POST(self):
            self._do("POST")

        def do_PUT(self):
            self._do("PUT")

    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    return srv
