"""The Mac worker against a stand-in for the CampMemories.ai server: claim, analyze, upload the proxy, complete."""

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest

from campmemories.catalog import Catalog
from campmemories.config import Config
from campmemories.media import fingerprint
from campmemories.worker import Reporter, Server, ServerError, decode_rows, encode_rows, work

HERE = Path(__file__).parent


class FakeServer:
    def __init__(self, jobs):
        self.jobs, self.calls, self.proxies = list(jobs), [], {}
        self.results = {}  # fp -> layer -> {"version", "data"}, as the real server keeps them
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, code, payload):
                data = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                if self.headers.get("Authorization") != "Bearer t":
                    return self._reply(401, {"error": "token"})
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.calls.append((self.path, body))
                if self.path == "/api/jobs/claim":
                    return self._reply(200, {"job": fake.jobs.pop(0) if fake.jobs else None, "lease_s": 60})
                if self.path.endswith("/fail"):
                    return self._reply(200, {"state": "queued"})
                if self.path.endswith("/complete") and body.get("fp"):
                    fake.results[body["fp"]] = body.get("results") or {}
                return self._reply(200, {"ok": True, "sidecars_written": 1})

            def do_GET(self):
                fake.calls.append((self.path, None))
                if "/results/" in self.path:
                    fp, layer = self.path.split("/")[3], self.path.split("/")[5]
                    r = fake.results.get(fp, {}).get(layer)
                    return self._reply(200, r) if r else self._reply(404, {"error": "no such result"})
                if self.path.startswith("/api/speedtest"):
                    n = int(self.path.split("bytes=")[1])
                    self.send_response(200)
                    self.send_header("Content-Length", str(n))
                    self.end_headers()
                    return self.wfile.write(b"\0" * n)
                return self._reply(200, {"ok": True})

            def do_PUT(self):
                n = len(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/speedtest":
                    return self._reply(200, {"bytes": n})
                fake.proxies[self.path] = n
                self._reply(200, {"ok": True})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"


@pytest.fixture(scope="module")
def share(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("Footage")
    subprocess.run(["bash", str(HERE.parent / "scripts" / "make_test_clip.sh"), str(root / "day1" / "clip.mp4")],
                   check=True)
    return root


def test_rows_survive_the_trip():
    rows = [{"start": np.float32(1.5), "cull": None, "desc": np.arange(4, dtype=np.float32)},
            {"start": 2.0, "cull": "dark", "desc": None}]
    back = decode_rows(json.loads(json.dumps(encode_rows(rows))))
    assert back[0]["start"] == 1.5 and back[1]["desc"] is None
    assert np.allclose(back[0]["desc"], [0, 1, 2, 3])


def test_worker_indexes_a_pooled_clip(share, tmp_path):
    clip = share / "day1" / "clip.mp4"
    before = clip.read_bytes()
    fp = fingerprint(clip)
    good = {"id": 1, "kind": "index", "fp": fp, "paths": [{"root": "Footage", "rel": "day1/clip.mp4"}]}
    wrong = {"id": 2, "kind": "index", "fp": "0" * 24, "paths": [{"root": "Footage", "rel": "day1/clip.mp4"}]}
    lost = {"id": 3, "kind": "index", "fp": fp, "paths": [{"root": "Other", "rel": "x.mp4"}]}
    fake = FakeServer([good, wrong, lost])
    try:
        cat = Catalog(tmp_path / "season.sqlite")
        rep = work(Server(fake.url, "t"), {"Footage": share}, cat, tmp_path / "cache", Config(),
                   worker="test-mac", transcribe=False)
    finally:
        fake.srv.shutdown()
    assert rep.done == ["clip.mp4"] and [j for j, _ in rep.failed] == ["2", "3"]
    assert "doesn't match" in rep.failed[0][1] and "no --share for it" in rep.failed[1][1]
    assert fake.proxies[f"/api/clips/{fp}/proxy"] > 10_000
    (complete,) = [b for p, b in fake.calls if p == "/api/jobs/1/complete"]
    res = complete["results"]
    assert complete["worker"] == "test-mac" and "path" not in res["clip"]["data"]
    assert res["clip"]["data"]["fp"] == fp and len(res["moments"]["data"]) > 3
    assert "visual.json" in res["cache"]["data"] and "proxy.mp4" not in res["cache"]["data"]
    assert cat.clip(fp)["path"] == str(clip)                        # this Mac's catalog has it for reels
    assert clip.read_bytes() == before                              # the original was only read
    assert sorted(p.name for p in share.rglob("*")) == ["clip.mp4", "day1"]


def test_worker_says_when_the_server_is_unreachable(tmp_path):
    from campmemories.worker import ServerError
    with pytest.raises(ServerError, match="can't reach"):
        work(Server("http://127.0.0.1:9", "t", timeout=2), {}, Catalog(tmp_path / "s.sqlite"), tmp_path, Config())


def test_worker_reports_its_state_and_the_link(share, tmp_path):
    fake = FakeServer([])
    try:
        r = Reporter(Server(fake.url, "t"), "test-mac", tmp_path, speed_bytes=1_000_000)
        r.working(7, "Footage/day1/clip.mp4", "analyzing")
        r.measured("read_MBps", 410.0)
        assert r.send()
        (path, body), = [c for c in fake.calls if c[0] == "/api/workers/report"]
        assert body["worker"] == "test-mac" and body["status"] == "indexing"
        assert body["job"]["id"] == 7 and body["job"]["stage"] == "analyzing"
        kinds = {s["kind"] for s in body["samples"]}
        assert kinds == {"read_MBps", "rtt_ms", "down_mbps", "up_mbps"}
        assert body["link"]["down_mbps"] > 0 and body["mac"]["disk_free_gb"] > 0
        assert r.samples == []                                   # sent samples aren't sent twice
        fake.calls.clear()
        r.idle()
        assert r.send()                                          # no new speed test within 15 min
        (path, body), = [c for c in fake.calls if c[0] == "/api/workers/report"]
        assert body["status"] == "idle" and {s["kind"] for s in body["samples"]} == {"rtt_ms"}
    finally:
        fake.srv.shutdown()
    # An unreachable server: the reporter says so and keeps the newest samples for later, without raising.
    r = Reporter(Server("http://127.0.0.1:9", "t", timeout=2), "test-mac", tmp_path)
    r.measured("read_MBps", 1.0)
    assert r.send() is False and r.samples and "can't reach" in r.last_error


def test_worker_sends_a_status_report_while_working(share, tmp_path):
    fake = FakeServer([])
    try:
        work(Server(fake.url, "t"), {"Footage": share}, Catalog(tmp_path / "s.sqlite"), tmp_path / "cache", Config(),
             worker="test-mac", report_every=30)
    finally:
        fake.srv.shutdown()
    reports = [b for p, b in fake.calls if p == "/api/workers/report"]
    assert reports and reports[-1]["status"] == "stopped"
    assert all("can" in r["caps"] for r in reports)          # the live page shows what each Mac takes


def test_worker_makes_queued_edits_into_the_edits_folder(share, tmp_path):
    clip = share / "day1" / "clip.mp4"
    fp = fingerprint(clip)
    paths = [{"root": "Footage", "rel": "day1/clip.mp4"}]
    index = {"id": 1, "kind": "index", "fp": fp, "paths": paths}
    edit = {"id": 2, "kind": "edit", "fp": None, "created": 1796500000.0, "clips": [{"fp": fp, "paths": paths}],
            "params": {"group": "g1", "title": "Week 2: Lake/Dock", "variant": "A", "seed": 0, "length": 12,
                       "description": "For parents", "prompt": "end on the dock"}}
    edit_b = {**edit, "id": 3, "params": {**edit["params"], "variant": "B", "seed": 1234}}
    lost = {**edit, "id": 4, "clips": [{"fp": "0" * 24, "paths": [{"root": "Footage", "rel": "gone.mp4"}]}]}
    fake = FakeServer([index, edit, edit_b, lost])
    out = tmp_path / "CampMemories Edits"
    out.mkdir()
    orig = fake.srv.RequestHandlerClass.do_POST

    def keep_fp(h):  # the real server knows which clip a job is for; the stand-in learns it from the job id
        if h.path == "/api/jobs/1/complete":
            body = json.loads(h.rfile.read(int(h.headers["Content-Length"])))
            fake.results[fp] = body["results"]
            fake.calls.append((h.path, body))
            return h._reply(200, {"ok": True, "sidecars_written": 1})
        return orig(h)
    fake.srv.RequestHandlerClass.do_POST = keep_fp
    try:
        rep = work(Server(fake.url, "t"), {"Footage": share}, Catalog(tmp_path / "s.sqlite"), tmp_path / "cache",
                   Config(), worker="test-mac", transcribe=False, edits_out=out, report_every=0)
        assert rep.done == ["clip.mp4", "Week 2: Lake/Dock A", "Week 2: Lake/Dock B"]
        assert [j for j, _ in rep.failed] == ["4"] and "none of this edit's clips" in rep.failed[0][1]
        claims = [b for p, b in fake.calls if p == "/api/jobs/claim"]
        assert claims[0]["kinds"] == ["index", "edit"]
        # Each claim says what this Mac can do, so the server hands it only jobs it can do in full
        can = claims[0]["caps"]["can"]
        assert can["edits"] is True and can["speech"] is False          # transcribe=False: no Whisper, so no indexing
        assert set(can) == {"speech", "vision", "describe", "subjects", "edits", "endcard", "fades"} and claims[0]["caps"]["machine"]["cores"] > 0
        folder = next(out.iterdir())
        assert folder.name.endswith(" Week 2 Lake Dock")                 # dated, and safe on any share
        a = folder / "Week 2 Lake Dock A"
        assert (a / "Week 2 Lake Dock A.mp4").stat().st_size > 10_000 and (a / "Week 2 Lake Dock A.fcpxml").exists()
        text = (a / "report.md").read_text()
        assert text.startswith("# Week 2: Lake/Dock, variant A") and "end on the dock" in text
        b_data = [b for p, b in fake.calls if p == "/api/jobs/3/complete"][0]["results"]["edit"]["data"]
        assert b_data["length"] > 12 * 0.7      # long enough: a different cut, or one that shares A's moments
        # Whether B must share depends on how many moments score as usable, which varies with the installed
        # extras (CI has no vision model). Either way the report must say what happened.
        b_report = (folder / "Week 2 Lake Dock B" / "report.md").read_text()
        assert ("Shares moments" in b_report) == b_data["reused"]
        (done,) = [b for p, b in fake.calls if p == "/api/jobs/2/complete"]
        data = done["results"]["edit"]["data"]
        assert data["folder"] == f"{folder.name}/Week 2 Lake Dock A" and data["clips"] >= 1 and data["restored"] == 0
        assert not text.split("\n")[2].startswith("**Shorter")   # 12 s asked, about 12 s made

        # A variant that can only repeat an earlier one isn't saved; and a video far longer than the footage
        # says why, first thing in its report. (min share > 1 makes D share moments; seed 0 makes A's cut.)
        fake.jobs = [{**edit, "id": 6, "params": {**edit["params"], "variant": "D"}},
                     {**edit, "id": 7, "params": {**edit["params"], "group": "g3", "title": "Long", "length": 120}}]
        rep = work(Server(fake.url, "t"), {"Footage": share}, Catalog(tmp_path / "s.sqlite"), tmp_path / "cache",
                   Config(variant_min_share=1.01), worker="test-mac", transcribe=False, edits_out=out,
                   report_every=0)
        assert rep.done == ["Week 2: Lake/Dock D", "Long A"], rep.failed
        (d,) = [b for p, b in fake.calls if p == "/api/jobs/6/complete"]
        assert d["results"]["edit"]["data"]["same_as"] == "Week 2: Lake/Dock A"
        assert not (folder / "Week 2 Lake Dock D").exists()
        long_report = next(out.glob("* Long/Long A/report.md")).read_text()
        assert long_report.split("\n")[2].startswith("**Shorter than asked:") and "of 120 s" in long_report

        assert data["uses"] and all(len(u) == 3 for u in data["uses"])     # the server keeps A's moments

        # Another Mac (a new catalog and cache) makes the next variant from the server's copy of the analysis,
        # and steers clear of A's moments because the server says which they were.
        fake.jobs = [{**edit_b, "id": 5, "params": {**edit_b["params"], "variant": "C"},
                      "earlier": [{"variant": "A", "uses": data["uses"]}]}]
        rep = work(Server(fake.url, "t"), {"Footage": share}, Catalog(tmp_path / "other.sqlite"), tmp_path / "cache2",
                   Config(), worker="other-mac", transcribe=False, edits_out=out, report_every=0)
        assert rep.done == ["Week 2: Lake/Dock C"], rep.failed
        (done,) = [b for p, b in fake.calls if p == "/api/jobs/5/complete"]
        c = done["results"]["edit"]["data"]
        assert c["restored"] == 1
        shared = {(u[0], round(u[1], 1)) for u in c["uses"]} & {(u[0], round(u[1], 1)) for u in data["uses"]}
        assert c["reused"] or not shared
        assert not (tmp_path / "cache2" / fp / "proxy.mp4").exists()        # rebuilt, not analyzed again

        # An end card is fetched from the server, kept beside the videos, and laid over the end
        from test_endcard import make_card
        card = make_card(tmp_path / "logo.mov", 2.0).read_bytes()
        get = fake.srv.RequestHandlerClass.do_GET

        def with_card(h):
            if h.path != "/api/endcards/Camp/My%20Logo.mov":
                return get(h)
            fake.calls.append((h.path, None))
            h.send_response(200)
            h.send_header("Content-Length", str(len(card)))
            h.end_headers()
            h.wfile.write(card)
        fake.srv.RequestHandlerClass.do_GET = with_card
        carded = {**edit["params"], "group": "g4", "title": "Carded",
                  "end_card": {"id": "Camp/My Logo.mov", "rev": "r1", "name": "Camp / Me & My Logo", "vertical": None}}
        fake.jobs = [{**edit, "id": 8, "params": carded}, {**edit, "id": 9, "params": {**carded, "variant": "B", "seed": 5}}]
        rep = work(Server(fake.url, "t"), {"Footage": share}, Catalog(tmp_path / "s.sqlite"), tmp_path / "cache",
                   Config(), worker="test-mac", transcribe=False, edits_out=out, report_every=0)
        assert rep.done[0] == "Carded A" and not rep.failed, rep.failed
        assert len([1 for p, _ in fake.calls if p.startswith("/api/endcards/")]) == 1     # fetched once for both
        (kept,) = (out / "End Cards").iterdir()
        assert kept.read_bytes() == card and kept.name == "Camp Me and My Logo.mov"   # Premiere can't open an "&"
        made = next(out.glob("* Carded/Carded A"))
        plan = json.loads((made / "edl.json").read_text())
        assert plan["end_card"]["path"] == str(kept) and plan["end_card"]["alpha"] == "straight"
        assert "End card: Camp / Me & My Logo (transparent)" in (made / "report.md").read_text()
        assert "End%20Cards" in (made / "Carded A.fcpxml").read_text()
        xml = (made / "Carded A - Premiere.xml").read_text()
        assert "Me%20and%20My%20Logo.mov" in xml and "&" not in xml and "%26" not in xml
    finally:
        fake.srv.shutdown()
    assert sorted(p.name for p in share.rglob("*")) == ["clip.mp4", "day1"]  # nothing written beside the footage


def test_worker_waits_for_unmounted_shares(tmp_path):
    from campmemories.worker import shares_missing
    empty = tmp_path / "Footage"
    empty.mkdir()
    full = tmp_path / "Edits"
    full.mkdir()
    (full / "x").write_text("")
    assert shares_missing({"Footage": empty, "Edits": full, "Gone": tmp_path / "nope"}) == ["Footage", "Gone"]


def test_service_plist_runs_the_installed_copy(tmp_path):
    import argparse
    import plistlib

    from campmemories import service
    args = argparse.Namespace(server="http://nas:8750", share=["Footage=/Volumes/Footage"], edits_out="/Volumes/CampMemories Edits",
                              season="2026", name=None, no_transcribe=False)
    p = plistlib.loads(plistlib.dumps(service.plist(args)))
    prog = p["ProgramArguments"]
    assert prog[0].endswith("CampMemories/worker/venv/bin/campmemories") and "Documents" not in prog[0]
    assert prog[1:3] == ["worker", "--watch"] and "--edits-out" in prog and "/Volumes/CampMemories Edits" in prog
    assert prog[prog.index("--token-file") + 1] == str(service.TOKEN)     # never the token itself
    assert p["KeepAlive"] and p["RunAtLoad"] and "/opt/homebrew/bin" in p["EnvironmentVariables"]["PATH"]


def test_only_one_worker_per_mac(tmp_path, capsys):
    from campmemories.cli import _one_worker
    first = _one_worker(tmp_path)
    assert first is not None
    assert _one_worker(tmp_path) is None
    assert "already running on this Mac" in capsys.readouterr().err
    first.close()                       # the first worker stops: the next one may start
    assert _one_worker(tmp_path) is not None


def test_capabilities_say_what_this_mac_can_do(tmp_path):
    from campmemories.worker import capabilities
    caps = capabilities(transcribe=False, edits_out=None)
    assert caps["can"]["speech"] is False and caps["can"]["edits"] is False
    assert capabilities(transcribe=False, edits_out=tmp_path)["can"]["edits"] is True
    m = caps["machine"]
    assert m["cores"] > 0 and m["arch"] and m.get("memory_gb", 1) > 0
    json.dumps(caps)  # it travels in every claim


def test_progress_marks_and_dropping_a_job_taken_back(tmp_path):
    import shutil
    import time as _time

    import pytest as _pytest

    from campmemories import analyze as A
    from campmemories import worker as W

    m0 = W.progress_mark()
    A.tick()
    assert W.progress_mark() != m0                       # a tick is progress

    if shutil.which("ffmpeg"):                           # an encode ticks as it goes
        before = A.ticks()
        A.run_ticking(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=25",
                       "-f", "null", "-"])
        assert A.ticks() > before

    class Gone:  # a server that has given the job to another Mac
        def call(self, method, path, body=None):
            assert body["progress"]
            raise W.ServerError("POST heartbeat: 409 not yours", 409)

    assert W.install_drop_handler()
    with _pytest.raises(W.JobTakenBack):
        with W.Heartbeat(Gone(), 7, "mac", every=0.05):
            for _ in range(200):                         # stands in for a long step
                _time.sleep(0.01)
    # Outside a job, a late signal is ignored
    W._drop_job[0] = 7
    W._on_drop(None, None)
    assert W._drop_job[0] is None


def test_the_stopped_report_comes_after_one_already_on_its_way(tmp_path):
    import time as _time

    from campmemories import worker as W

    order = []

    class Slow:  # the first report (from the reporter's thread) is slow to arrive, as on a busy Mac
        timeout = 5

        def rtt_ms(self):
            return 1.0

        def _req(self, method, path, body=None, timeout=None):
            if body["status"] != "stopped" and not order:
                _time.sleep(0.5)
            order.append(body["status"])

    with W.Reporter(Slow(), "mac", tmp_path, every=30, speed_bytes=0, models=[("SigLIP", "nobody/nothing")]) as r:
        _time.sleep(0.05)
    assert order == ["idle", "stopped"]
    assert r.build and W.models_state(r.models) == [{"role": "SigLIP", "model": "nobody/nothing", "downloaded": False}]


def test_idle_wait_notices_the_mac_woke(monkeypatch):
    """A Mac woken by the NAS sleeps again within a minute unless held: the idle wait must notice the wake,
    hold it awake and return at once, so the worker asks for work while it can."""
    from campmemories import worker as W
    held = []
    monkeypatch.setattr(W, "hold_awake", held.append)
    t = {"wall": 1000.0, "up": 50.0}

    def plain_sleep(s):                      # an ordinary wait: both clocks move together
        t["wall"] += s
        t["up"] += s
    assert W.idle_wait(60, clock=lambda: t["wall"], mono=lambda: t["up"], sleep=plain_sleep) is False
    assert held == [] and t["up"] == 110.0

    steps = []

    def asleep_on_step_two(s):               # the Mac sleeps 3 hours during the second step
        steps.append(s)
        t["wall"] += s + (3 * 3600 if len(steps) == 2 else 0)
        t["up"] += s
    assert W.idle_wait(60, clock=lambda: t["wall"], mono=lambda: t["up"], sleep=asleep_on_step_two) is True
    assert held == [W.WAKE_HOLD_S] and len(steps) == 2 and max(steps) <= W.IDLE_STEP_S
