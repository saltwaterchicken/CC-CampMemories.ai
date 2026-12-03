import json
import os
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from sherpa_server.api import App, make_server
from sherpa_server.media import fingerprint
from sherpa_server.scan import Scanner
from sherpa_server.settings import Settings
from sherpa_server.store import Store
from sherpa_server.wake import magic_packet, next_wake


def make_clip(path: Path, seconds: int = 2, color: str = "red") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={color}:s=320x180:d={seconds}",
                    "-c:v", "mpeg4", str(path)], check=True)
    return path


@pytest.fixture
def env(tmp_path):
    footage = tmp_path / "Footage"
    footage.mkdir()
    s = Settings(footage=[footage], data=tmp_path / "data", settle_s=10)
    store = Store(s.db_path)
    return footage, s, store, Scanner(store, s)


def test_fingerprint_matches_the_mac(tmp_path):
    # Reference values from prototype/src/sherpa/media.py; both sides must name a clip the same way
    for n, want in ((1000, "ddfbdc64394200be357d504a"), (9 * 1024 * 1024 + 7, "58f47874fa661126ddd7a2a7")):
        p = tmp_path / f"{n}.bin"
        p.write_bytes(bytes((i * 7 + 3) % 251 for i in range(n)))
        assert fingerprint(p) == want


def test_files_are_indexed_only_after_they_settle(env):
    footage, s, store, scan = env
    make_clip(footage / "2026-07-01" / "A001.MP4")
    (footage / "notes.txt").write_text("not video")
    make_clip(footage / "@eaDir" / "A001.MP4" / "thumb.mp4")      # Synology's thumbnail folder
    make_clip(footage / "._A001.MP4")                              # macOS resource fork
    (r,) = scan.scan_all(1000.0)
    assert (r.files, r.added, r.waiting) == (1, 0, 1)              # first sight: wait
    (r,) = scan.scan_all(1005.0)
    assert r.added == 0                                            # not settled yet
    (r,) = scan.scan_all(1011.0)
    assert (r.added, r.new_clips) == (1, 1)
    clip = store.clips()[0]
    assert clip["paths"] == [{"root": "Footage", "rel": "2026-07-01/A001.MP4"}]
    assert clip["probe"]["width"] == 320 and clip["probe"]["duration"] > 1
    assert [j["state"] for j in store.jobs()] == ["queued"]
    (r,) = scan.scan_all(1100.0)
    assert (r.added, r.waiting) == (0, 0)                          # known and unchanged: no work


def test_growing_file_waits(env):
    footage, s, store, scan = env
    f = make_clip(footage / "copying.mov")
    scan.scan_all(0.0)
    with f.open("ab") as fh:                                       # the copy is still going
        fh.write(b"\0" * 1000)
    (r,) = scan.scan_all(20.0)
    assert r.added == 0
    (r,) = scan.scan_all(31.0)
    assert r.added == 1


def test_move_copy_and_delete_never_reanalyze(env):
    footage, s, store, scan = env
    make_clip(footage / "a" / "clip.mov")
    scan.scan_all(0.0); scan.scan_all(11.0)
    fp = store.clips()[0]["fp"]
    shutil.copy2(footage / "a" / "clip.mov", footage / "copy.mov")
    (footage / "b").mkdir()
    (footage / "a" / "clip.mov").rename(footage / "b" / "renamed.mov")
    scan.scan_all(20.0); (r,) = scan.scan_all(31.0)
    assert r.new_clips == 0 and len(store.jobs()) == 1
    assert {p["rel"] for p in store.clip(fp)["paths"]} == {"copy.mov", "b/renamed.mov"}
    (footage / "copy.mov").unlink(); (footage / "b" / "renamed.mov").unlink()
    make_clip(footage / "other.mov", color="blue")
    scan.scan_all(40.0)
    assert store.clip(fp)["missing"] is True                       # kept, marked missing, analysis safe


def test_unmounted_share_marks_nothing_missing(env):
    footage, s, store, scan = env
    make_clip(footage / "clip.mov")
    scan.scan_all(0.0); scan.scan_all(11.0)
    for p in footage.iterdir():
        p.unlink()
    (r,) = scan.scan_all(20.0)
    assert r.skipped_root and store.counts()["clips"] == 1
    shutil.rmtree(footage)
    (r,) = scan.scan_all(30.0)
    assert r.skipped_root and store.counts()["clips"] == 1


def test_unreadable_file_is_reported_not_retried_every_scan(env):
    footage, s, store, scan = env
    (footage / "broken.mp4").write_bytes(b"not really a video" * 100)
    scan.scan_all(0.0); (r,) = scan.scan_all(11.0)
    assert r.problems == 1 and store.problems()[0]["rel"] == "broken.mp4"
    (r,) = scan.scan_all(100.0)
    assert r.problems == 1 and r.added == 0


def test_queue_claim_lease_fail_and_review(env):
    footage, s, store, scan = env
    make_clip(footage / "x.mov")
    scan.scan_all(0.0); scan.scan_all(11.0)
    job = store.claim("mac", lease_s=100, now=50)
    assert job["state"] == "running" and store.claim("other", 100, 60) is None
    assert store.claim("other", 100, 151)["worker"] == "other"     # the Mac went quiet; lease ran out
    with pytest.raises(PermissionError):
        store.complete(job["id"], "mac", {}, 160)                   # the old claim no longer counts
    assert store.fail(job["id"], "other", "boom", 2, 170) == "review"
    store.retry(job["id"], 180)
    j = store.claim("mac", 100, 190)
    store.complete(j["id"], "mac", {"moments": {"version": "m4", "data": [1, 2]}}, 200)
    assert store.result(j["fp"], "moments")["data"] == [1, 2]
    assert store.clip(j["fp"])["results"] == {"moments": "m4"}


def test_wake_packet_and_time():
    from datetime import datetime
    p = magic_packet("AA:bb:cc-00-11-22")
    assert p[:6] == b"\xff" * 6 and p[6:12] == bytes.fromhex("aabbcc001122") and len(p) == 102
    assert next_wake("23:00", datetime(2026, 7, 1, 22, 0)) == datetime(2026, 7, 1, 23, 0)
    assert next_wake("23:00", datetime(2026, 7, 1, 23, 0)) == datetime(2026, 7, 2, 23, 0)


def test_settings_from_env(tmp_path):
    s = Settings.from_env({"SHERPA_FOOTAGE": "/footage/a,/footage/b", "SHERPA_DATA": str(tmp_path), "SHERPA_WAKE_AT": "23:30"})
    assert [str(p) for p in s.footage] == ["/footage/a", "/footage/b"]
    token = s.ensure_token()
    assert len(token) > 20 and Settings.from_env({"SHERPA_DATA": str(tmp_path)}).ensure_token() == token
    with pytest.raises(ValueError):
        Settings.from_env({"SHERPA_WAKE_AT": "11pm"})


def test_http_api_end_to_end(env):
    footage, s, store, scan = env
    make_clip(footage / "x.mov")
    scan.scan_all(0.0); scan.scan_all(11.0)
    woke = []
    srv = make_server(App(store, s, lambda: None, lambda: {}, lambda: woke.append(1)), "secret", "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(method, path, body=None, token="secret"):
        req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    try:
        assert call("GET", "/health", token="")[0] == 200
        with urllib.request.urlopen(base + "/") as r:                 # status page: no token, no data in it
            assert r.status == 200 and b"Sherpa Server" in r.read()
        assert call("GET", "/api/clips?order=newest")[1]["clips"][0]["paths"][0]["rel"] == "x.mov"
        assert call("GET", "/api/status", token="wrong")[0] == 401
        code, st = call("GET", "/api/status")
        assert code == 200 and st["catalog"]["clips"] == 1 and st["catalog"]["jobs"]["queued"] == 1
        code, got = call("POST", "/api/jobs/claim", {"worker": "mac"})
        job = got["job"]
        assert job["clip"]["paths"][0]["rel"] == "x.mov"
        assert call("POST", f"/api/jobs/{job['id']}/heartbeat", {"worker": "mac"})[0] == 200
        assert call("POST", f"/api/jobs/{job['id']}/complete", {"worker": "intruder"})[0] == 409
        assert call("POST", f"/api/jobs/{job['id']}/complete",
                    {"worker": "mac", "results": {"moments": {"version": "1", "data": {"n": 3}}}})[0] == 200
        assert call("GET", f"/api/clips/{job['fp']}/results/moments")[1]["data"] == {"n": 3}
        assert call("PUT", f"/api/clips/{job['fp']}/results/notes", {"version": "1", "data": "hi"})[0] == 200
        assert call("GET", "/api/clips/" + "0" * 24)[0] == 404
        assert call("POST", "/api/jobs/claim", {"worker": "mac"})[1]["job"] is None
        assert call("POST", "/api/wake", {})[0] == 200 and woke == [1]
        assert call("PUT", "/api/status")[0] == 405
    finally:
        srv.shutdown()


@pytest.mark.skipif(not os.environ.get("SHERPA_CONTAINER_URL"), reason="only against a running container")
def test_running_container():
    """CI starts the Docker image with a test clip mounted and points this test at it."""
    url, token = os.environ["SHERPA_CONTAINER_URL"], os.environ["SHERPA_CONTAINER_TOKEN"]
    req = urllib.request.Request(url + "/api/status", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req) as r:
        st = json.loads(r.read())
    assert st["catalog"]["clips"] >= 1 and st["nas"]["transcodes"] is False


def test_every_mapped_share_is_watched(tmp_path):
    for name in ("Footage", "Camp2027", "@eaDir"):
        (tmp_path / "footage" / name).mkdir(parents=True)
    s = Settings.from_env({"SHERPA_FOOTAGE": str(tmp_path / "footage" / "*"), "SHERPA_DATA": str(tmp_path / "d")})
    assert [p.name for p in s.roots()] == ["Camp2027", "Footage"]
