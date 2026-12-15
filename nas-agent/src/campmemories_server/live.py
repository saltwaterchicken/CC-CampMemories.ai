"""The live status view: one JSON answer with everything the live page shows.

It covers each Mac worker (online, what it is doing, its disk, what work it takes), the link between each Mac
and the NAS (response time and speeds, with a few hours of history), the server itself (uptime, version, disks,
last scan), ingest (pool and indexing), edits, and a list of problems worth a look.

It is read-only and holds no file contents, tokens or settings, so it can be served on the separate
view-only port that a Cloudflare tunnel publishes behind Cloudflare Access.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import __version__, code_id, matching

CODE = code_id()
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


# A failed job's error is a Python or ffmpeg message; the pages lead with one of these plain reasons instead.
REASONS = (
    (("music file couldn't be read", "libsndfile"), "The music file couldn't be read."),
    (("stalled",), "It stopped making progress on every Mac that tried it."),
    (("no space left",), "The Mac ran out of disk space."),
    (("memoryerror", "out of memory", "cannot allocate memory"), "The Mac ran out of memory."),
    (("invalid data found", "moov atom", "error opening input", "could not find codec", "end of file"),
     "The video file couldn't be read: it may be damaged, or wasn't finished copying."),
    (("no such file", "filenotfounderror", "can't find"), "A file it needed couldn't be found."),
    (("timed out", "timeout", "connection", "unreachable"), "The Mac lost its connection to the NAS."),
)


def plain_reason(error: str | None) -> str:
    low = (error or "").lower()
    for keys, text in REASONS:
        if any(k in low for k in keys):
            return text
    return "Something went wrong; the details are below." if low else "No reason was given."


def job_title(j: dict) -> str | None:
    """An edit's name as the pages show it: "Fire (E)"."""
    params = json.loads(j["params"]) if j.get("params") else {}
    t, v = params.get("title"), params.get("variant")
    return f"{t} ({v})" if t and v else t


def review_summary(store) -> str | None:
    """One line for the live page: what failed twice, by name where it's an edit."""
    jobs = store.jobs("review", 1000)
    if not jobs:
        return None
    clips = [j for j in jobs if j["kind"] == "index"]
    edits = [j for j in jobs if j["kind"] == "edit"]
    titles: list[str] = []
    for j in edits:
        t = (json.loads(j["params"]) if j.get("params") else {}).get("title") or "a video"
        if t not in titles:
            titles.append(t)
    parts = []
    if edits:
        parts.append(f"{len(edits)} edit{'s' if len(edits) != 1 else ''} of " + ", ".join(titles[:3])
                     + (f" and {len(titles) - 3} more" if len(titles) > 3 else ""))
    if clips:
        parts.append(f"{len(clips)} clip{'s' if len(clips) != 1 else ''} to index")
    other = len(jobs) - len(edits) - len(clips)
    if other:
        parts.append(f"{other} other job{'s' if other != 1 else ''}")
    return " and ".join(parts) + " failed twice and need a look."


def _job(store, j: dict, reports: dict) -> dict:
    params = json.loads(j["params"]) if j.get("params") else {}
    out = {"id": j["id"], "kind": j["kind"], "state": j["state"], "worker": j["worker"], "updated": j["updated"],
           "created": j["created"], "attempts": j["attempts"], "clip": store.clip_name(j["fp"]),
           "title": job_title(j), "error": (j["error"] or "")[:300] or None,
           "reason": plain_reason(j["error"]) if j["state"] == "review" else None}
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


def activity(status, job) -> str | None:
    """What a Mac's PI is doing, in the few kinds the mesh view draws: proxy, picture, speech, describe, edit,
    or work (some other step). None when idle. Read from the step the worker reports."""
    if not job:
        return None
    stage = str(job.get("stage") or "").lower()
    if status == "exporting":
        return "edit"
    for key, kind in (("speech", "speech"), ("describ", "describe"), ("picture", "picture"), ("proxy", "proxy")):
        if key in stage:
            return kind
    return "work"


def live_view(store, settings, extra: dict, started: float, t: float) -> dict:
    need = getattr(settings, "index_needs", matching.DEFAULT_INDEX_NEEDS)
    workers = store.workers()
    reports = {w["name"]: w["report"] for w in workers}
    labels = store.labels()
    paused, held = store.paused(), store.held_jobs()
    macs = []
    for w in workers:
        r = w["report"]
        online = t - w["last_seen"] <= ONLINE_S and r.get("status") != "stopped"
        # Paused from the mesh view: "holding" says it has a job on hold, which the Mac app freezes the worker on.
        # A frozen worker stops reporting, so a paused Mac with a job counts as connected while its app checks in.
        p = w["name"] in paused
        macs.append({"name": w["name"], "label": labels.get(w["name"]), "online": online,
                     "paused": p, "paused_at": paused.get(w["name"]), "holding": held.get(w["name"]) if p else None,
                     "activity": activity(r.get("status"), r.get("job")) if online and not p else None, "last_seen": w["last_seen"],
                     "ago_s": round(t - w["last_seen"]), "status": r.get("status"), "job": r.get("job"),
                     "mac": r.get("mac") or {}, "link": r.get("link") or {}, "version": r.get("version"),
                     "build": r.get("build"), "server_code": r.get("server_code"), "models": r.get("models") or [],
                     "machine": (r.get("caps") or {}).get("machine") or {},
                     "takes": matching.takes(r.get("caps"), need)})

    # Link history: all Macs together (older pages), and each Mac's own, so two Macs don't make one zigzag line.
    history: dict[str, list] = {k: [] for k in SPEED_KINDS}
    links: dict[str, dict[str, list]] = {}
    for s in store.speeds(t - HISTORY_S):
        history[s["kind"]].append([round(s["at"]), s["value"]])
        links.setdefault(s["worker"], {k: [] for k in SPEED_KINDS})[s["kind"]].append([round(s["at"]), s["value"]])

    counts = store.counts()
    running = [_job(store, j, reports) for j in store.jobs("running")]
    recent = [_job(store, j, reports) for j in store.recent_jobs(("done", "review"), 12)]
    disks = [d for d in [_disk(p.name, p) for p in settings.roots()] + [_disk("app data", settings.data)] if d]
    last_scan = extra.get("last_scan") or {}

    problems = []
    if not macs:
        problems.append({"level": "warn", "text": "No Mac has reported in yet. Start the worker on the Mac."})
    for m in macs:
        if m["paused"]:
            problems.append({"level": "warn", "text": f"{m['label'] or m['name']} is paused" + (
                " with a job on hold." if m["holding"] else ". It takes no jobs until it's resumed.")})
        elif not m["online"]:
            why = (f"stopped its worker {_ago(m['ago_s'])} ago" if m["status"] == "stopped"
                   else f"hasn't reported for {_ago(m['ago_s'])}")
            problems.append({"level": "bad" if counts["jobs"]["queued"] else "warn", "text": f"{m['label'] or m['name']} {why}."})
        elif str(m["status"] or "").startswith("waiting"):
            problems.append({"level": "bad", "text": f"{m['label'] or m['name']} is {m['status']}. Mount the share on the Mac."})
    problems += _unmatched(store, [w["report"].get("caps") for w, m in zip(workers, macs) if m["online"]], need)
    if counts["jobs"]["review"]:
        problems.append({"level": "bad", "text": review_summary(store) or "Some jobs failed twice and need a look.",
                         "link": {"href": "/#needs-a-look", "text": "See why, try again or dismiss"}})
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
        "server": {"version": __version__, "code": CODE, "uptime_s": round(t - started), "started": started, "disks": disks,
                   "last_scan": last_scan.get("at"), "scan_seconds": last_scan.get("seconds"),
                   "nas": extra.get("nas"), "wake": extra.get("wake")},
        "macs": macs,
        "link": history,
        "links": links,
        "ingest": {"clips": counts["clips"], "pool": counts["pool"], "hours": counts["hours"],
                   "queued": store.queued_by_kind().get("index", 0),
                   "running": [j for j in running if j["kind"] == "index"]},
        "edits": {"queued": store.queued_by_kind().get("edit", 0),
                  "running": [j for j in running if j["kind"] == "edit"]},
        "recent": recent,
        "review": counts["jobs"]["review"],     # jobs in Needs a look (the mesh's red ember)
        "videos": _videos(store),
        "problems": problems,
    }


def _unmatched(store, online_caps: list, need) -> list[dict]:
    """Waiting jobs that none of the connected Macs can do, e.g. indexing when only a Mac without Whisper is on.
    Said once per kind of job, with what's missing. Nothing when no Mac is online (that has its own warning)."""
    if not online_caps:
        return []
    short: dict[str, tuple[int, set]] = {}
    for kind, params in store.queued_needs():
        if any(matching.can_do(c, kind, params, need) for c in online_caps):
            continue
        each = [matching.missing(c, kind, params, need) for c in online_caps]
        lack = set.intersection(*each) or set.union(*each)  # what none has; else what each one lacks
        n, prev = short.get(kind, (0, set()))
        short[kind] = (n + 1, prev | lack)
    out = []
    for kind, (n, lack) in short.items():
        what = "indexing job(s)" if kind == "index" else "edit(s)" if kind == "edit" else f"{kind} job(s)"
        out.append({"level": "warn", "text": f"{n} {what} wait for a Mac with {matching.describe(lack)}. "
                                              "None of the connected Macs can take them."})
    return out


def _ago(s: float) -> str:
    s = int(s)
    if s < 120:
        return f"{s} s"
    if s < 7200:
        return f"{s // 60} min"
    if s < 172800:
        return f"{s // 3600} h"
    return f"{s // 86400} days"


def _videos(store) -> dict:
    """The mesh view's Videos: counts, and the latest finished videos (their posters are at
    /api/videos/<id>/poster.jpg, with the token)."""
    v, labels = store.videos(), store.labels()
    v["recent"] = [{"id": r["id"], "title": job_title(r), "at": r["at"], "poster": r["poster"],
                    "mac": labels.get(r["worker"]) or r["worker"]} for r in v["recent"]]
    return v
