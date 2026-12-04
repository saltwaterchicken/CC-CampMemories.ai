"""The Mac worker against a stand-in for the Sherpa server: claim, analyze, upload the proxy, complete."""

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest

from sherpa.catalog import Catalog
from sherpa.config import Config
from sherpa.media import fingerprint
from sherpa.worker import Server, decode_rows, encode_rows, work

HERE = Path(__file__).parent


class FakeServer:
    def __init__(self, jobs):
        self.jobs, self.calls, self.proxies = list(jobs), [], {}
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
                return self._reply(200, {"ok": True, "sidecars_written": 1})

            def do_PUT(self):
                fake.proxies[self.path] = len(self.rfile.read(int(self.headers["Content-Length"])))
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
    from sherpa.worker import ServerError
    with pytest.raises(ServerError, match="can't reach"):
        work(Server("http://127.0.0.1:9", "t", timeout=2), {}, Catalog(tmp_path / "s.sqlite"), tmp_path, Config())
