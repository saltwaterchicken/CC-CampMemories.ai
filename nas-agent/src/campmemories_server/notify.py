"""Phone and Watch alerts through ntfy (https://ntfy.sh), sent by the NAS so one place hears about every Mac.

Off while no topic is set: the NAS then makes no call to the outside world. The settings (server, topic, which
alerts) are kept in the catalog's meta table and set from the Mac app's Settings window (`/api/settings`).

`Notifier.check(live)` runs every 20 s with the same summary the live page reads, compares it with the last one and
sends what changed. The first check after a start only remembers, so a restart never repeats old news.
"""

from __future__ import annotations

import base64
import logging
import threading
import urllib.request

log = logging.getLogger("campmemories.notify")

EVENTS = ("video", "indexed", "review", "mac", "night")
DEFAULT = {"server": "https://ntfy.sh", "topic": "",
           "events": {"video": True, "indexed": True, "review": True, "mac": True, "night": False}}
INDEXED_MIN = 25          # "indexing caught up" only after more than this many clips were waiting
MAX_TOPIC = 64


def settings_of(store) -> dict:
    s = store.get_meta("ntfy", None) or {}
    events = {**DEFAULT["events"], **{k: bool(v) for k, v in (s.get("events") or {}).items() if k in EVENTS}}
    return {"server": s.get("server") or DEFAULT["server"], "topic": s.get("topic") or "", "events": events}


def clean(body: dict, current: dict) -> dict:
    """Checks new ntfy settings from the page; raises ValueError with a plain reason."""
    out = {**current, "events": dict(current["events"])}
    if "server" in body:
        server = str(body["server"] or "").strip().rstrip("/") or DEFAULT["server"]
        if "://" not in server:
            server = "https://" + server
        if not server.startswith(("https://", "http://")) or len(server) > 200 or " " in server:
            raise ValueError("the ntfy server is a web address, like https://ntfy.sh")
        out["server"] = server
    if "topic" in body:
        topic = str(body["topic"] or "").strip()
        if len(topic) > MAX_TOPIC or not all(c.isalnum() or c in "-_" for c in topic):
            raise ValueError(f"a topic is up to {MAX_TOPIC} letters, digits, - and _")
        out["topic"] = topic
    if "events" in body:
        if not isinstance(body["events"], dict):
            raise ValueError("events is {name: true or false}")
        for k, v in body["events"].items():
            if k in EVENTS:
                out["events"][k] = bool(v)
    return out


def _header(text: str) -> str:
    """HTTP headers are Latin-1; ntfy reads RFC 2047 for anything else (names with accents, "·")."""
    try:
        text.encode("ascii")
        return text
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(text.encode()).decode() + "?="


def send(cfg: dict, title: str, message: str, *, tags: str = "", priority: int = 3,
         picture: bytes | None = None, timeout: float = 10) -> None:
    """One alert. Raises on failure (Send a test shows it); the background checks only log it."""
    if not cfg.get("topic"):
        raise ValueError("no ntfy topic is set")
    url = f"{cfg['server']}/{cfg['topic']}"
    headers = {"Title": _header(title), "Priority": str(priority)}
    if tags:
        headers["Tags"] = tags
    if picture:   # the picture is the body; the text goes in a header
        headers.update({"Filename": "poster.jpg", "Message": _header(message.replace("\n", " "))})
        body = picture
    else:
        body = message.encode()
    req = urllib.request.Request(url, data=body, method="PUT" if picture else "POST", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read()


class Notifier:
    def __init__(self, store, sender=send):
        self.store, self.sender = store, sender
        self.last: dict | None = None
        self.peak_index = 0           # the most clips waiting to be indexed since the pool was last caught up
        self.night_from: dict | None = None   # made/indexed counts when the queue last started filling

    def _send_bg(self, cfg, title, message, **kw) -> None:
        def go():
            try:
                self.sender(cfg, title, message, **kw)
            except Exception as e:  # noqa: BLE001 - an alert that can't go out never stops the server
                log.warning("ntfy alert %r not sent: %s", title, e)
        threading.Thread(target=go, daemon=True, name="ntfy").start()

    def check(self, live: dict) -> list[str]:
        """Compares this live summary with the last one and sends what's new. Returns the titles sent (for tests)."""
        cfg = settings_of(self.store)
        snap = _snapshot(live)
        sent: list[str] = []
        last, self.last = self.last, snap
        if last is None:
            self.peak_index = snap["index_waiting"]
            if snap["work"]:
                self.night_from = {"made": snap["made"], "indexed": snap["indexed"]}
            return sent

        def alert(kind, title, message, **kw):
            if cfg["topic"] and cfg["events"].get(kind):
                sent.append(title)
                self._send_bg(cfg, title, message, **kw)

        # A video is finished: each new one, with its poster
        for v in snap["videos"]:
            if v["id"] > last["video_id"]:
                where = f"Made on {v['mac']}" if v.get("mac") else "Made"
                alert("video", f"Video finished: {v['title'] or 'untitled'}", where + ".", tags="clapper",
                      picture=self.store.poster(v["id"]))
        # Indexing caught up, but only after a real backlog (more than INDEXED_MIN clips waiting)
        self.peak_index = max(self.peak_index, snap["index_waiting"])
        if snap["index_waiting"] == 0 and last["index_waiting"] > 0:
            if self.peak_index > INDEXED_MIN:
                alert("indexed", "Indexing caught up",
                      f"All {snap['pool']} clips in the pool are indexed ({self.peak_index} were waiting).", tags="white_check_mark")
            self.peak_index = 0
        # Something needs a look
        if snap["review"] > last["review"]:
            alert("review", "Needs a look", snap["review_text"] or "A job failed twice. See the server page.",
                  tags="warning", priority=4)
        # A Mac went offline or stopped while work waits
        if snap["work"]:
            for name, m in snap["macs"].items():
                before = last["macs"].get(name)
                if before and before["online"] and not m["online"] and not m["paused"]:
                    how = "stopped its worker" if m["status"] == "stopped" else "went offline"
                    alert("mac", f"{m['shown']} {how}", f"{snap['work']} job(s) are waiting.", tags="warning", priority=4)
        # The night's work is done: the queue had work and is now empty
        if snap["work"] and not last["work"]:
            self.night_from = {"made": last["made"], "indexed": last["indexed"]}
        if not snap["work"] and last["work"] and self.night_from is not None:
            made, indexed = snap["made"] - self.night_from["made"], snap["indexed"] - self.night_from["indexed"]
            alert("night", "The night's work is done",
                  f"{made} video(s) made and {max(indexed, 0)} clip(s) indexed. Nothing is waiting.", tags="crescent_moon")
            self.night_from = None
        return sent


def _snapshot(live: dict) -> dict:
    ingest, edits, videos = live.get("ingest") or {}, live.get("edits") or {}, live.get("videos") or {}
    index_waiting = (ingest.get("queued") or 0) + len(ingest.get("running") or [])
    edit_waiting = (edits.get("queued") or 0) + len(edits.get("running") or [])
    recent = videos.get("recent") or []
    problems = [p.get("text") for p in live.get("problems") or [] if p.get("link", {}).get("href") == "/#needs-a-look"]
    return {
        "index_waiting": index_waiting, "work": index_waiting + edit_waiting,
        "pool": (ingest.get("pool") or {}).get("clips", 0), "indexed": (ingest.get("pool") or {}).get("indexed", 0),
        "made": videos.get("made", 0),
        "videos": sorted(recent, key=lambda v: v["id"]), "video_id": max([v["id"] for v in recent] or [0]),
        "review": live.get("review") or 0, "review_text": problems[0] if problems else None,
        "macs": {m["name"]: {"online": m["online"], "paused": m.get("paused"), "status": m.get("status"),
                             "shown": m.get("label") or m["name"]} for m in live.get("macs") or []},
    }
