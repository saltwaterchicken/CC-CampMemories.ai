"""The live status view: one JSON answer with everything the live page shows.

It covers the Mac worker (online, what it is doing, its disk), the link between the Mac and the NAS
(response time and speeds, with a few hours of history), the server itself (uptime, version, disks,
last scan), ingest (pool and indexing), edits, and a list of problems worth a look.

It is read-only and holds no file contents, tokens or settings, so it can be served on the separate
view-only port that a Cloudflare tunnel publishes behind Cloudflare Access.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import __version__
from .store import SPEED_KINDS

ONLINE_S = 90           # a Mac that reported within this long counts as connected
HISTORY_S = 6 * 3600    # how much link history the page graphs
LOW_DISK = 0.05         # warn when a disk has less than this share free


def _disk(name: str, path: Path) -> dict | None:
    try:
        u = shutil.disk_usage(path)
    except OSError:
        return None
    return {"name": name, "free_gb": round(u.free / 1e9, 1), "total_gb": round(u.total / 1e9, 1),
            "free_share": round(u.free / u.total, 3) if u.total else None}


def _job(store, j: dict, reports: dict) -> dict:
    params = json.loads(j["params"]) if j.get("params") else {}
    out = {"id": j["id"], "kind": j["kind"], "state": j["state"], "worker": j["worker"], "updated": j["updated"],
           "created": j["created"], "attempts": j["attempts"], "clip": store.clip_name(j["fp"]),
           "title": (f"{params['title']} ({params['variant']})" if params.get("title") and params.get("variant")
                     else params.get("title")), "error": (j["error"] or "")[:300] or None}
    if j["kind"] == "edit" and j.get("output"):
        data = (json.loads(j["output"]).get("edit") or {}).get("data") or {}
        out["folder"] = data.get("folder")          # where the export landed, relative to the edits share
        out["same_as"] = data.get("same_as")
        out["length"] = data.get("length")
    rep = reports.get(j["worker"] or "", {})
    cur = rep.get("job") or {}
    if j["state"] == "running" and cur.get("id") == j["id"]:
        out["stage"], out["stage_since"], out["progress"] = cur.get("stage"), cur.get("since"), cur.get("progress")
    return out


def live_view(store, settings, extra: dict, started: float, t: float) -> dict:
    workers = store.workers()
    reports = {w["name"]: w["report"] for w in workers}
    macs = []
    for w in workers:
        r = w["report"]
        online = t - w["last_seen"] <= ONLINE_S and r.get("status") != "stopped"
        macs.append({"name": w["name"], "online": online, "last_seen": w["last_seen"],
                     "ago_s": round(t - w["last_seen"]), "status": r.get("status"), "job": r.get("job"),
                     "mac": r.get("mac") or {}, "link": r.get("link") or {}, "version": r.get("version")})

    history: dict[str, list] = {k: [] for k in SPEED_KINDS}
    for s in store.speeds(t - HISTORY_S):
        history[s["kind"]].append([round(s["at"]), s["value"]])

    counts = store.counts()
    running = [_job(store, j, reports) for j in store.jobs("running")]
    recent = [_job(store, j, reports) for j in store.recent_jobs(("done", "review"), 12)]
    disks = [d for d in [_disk(p.name, p) for p in settings.roots()] + [_disk("app data", settings.data)] if d]
    last_scan = extra.get("last_scan") or {}

    problems = []
    if not macs:
        problems.append({"level": "warn", "text": "No Mac has reported in yet. Start the worker on the Mac."})
    for m in macs:
        if not m["online"]:
            why = (f"stopped its worker {_ago(m['ago_s'])} ago" if m["status"] == "stopped"
                   else f"hasn't reported for {_ago(m['ago_s'])}")
            problems.append({"level": "bad" if counts["jobs"]["queued"] else "warn", "text": f"{m['name']} {why}."})
        elif str(m["status"] or "").startswith("waiting"):
            problems.append({"level": "bad", "text": f"{m['name']} is {m['status']}. Mount the share on the Mac."})
    if counts["jobs"]["review"]:
        problems.append({"level": "bad", "text": f"{counts['jobs']['review']} job(s) failed twice and need a look: try again or dismiss them on the server page."})
    if counts["problems"]:
        problems.append({"level": "warn", "text": f"{counts['problems']} file(s) on the shares couldn't be read."})
    for f in last_scan.get("folders") or []:
        if f.get("skipped_root"):
            problems.append({"level": "bad", "text": f"{f['root']}: {f['skipped_root']}"})
    for d in disks:
        if d["free_share"] is not None and d["free_share"] < LOW_DISK:
            problems.append({"level": "warn", "text": f"{d['name']} has only {d['free_gb']} GB free."})

    return {
        "at": t,
        "server": {"version": __version__, "uptime_s": round(t - started), "started": started, "disks": disks,
                   "last_scan": last_scan.get("at"), "scan_seconds": last_scan.get("seconds"),
                   "nas": extra.get("nas"), "wake": extra.get("wake")},
        "macs": macs,
        "link": history,
        "ingest": {"clips": counts["clips"], "pool": counts["pool"], "hours": counts["hours"],
                   "queued": store.queued_by_kind().get("index", 0),
                   "running": [j for j in running if j["kind"] == "index"]},
        "edits": {"queued": store.queued_by_kind().get("edit", 0),
                  "running": [j for j in running if j["kind"] == "edit"]},
        "recent": recent,
        "problems": problems,
    }


def _ago(s: float) -> str:
    s = int(s)
    if s < 120:
        return f"{s} s"
    if s < 7200:
        return f"{s // 60} min"
    if s < 172800:
        return f"{s // 3600} h"
    return f"{s // 86400} days"
