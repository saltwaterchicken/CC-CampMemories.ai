"""Phone alerts (ntfy) sent by the NAS: settings, each alert's rule, and what goes over the wire."""

import http.server
import threading

import pytest

from campmemories_server import notify
from campmemories_server.notify import Notifier


class FakeStore:
    def __init__(self, meta=None):
        self.meta = meta or {}

    def get_meta(self, k, d=None):
        return self.meta.get(k, d)

    def set_meta(self, k, v):
        self.meta[k] = v

    def poster(self, job_id):
        return b"\xff\xd8poster" if job_id == 7 else None


ON = {"ntfy": {"topic": "camp-test", "events": {"night": True}}}


def live(index=0, edits=0, made=0, indexed=0, pool=100, review=0, recent=(), macs=None):
    return {"ingest": {"queued": index, "running": [], "pool": {"clips": pool, "indexed": indexed}},
            "edits": {"queued": edits, "running": []},
            "videos": {"made": made, "recent": list(recent)}, "review": review,
            "problems": [{"text": "Fire (B) failed twice.", "link": {"href": "/#needs-a-look"}}] if review else [],
            "macs": macs or [{"name": "mini", "label": "Office mini", "online": True, "paused": False, "status": "idle"}]}


def notifier(meta=ON):
    sent = []
    n = Notifier(FakeStore(dict(meta)), sender=lambda cfg, title, msg, **kw: sent.append((title, msg, kw)))
    n._send_bg = lambda cfg, title, msg, **kw: n.sender(cfg, title, msg, **kw)   # send in line for the test
    return n, sent


def test_first_look_only_remembers():
    n, sent = notifier()
    assert n.check(live(review=3, made=5, recent=[{"id": 9, "title": "A", "mac": "m"}])) == [] and sent == []


def test_a_finished_video_carries_its_poster_and_mac():
    n, sent = notifier()
    n.check(live(edits=1))
    n.check(live(edits=0, made=1, recent=[{"id": 7, "title": "Lake Day (B)", "mac": "Office mini"}]))
    title, msg, kw = sent[0]
    assert title == "Video finished: Lake Day (B)" and msg == "Made on Office mini." and kw["picture"] == b"\xff\xd8poster"


def test_indexing_caught_up_needs_more_than_25_waiting():
    n, sent = notifier()
    n.check(live(index=10))
    n.check(live(index=0, indexed=100))
    assert not [t for t, *_ in sent if t == "Indexing caught up"]      # a small batch: no alert
    n.check(live(index=30))
    n.check(live(index=12))
    n.check(live(index=0, indexed=100))
    caught = [m for t, m, _ in sent if t == "Indexing caught up"]
    assert caught == ["All 100 clips in the pool are indexed (30 were waiting)."]


def test_needs_a_look_and_a_mac_going_offline_while_work_waits():
    n, sent = notifier()
    n.check(live(index=40))
    off = [{"name": "mini", "label": "Office mini", "online": False, "paused": False, "status": "stopped"}]
    n.check(live(index=40, review=1, macs=off))
    titles = [t for t, *_ in sent]
    assert "Needs a look" in titles and "Office mini stopped its worker" in titles
    # a paused Mac, or one going offline with nothing to do, says nothing
    n2, sent2 = notifier()
    n2.check(live())
    n2.check(live(macs=off))
    assert sent2 == []


def test_the_nights_work_is_done_counts_what_was_made():
    n, sent = notifier()
    n.check(live(made=2, indexed=50))
    n.check(live(index=5, edits=2, made=2, indexed=50))
    n.check(live(made=4, indexed=55))
    assert ("The night's work is done", "2 video(s) made and 5 clip(s) indexed. Nothing is waiting.") in \
        [(t, m) for t, m, _ in sent]


def test_off_without_a_topic_and_per_alert_switches():
    n, sent = notifier({})
    n.check(live(edits=1))
    n.check(live(review=1, made=1, recent=[{"id": 3, "title": "A"}]))
    assert sent == []
    n, sent = notifier({"ntfy": {"topic": "t", "events": {"review": False}}})
    n.check(live())
    n.check(live(review=1))
    assert sent == []


def test_settings_are_checked():
    cur = notify.settings_of(FakeStore())
    assert cur["server"] == "https://ntfy.sh" and cur["events"]["night"] is False
    assert notify.clean({"server": "ntfy.example.org/", "topic": "camp_1-x"}, cur)["server"] == "https://ntfy.example.org"
    for bad in ({"topic": "has space"}, {"topic": "a/b"}, {"server": "ftp://x"}, {"events": []}):
        with pytest.raises(ValueError):
            notify.clean(bad, cur)


def test_what_goes_to_ntfy():
    got = []

    class H(http.server.BaseHTTPRequestHandler):
        def _any(self):
            got.append((self.command, self.path, dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()
        do_POST = do_PUT = _any

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cfg = {"server": f"http://127.0.0.1:{srv.server_address[1]}", "topic": "camp-test"}
    try:
        notify.send(cfg, "Needs a look", "Fire (B) failed twice.", tags="warning", priority=4)
        notify.send(cfg, "Video finished: Lac Été", "Made on mini · 60 s", picture=b"\xff\xd8jpeg")
    finally:
        srv.shutdown()
    (m1, p1, h1, b1), (m2, p2, h2, b2) = got
    assert (m1, p1, h1["Title"], h1["Priority"], h1["Tags"], b1) == ("POST", "/camp-test", "Needs a look", "4", "warning",
                                                                     b"Fire (B) failed twice.")
    assert m2 == "PUT" and b2 == b"\xff\xd8jpeg" and h2["Filename"] == "poster.jpg"
    assert h2["Title"].startswith("=?UTF-8?B?") and h2["Message"].startswith("=?UTF-8?B?")
    with pytest.raises(ValueError):
        notify.send({"server": "https://ntfy.sh", "topic": ""}, "x", "y")
