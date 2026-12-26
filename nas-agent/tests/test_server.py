import json
import os
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from campmemories_server import matching, sidecar
from campmemories_server.api import ApiError, App, make_server
from campmemories_server.library import Library, LibraryError
from campmemories_server.media import fingerprint
from campmemories_server.scan import Scanner
from campmemories_server.settings import Settings
from campmemories_server.store import Store
from campmemories_server.wake import magic_packet, next_wake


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
    lib = Library(store, s)
    scan = Scanner(store, s, lib.adopt)
    scan.lib = lib
    return footage, s, store, scan


def settle(scan, t0=0.0):
    scan.scan_all(t0); scan.scan_all(t0 + 11)
    scan.store.queue_pooled(t0 + 11)


def test_fingerprint_matches_the_mac(tmp_path):
    # Reference values from prototype/src/campmemories/media.py; both sides must name a clip the same way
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
    assert store.jobs() == []                                      # listed, but not queued until pooled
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
    scan.lib.add_to_pool("Footage", [""], 0.0)
    settle(scan)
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
    settle(scan)
    scan.lib.add_to_pool("Footage", ["x.mov"], 20.0)
    job = store.claim("mac", lease_s=100, now=50)
    assert job["state"] == "running" and store.claim("other", 100, 60) is None
    assert store.claim("other", 100, 151)["worker"] == "other"     # the Mac went quiet; lease ran out
    with pytest.raises(PermissionError):
        store.complete(job["id"], "mac", {}, 160)                   # the old claim no longer counts
    assert store.fail(job["id"], "other", "boom", 2, 170) == "review"
    store.retry(job["id"], 180)
    j = store.claim("mac", 100, 190)
    store.complete(j["id"], "mac", {"describe": {"version": "d1", "data": []}, "moments": {"version": "m4", "data": [1, 2]}}, 200)
    assert store.result(j["fp"], "moments")["data"] == [1, 2]
    assert store.clip(j["fp"])["results"] == {"describe": "d1", "moments": "m4"}


def test_failed_clips_can_be_dismissed_and_clear_when_deleted(env):
    footage, s, store, scan = env
    make_clip(footage / "bad.mov")
    make_clip(footage / "gone.mov", color="blue")
    settle(scan)
    scan.lib.add_to_pool("Footage", ["bad.mov", "gone.mov"], 20.0)
    ids = {}
    for t in (50, 60, 70, 80):  # each clip fails twice
        j = store.claim("mac", 100, t)
        ids[store.paths_for(j["fp"])[0]["rel"]] = j["id"]
        store.fail(j["id"], "mac", "can't decode", 2, t + 1)
    assert store.counts()["jobs"]["review"] == 2

    # Dismissed: no longer a problem, not queued again by the pool, but it can still be retried
    store.dismiss(ids["bad.mov"], 90)
    assert store.counts()["jobs"]["review"] == 1 and store.counts()["jobs"]["dismissed"] == 1
    assert store.queue_pooled(95) == 0
    with pytest.raises(KeyError):
        store.dismiss(ids["bad.mov"], 96)                          # only a review job can be dismissed
    root = scan.lib.browse("Footage", "")
    assert {f["name"]: f["state"] for f in root["files"]}["bad.mov"] == "set aside"

    # The other one's file is deleted: the next full scan clears its job, and nothing is queued for it
    (footage / "gone.mov").unlink()
    scan.scan_all(200)
    assert store.counts()["jobs"]["review"] == 0 and store.job(ids["gone.mov"]) is None
    assert store.queue_pooled(210) == 0
    store.retry(ids["bad.mov"], 220)
    assert store.claim("mac", 100, 230)["id"] == ids["bad.mov"]


def test_wake_packet_and_time():
    from datetime import datetime
    p = magic_packet("AA:bb:cc-00-11-22")
    assert p[:6] == b"\xff" * 6 and p[6:12] == bytes.fromhex("aabbcc001122") and len(p) == 102
    assert next_wake("23:00", datetime(2026, 7, 1, 22, 0)) == datetime(2026, 7, 1, 23, 0)
    assert next_wake("23:00", datetime(2026, 7, 1, 23, 0)) == datetime(2026, 7, 2, 23, 0)
    # several times a day: the soonest one next
    assert next_wake("23:00, 11:00", datetime(2026, 7, 1, 9, 0)) == datetime(2026, 7, 1, 11, 0)
    assert next_wake("23:00, 11:00", datetime(2026, 7, 1, 11, 0)) == datetime(2026, 7, 1, 23, 0)
    assert next_wake("23:00,11:00", datetime(2026, 7, 1, 23, 30)) == datetime(2026, 7, 2, 11, 0)


def test_settings_from_env(tmp_path):
    s = Settings.from_env({"CAMPMEMORIES_FOOTAGE": "/footage/a,/footage/b", "CAMPMEMORIES_DATA": str(tmp_path), "CAMPMEMORIES_WAKE_AT": "23:30"})
    assert [str(p) for p in s.footage] == ["/footage/a", "/footage/b"]
    token = s.ensure_token()
    assert len(token) > 20 and Settings.from_env({"CAMPMEMORIES_DATA": str(tmp_path)}).ensure_token() == token
    with pytest.raises(ValueError):
        Settings.from_env({"CAMPMEMORIES_WAKE_AT": "11pm"})
    with pytest.raises(ValueError):
        Settings.from_env({"CAMPMEMORIES_WAKE_AT": "23:00, 11am"})
    assert Settings.from_env({"CAMPMEMORIES_WAKE_AT": "23:00,11:00"}).wake_at == "23:00, 11:00"


def test_http_api_end_to_end(env):
    footage, s, store, scan = env
    make_clip(footage / "day1" / "x.mov")
    settle(scan)
    woke = []
    srv = make_server(App(store, s, lambda: None, lambda: {}, lambda: woke.append(1), scan.lib), "secret", "127.0.0.1", 0)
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
            assert r.status == 200 and b"CampMemories.ai Server" in r.read()
        assert call("GET", "/api/clips?order=newest")[1]["clips"][0]["paths"][0]["rel"] == "day1/x.mov"
        assert call("GET", "/api/status", token="wrong")[0] == 401
        assert call("GET", "/api/browse")[1]["roots"] == [{"name": "Footage", "found": True, "writable": True,
                                                           "pooled": False, "clips": 1, "pooled_clips": 0, "indexed": 0,
                                                           "ready": 0, "seconds": 2}]
        top = call("GET", "/api/browse?root=Footage")[1]
        assert top["folders"][0]["name"] == "day1" and top["folders"][0]["clips"] == 1
        files = call("GET", "/api/browse?root=Footage&path=day1")[1]["files"]
        assert files[0]["state"] == "not in pool"
        assert call("GET", "/api/browse?root=Footage&path=../..")[0] == 400
        assert call("POST", "/api/pool", {"root": "Footage", "paths": ["nope"]})[0] == 404
        assert call("POST", "/api/pool", {"root": "Footage", "paths": ["day1"]})[1]["queued"] == 1
        code, st = call("GET", "/api/status")
        assert code == 200 and st["catalog"]["clips"] == 1 and st["catalog"]["jobs"]["queued"] == 1
        assert st["catalog"]["pool"] == {"clips": 1, "indexed": 0}
        code, got = call("POST", "/api/jobs/claim", {"worker": "mac", "kinds": ["index"]})
        job = got["job"]
        assert job["kind"] == "index" and job["paths"][0] == {"root": "Footage", "rel": "day1/x.mov"}
        assert call("GET", "/api/browse?root=Footage&path=day1")[1]["files"][0]["state"] == "indexing"
        assert call("POST", f"/api/jobs/{job['id']}/heartbeat", {"worker": "mac"})[0] == 200
        req = urllib.request.Request(f"{base}/api/clips/{job['fp']}/proxy", method="PUT", data=b"proxy-bytes",
                                     headers={"Authorization": "Bearer secret"})
        with urllib.request.urlopen(req) as r:
            assert r.status == 200
        assert (footage / "day1" / ".cc-index" / "x.mov.proxy.mp4").read_bytes() == b"proxy-bytes"
        assert call("POST", f"/api/jobs/{job['id']}/complete", {"worker": "intruder"})[0] == 409
        code, done = call("POST", f"/api/jobs/{job['id']}/complete",
                          {"worker": "mac", "results": {"describe": {"version": "d1", "data": []}, "moments": {"version": "1", "data": {"n": 3}}}})
        assert code == 200 and done["sidecars_written"] == 1
        side = json.loads((footage / "day1" / ".cc-index" / "x.mov.json").read_text())
        assert side["fp"] == job["fp"] and side["proxy"] == "x.mov.proxy.mp4"
        assert side["results"]["moments"]["data"] == {"n": 3}
        assert call("GET", "/api/browse?root=Footage&path=day1")[1]["files"][0]["state"] == "indexed"
        assert call("GET", f"/api/clips/{job['fp']}/results/moments")[1]["data"] == {"n": 3}
        assert call("PUT", f"/api/clips/{job['fp']}/results/notes", {"version": "1", "data": "hi"})[0] == 200
        assert call("GET", "/api/clips/" + "0" * 24)[0] == 404
        assert call("POST", "/api/jobs/claim", {"worker": "mac"})[1]["job"] is None
        assert call("POST", "/api/wake", {})[0] == 200 and woke == [1]
        assert call("PUT", "/api/status")[0] == 405
    finally:
        srv.shutdown()


@pytest.mark.skipif(not os.environ.get("CAMPMEMORIES_CONTAINER_URL"), reason="only against a running container")
def test_running_container():
    """CI starts the Docker image with a test clip mounted and points this test at it."""
    url, token = os.environ["CAMPMEMORIES_CONTAINER_URL"], os.environ["CAMPMEMORIES_CONTAINER_TOKEN"]
    req = urllib.request.Request(url + "/api/status", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req) as r:
        st = json.loads(r.read())
    assert st["catalog"]["clips"] >= 1 and st["nas"]["transcodes"] is False


def test_every_mapped_share_is_watched(tmp_path):
    for name in ("Footage", "Camp2027", "@eaDir"):
        (tmp_path / "footage" / name).mkdir(parents=True)
    s = Settings.from_env({"CAMPMEMORIES_FOOTAGE": str(tmp_path / "footage" / "*"), "CAMPMEMORIES_DATA": str(tmp_path / "d")})
    assert [p.name for p in s.roots()] == ["Camp2027", "Footage"]


# --- the pool and the .cc-index folders ---------------------------------------------------------

def originals(footage: Path) -> dict[str, bytes]:
    """Every file outside .cc-index folders, with its full contents."""
    return {str(p.relative_to(footage)): p.read_bytes() for p in footage.rglob("*")
            if p.is_file() and ".cc-index" not in p.parts}


def index(store, worker="mac", now=50.0, data=None):
    """Play the Mac: claim the next index job and send back results."""
    job = store.claim(worker, 100, now, ["index"])
    store.complete(job["id"], worker, {"describe": {"version": "d1", "data": []}, "moments": {"version": "m4", "data": data or [1]}}, now + 1)
    return job


def test_only_pooled_clips_are_queued_and_folders_take_new_arrivals(env):
    footage, s, store, scan = env
    make_clip(footage / "day1" / "a.mov"); make_clip(footage / "day2" / "b.mov", color="blue")
    settle(scan)
    assert store.jobs() == [] and store.counts()["clips"] == 2
    scan.lib.add_to_pool("Footage", ["day1"], 20.0)
    (job,) = store.jobs()
    assert store.pooled_paths(job["fp"]) == [{"root": "Footage", "rel": "day1/a.mov"}]
    make_clip(footage / "day1" / "late.mov", color="green")       # copied in later: joins because day1 is pooled
    make_clip(footage / "day2" / "late.mov", color="yellow")      # day2 isn't pooled
    settle(scan, 30.0)
    assert len(store.jobs("queued")) == 2
    assert store.pool_add("Footage", ["day1"], 50.0) == 0           # adding again queues nothing twice
    scan.lib.remove_from_pool("Footage", ["day1"], 60.0)
    assert store.jobs("queued") == []
    with pytest.raises(LibraryError):
        scan.lib.add_to_pool("Footage", ["../outside"], 70.0)


def test_indexing_always_runs_before_edits(env):
    footage, s, store, scan = env
    edit = store.add_job("edit", None, {"length": 60}, 1.0)          # asked for first
    make_clip(footage / "a.mov")
    settle(scan)
    scan.lib.add_to_pool("Footage", [""], 20.0)
    assert store.claim("mac", 100, 30)["kind"] == "index"
    assert store.claim("mac", 100, 31)["id"] == edit


def test_cc_index_folders_never_touch_the_originals(env):
    footage, s, store, scan = env
    make_clip(footage / "day1" / "a.mov"); make_clip(footage / "day1" / "b.mov", color="blue")
    (footage / "day1" / "notes.txt").write_text("keep me")
    before = originals(footage)
    settle(scan)
    scan.lib.add_to_pool("Footage", ["day1"], 20.0)
    for _ in range(2):
        job = index(store)
        scan.lib.put_proxy(job["fp"], __import__("io").BytesIO(b"p" * 5000), 5000, 60.0)
        assert scan.lib.write_sidecars(job["fp"], 60.0) == 1
    shutil.copytree(footage / "day1", footage / "copy", ignore=shutil.ignore_patterns(".cc-index"))
    settle(scan, 100.0)
    assert store.jobs("queued") == []                               # the copy is known: nothing to index
    scan.lib.add_to_pool("Footage", ["copy"], 120.0)                 # written from the catalog, no Mac needed
    assert sorted(p.name for p in (footage / "copy" / ".cc-index").iterdir()) == \
        ["a.mov.json", "a.mov.proxy.mp4", "b.mov.json", "b.mov.proxy.mp4"]
    after = originals(footage)
    assert {k: v for k, v in after.items() if not k.startswith("copy/")} == before
    new = {p.relative_to(footage) for p in footage.rglob("*") if p.is_file()} - {Path(k) for k in after}
    assert new and all(p.parent.name == ".cc-index" for p in new)     # every file CampMemories.ai made is in .cc-index
    assert not any(p.name.startswith(".tmp-") for p in footage.rglob("*"))


def test_old_sherpa_folders_are_renamed_and_still_read(env, tmp_path):
    """Before the rename to CampMemories.ai the hidden folder was `.sherpa`: the scan renames it, touching
    nothing else, and its results are read as before. A read-only share keeps the old folder and still reads it."""
    footage, s, store, scan = env
    make_clip(footage / "day1" / "a.mov")
    before = originals(footage)
    settle(scan)
    scan.lib.add_to_pool("Footage", ["day1"], 20.0)
    job = index(store)
    scan.lib.put_proxy(job["fp"], __import__("io").BytesIO(b"p" * 5000), 5000, 60.0)
    assert scan.lib.write_sidecars(job["fp"], 60.0) == 1
    side = footage / "day1" / ".cc-index"
    data = json.loads((side / "a.mov.json").read_text())
    data["sherpa"] = data.pop("cc_index")                        # as the old version wrote it
    (side / "a.mov.json").write_text(json.dumps(data))
    side.rename(footage / "day1" / ".sherpa")
    assert sidecar.read_json(footage, "day1/a.mov") and sidecar.proxy_path(footage, "day1/a.mov")  # read-only case
    settle(scan, 100.0)
    assert not (footage / "day1" / ".sherpa").exists()
    assert sorted(p.name for p in side.iterdir()) == ["a.mov.json", "a.mov.proxy.mp4"]
    assert originals(footage) == before
    assert sidecar.read_json(footage, "day1/a.mov")["fp"] == job["fp"]
    (footage / "day1" / ".sherpa").mkdir()                       # both there: leave both alone
    assert not sidecar.rename_old(footage / "day1") and side.is_dir()
    old = Settings.from_env({"SHERPA_WAKE_AT": "22:15", "SHERPA_DATA": str(tmp_path), "CAMPMEMORIES_PORT": "9000",
                             "SHERPA_PORT": "8000"})
    assert old.wake_at == "22:15" and old.data == tmp_path and old.port == 9000   # an old compose.yaml still works


def test_sidecar_writer_refuses_anything_outside_cc_index(tmp_path):
    root = tmp_path / "Footage"; (root / "day").mkdir(parents=True)
    (root / "day" / "a.mov").write_bytes(b"original")
    for bad in ("../a.mov", "/etc/passwd", "day/../../x.mov", "", "day/./a.mov"):
        with pytest.raises(sidecar.SidecarError):
            sidecar.write_json(root, bad, "f" * 24, {})
    outside = tmp_path / "elsewhere"; outside.mkdir()
    (root / "day" / ".cc-index").symlink_to(outside)                   # a planted link must not be followed
    with pytest.raises(sidecar.SidecarError):
        sidecar.write_json(root, "day/a.mov", "f" * 24, {})
    assert list(outside.iterdir()) == [] and (root / "day" / "a.mov").read_bytes() == b"original"


def test_new_catalog_reads_results_back_from_cc_index_folders(env, tmp_path):
    footage, s, store, scan = env
    make_clip(footage / "day1" / "a.mov")
    settle(scan)
    scan.lib.add_to_pool("Footage", ["day1"], 20.0)
    index(store, data=[7, 8])
    scan.lib.write_sidecars(store.clips()[0]["fp"], 60.0)
    s2 = Settings(footage=[footage], data=tmp_path / "data2", settle_s=10)   # a new server, empty catalog
    store2 = Store(s2.db_path)
    lib2 = Library(store2, s2)
    scan2 = Scanner(store2, s2, lib2.adopt)
    scan2.lib = lib2
    settle(scan2, 100.0)
    lib2.add_to_pool("Footage", ["day1"], 120.0)
    assert store2.jobs() == [] and store2.result(store2.clips()[0]["fp"], "moments")["data"] == [7, 8]
    # A catalog that knew the clip but never indexed it also takes the results, when the file turns up again
    s3 = Settings(footage=[footage], data=tmp_path / "data3", settle_s=10)
    store3 = Store(s3.db_path)
    other = tmp_path / "Elsewhere"; other.mkdir()
    shutil.copy2(footage / "day1" / "a.mov", other / "a.mov")
    Scanner(store3, Settings(footage=[other], data=s3.data, settle_s=10)).scan_all(0.0)
    lib3 = Library(store3, s3)
    settle(Scanner(store3, s3, lib3.adopt), 200.0)
    assert store3.is_indexed(store3.clips()[0]["fp"])
    # ...and when the file was already listed before its .cc-index folder appeared (an upgraded catalog)
    s4 = Settings(footage=[footage], data=tmp_path / "data4", settle_s=10)
    store4 = Store(s4.db_path)
    hidden = footage / "day1" / ".cc-index"
    hidden.rename(footage / "day1" / ".cc-index-away")
    settle(Scanner(store4, s4), 300.0)                              # listed, no .cc-index to read yet
    (footage / "day1" / ".cc-index-away").rename(hidden)
    lib4 = Library(store4, s4)
    lib4.add_to_pool("Footage", ["day1"], 400.0)
    assert store4.jobs() == [] and store4.is_indexed(store4.clips()[0]["fp"])


def test_read_only_share_keeps_results_in_the_catalog(env):
    footage, s, store, scan = env
    make_clip(footage / "a.mov")
    settle(scan)
    scan.lib.add_to_pool("Footage", [""], 20.0)
    footage.chmod(0o555)
    try:
        job = index(store)
        assert scan.lib.write_sidecars(job["fp"], 60.0) == 0
        with pytest.raises(LibraryError):
            scan.lib.put_proxy(job["fp"], __import__("io").BytesIO(b"x"), 1, 60.0)
        assert store.is_indexed(job["fp"]) and "can't write .cc-index" in store.problems()[0]["error"]
        assert scan.lib.browse("Footage", "")["writable"] is False
    finally:
        footage.chmod(0o755)


def test_old_catalog_drops_automatic_jobs(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "c.sqlite")
    db.executescript("""CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO meta VALUES ('schema_version', '1');
        CREATE TABLE jobs (id INTEGER PRIMARY KEY, kind TEXT, fp TEXT, state TEXT, attempts INTEGER DEFAULT 0,
            worker TEXT, lease_until REAL, created REAL, updated REAL, error TEXT);
        INSERT INTO jobs (kind, fp, state) VALUES ('analyze', 'a', 'queued'), ('analyze', 'b', 'done');""")
    db.commit(); db.close()
    store = Store(tmp_path / "c.sqlite")
    assert [(j["kind"], j["fp"], j["state"]) for j in store.jobs()] == [("index", "b", "done")]


def test_live_status_reports_and_speed_test(env):
    footage, s, store, scan = env
    make_clip(footage / "day1" / "x.mov")
    settle(scan)
    app = App(store, s, lambda: None, lambda: {"last_scan": {"at": "2026-12-05T10:00:00", "folders": []}}, None, scan.lib)
    srv = make_server(app, "secret", "127.0.0.1", 0)
    view = make_server(app, "secret", "127.0.0.1", 0, view_only=True)
    for x in (srv, view):
        threading.Thread(target=x.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    vbase = f"http://127.0.0.1:{view.server_address[1]}"

    def call(method, url, body=None, token="secret", raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(url, method=method, data=data, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    try:
        live = json.loads(call("GET", base + "/api/live")[1])
        assert live["macs"] == [] and "No Mac has reported" in live["problems"][0]["text"]
        assert live["ingest"]["clips"] == 1 and live["server"]["last_scan"] == "2026-12-05T10:00:00"
        assert call("GET", base + "/api/live", token="wrong")[0] == 401

        assert call("POST", base + "/api/pool", {"root": "Footage", "paths": ["day1"]})[0] == 200
        job = json.loads(call("POST", base + "/api/jobs/claim", {"worker": "mac"})[1])["job"]
        report = {"worker": "mac", "status": "indexing", "version": "0.1.0",
                  "job": {"id": job["id"], "clip": "Footage/day1/x.mov", "stage": "analyzing", "since": 1.0},
                  "mac": {"disk_free_gb": 120}, "link": {"rtt_ms": 0.8},
                  "samples": [{"kind": "rtt_ms", "value": 0.8}, {"kind": "down_mbps", "value": 940},
                              {"kind": "bogus", "value": 1}, {"kind": "up_mbps", "value": "nan"}]}
        assert call("POST", base + "/api/workers/report", report)[0] == 200
        assert call("POST", base + "/api/workers/report", {"status": "x"})[0] == 400       # needs worker
        live = json.loads(call("GET", base + "/api/live")[1])
        (mac,) = live["macs"]
        assert mac["online"] and mac["status"] == "indexing" and mac["mac"]["disk_free_gb"] == 120
        assert [p[1] for p in live["link"]["rtt_ms"]] == [0.8] and live["link"]["up_mbps"] == []
        (running,) = live["ingest"]["running"]
        assert running["clip"] == "Footage/day1/x.mov" and running["stage"] == "analyzing"
        assert not any("reported" in p["text"] for p in live["problems"])

        # A Mac that stops reporting shows as offline.
        store.report_worker("old-mac", {"status": "idle"}, [], 1.0)
        live = json.loads(call("GET", base + "/api/live")[1])
        assert [m["online"] for m in live["macs"]] == [True, False]
        assert any("old-mac hasn't reported" in p["text"] for p in live["problems"])
        store.report_worker("mac", {"status": "stopped"}, [], __import__("time").time())
        live = json.loads(call("GET", base + "/api/live")[1])
        assert not live["macs"][0]["online"] and any("mac stopped its worker" in p["text"] for p in live["problems"])

        # Speed test: bytes down, bytes up, nothing kept.
        code, got = call("GET", base + "/api/speedtest?bytes=3000000")
        assert code == 200 and len(got) == 3_000_000
        code, got = call("PUT", base + "/api/speedtest", raw=b"x" * 2_000_000)
        assert code == 200 and json.loads(got)["bytes"] == 2_000_000
        assert call("GET", base + "/api/speedtest?bytes=3000000", token="")[0] == 401
        assert len(call("GET", base + "/api/speedtest?bytes=999999999999")[1]) == 64 * 1024 * 1024

        # Both ports serve the live page and the mesh view (the view port opens on the mesh); only the view
        # port serves their data without a token.
        for url in (base + "/live", vbase + "/live"):
            code, page = call("GET", url, token="")
            assert code == 200 and b"CampMemories.ai Live" in page
        for url in (base + "/mesh", vbase + "/", vbase + "/mesh"):
            code, page = call("GET", url, token="")
            assert code == 200 and b"The mesh view (/mesh)" in page
        # The web app manifest and the logo's icons need no token on either port (the icons are there only in a
        # build made with the logo; the manifest lists just the ones it has). Home Screen opens the mesh view.
        for b in (base, vbase):
            code, got = call("GET", b + "/manifest.webmanifest", token="")
            man = json.loads(got)
            assert code == 200 and man["start_url"] == "/mesh" and man["display"] == "standalone"
            for icon in man["icons"]:
                code, png = call("GET", b + icon["src"], token="")
                assert code == 200 and png[:8] == b"\x89PNG\r\n\x1a\n"
        assert call("GET", base + "/nothing.png", token="")[0] == 401        # anything else still needs the token
        code, got = call("GET", vbase + "/api/live", token="")
        assert code == 200 and json.loads(got)["macs"][0]["name"] == "mac"
        # ...and nothing else: no catalog, no queue, no writes, no speed test, even with the token.
        for path in ("/api/status", "/api/clips", "/api/jobs", "/api/speedtest", "/api/browse"):
            assert call("GET", vbase + path)[0] == 404
        for method, path in (("POST", "/api/jobs/claim"), ("POST", "/api/workers/report"), ("POST", "/api/wake"),
                             ("POST", "/api/workers/forget"), ("POST", "/api/workers/label"),
                             ("POST", "/api/workers/pause"), ("POST", "/api/workers/stop"),
                             ("PUT", "/api/speedtest"), ("POST", "/api/pool")):
            assert call(method, vbase + path, {"worker": "x"})[0] == 405
    finally:
        srv.shutdown()
        view.shutdown()


def test_view_port_settings():
    s = Settings.from_env({"CAMPMEMORIES_VIEW_PORT": "8751"})
    assert s.view_port == 8751 and s.view_host == "127.0.0.1"
    assert Settings.from_env({}).view_port == 0
    with pytest.raises(ValueError):
        Settings.from_env({"CAMPMEMORIES_VIEW_PORT": "8750"})


def test_old_link_samples_are_dropped(tmp_path):
    store = Store(tmp_path / "c.sqlite")
    store.report_worker("mac", {}, [("rtt_ms", 1.0)], 1000.0)
    store.report_worker("mac", {}, [("rtt_ms", 2.0)], 1000.0 + 8 * 86400)
    assert [x["value"] for x in store.speeds(0)] == [2.0]


def test_edit_queue_variants_music_and_outputs(env):
    footage, s, store, scan = env
    make_clip(footage / "day1" / "a.mov")
    make_clip(footage / "day2" / "b.mov", color="blue")
    settle(scan)
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    srv = make_server(app, "secret", "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(method, path, body=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(base + path, method=method, data=data, headers={"Authorization": "Bearer secret"})
        try:
            with urllib.request.urlopen(req) as r:
                b = r.read()
                return r.status, (json.loads(b) if r.headers.get("Content-Type") == "application/json" else b)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    try:
        assert call("POST", "/api/pool", {"root": "Footage", "paths": ["day1", "day2"]})[1]["queued"] == 2
        assert call("POST", "/api/edits", {"title": "", "length": 60})[0] == 400
        assert call("POST", "/api/edits", {"title": "x", "variants": 9})[0] == 400
        assert call("POST", "/api/edits", {"title": "x", "sources": [{"root": "Nope", "path": ""}]})[0] == 400
        assert call("POST", "/api/edits", {"title": "x", "music": "0123456789abcdef.mp3"})[0] == 400
        assert call("PUT", "/api/music?name=song.exe", raw=b"x")[0] == 400
        assert call("POST", "/api/edits", {"title": "x", "edit_for": "square"})[0] == 400
        assert call("POST", "/api/edits", {"title": "x", "interpreter": "gpt"})[0] == 400

        code, m = call("PUT", "/api/music?name=Camp%20Song.mp3", raw=b"ID3-fake-track")
        assert code == 200 and m == {"id": "Camp Song.mp3", "name": "Camp Song", "bytes": 14, "existing": False}
        assert call("GET", "/api/music/Camp%20Song.mp3")[1] == b"ID3-fake-track"
        again = call("PUT", "/api/music?name=other.mp3", raw=b"ID3-fake-track")[1]       # the same song: no copy
        assert again["id"] == "Camp Song.mp3" and again["existing"] is True
        assert call("GET", "/api/music")[1]["tracks"] == [{"id": "Camp Song.mp3", "name": "Camp Song", "bytes": 14}]
        assert call("GET", "/api/music/..%2Fc.sqlite")[0] == 404
        assert call("GET", "/api/endcards/..%2Ftoken.txt")[0] == 404
        card = make_card(footage.parent / "card.mov").read_bytes()
        assert call("PUT", "/api/endcards?name=My%20Logo.mov", raw=card)[1]["id"] == "My Logo.mov"
        assert call("GET", "/api/endcards/My%20Logo.mov")[1] == card
        week = call("POST", "/api/edits", {"title": "Week", "length": 45, "variants": 3, "music": m["id"],
                                           "music_name": "Camp Song.mp3", "edit_for": "vertical", "export_both": True,
                                           "sources": [{"root": "Footage", "path": "day1"}]})[1]
        dock = call("POST", "/api/edits", {"title": "Dock", "variants": 2, "interpreter": "model", "prompt": "the dock"})[1]
        assert len(week["jobs"]) == 3 and len(dock["jobs"]) == 2

        # Indexing first, then every video's A before any B.
        order = []
        while True:
            job = call("POST", "/api/jobs/claim", {"worker": "mac", "kinds": ["index", "edit"]})[1]["job"]
            if job is None:
                break
            if job["kind"] == "index":
                call("POST", f"/api/jobs/{job['id']}/complete",
                     {"worker": "mac", "results": {"describe": {"version": "d1", "data": []}, "moments": {"version": "1", "data": []}}})
                order.append("index")
                continue
            p = job["params"]
            order.append(p["title"] + p["variant"])
            names = sorted(c["paths"][0]["rel"] for c in job["clips"])
            assert all(c["drone"] is False for c in job["clips"])      # the Mac hears which clips are drone footage
            assert isinstance(job["recent"], list) and job["proxies_left_out"] == 0
            assert names == (["day1/a.mov"] if p["title"] == "Week" else ["day1/a.mov", "day2/b.mov"])
            if p["title"] == "Week":
                assert p["music"] == "Camp Song.mp3" and p["music_rev"].startswith("14-") and p["length"] == 45
                assert p["edit_for"] == "vertical" and p["export_both"] is True and p["interpreter"] == "simple"
                assert "keyword_counts" not in job
            else:
                assert p["edit_for"] == "horizontal" and p["export_both"] is False
                assert p["interpreter"] == "model" and isinstance(job["keyword_counts"], list)  # for the model
            if p["title"] + p["variant"] == "DockB":
                call("POST", f"/api/jobs/{job['id']}/fail", {"worker": "mac", "error": "no usable moments"})
                continue
            out = {"edit": {"version": "1", "data": {"folder": f"{p['title']} {p['variant']}", "clips": 4, "length": 44.5}}}
            assert call("POST", f"/api/jobs/{job['id']}/complete", {"worker": "mac", "results": out})[0] == 200
        assert order == ["index", "index", "WeekA", "DockA", "WeekB", "DockB", "DockB", "WeekC"]  # a retried B is still round B

        edits = call("GET", "/api/edits")[1]["edits"]
        assert [e["title"] for e in edits] == ["Dock", "Week"]
        assert (edits[1]["edit_for"], edits[1]["export_both"]) == ("vertical", True)
        assert (edits[0]["edit_for"], edits[0]["export_both"]) == ("horizontal", False)
        week_v = edits[1]["variants"]
        assert [v["variant"] for v in week_v] == ["A", "B", "C"] and all(v["state"] == "done" for v in week_v)
        assert week_v[0]["output"]["edit"]["data"]["folder"] == "Week A" and week_v[0]["seed"] == 0
        assert len({v["seed"] for v in week_v}) == 3
        dock_b = edits[0]["variants"][1]
        assert dock_b["state"] == "review" and dock_b["error"] == "no usable moments"
        # A failed edit is in the one Needs a look list, by name, and the live page names it and links there
        review = call("GET", "/api/jobs?state=review")[1]["jobs"]
        assert [(j["kind"], j["title"]) for j in review] == [("edit", "Dock (B)")] and review[0]["reason"]
        live = call("GET", "/api/live")[1]
        assert live["review"] == 1
        p = next(p for p in live["problems"] if "failed twice" in p["text"])
        assert p["text"] == "1 edit of Dock failed twice and need a look." and p["link"]["href"] == "/#needs-a-look"
        assert call("POST", f"/api/jobs/{dock_b['id']}/cancel")[0] == 200
        assert len(call("GET", "/api/edits")[1]["edits"][0]["variants"]) == 1
        assert call("POST", f"/api/jobs/{week_v[0]['id']}/cancel")[0] == 404      # finished: nothing to cancel
        assert store.results_for(store.clips()[0]["fp"]).get("edit") is None        # edits never land on a clip

        # Two Macs: B waits until A is finished, then hears which moments A used.
        call("POST", "/api/edits", {"title": "Lake", "variants": 2})
        a = call("POST", "/api/jobs/claim", {"worker": "mac1", "kinds": ["edit"]})[1]["job"]
        assert a["params"]["variant"] == "A" and a["earlier"] == []
        assert call("POST", "/api/jobs/claim", {"worker": "mac2", "kinds": ["edit"]})[1]["job"] is None
        uses = [["f" * 24, 1.5, 3.0], ["f" * 24, 9.0, 11.25]]
        call("POST", f"/api/jobs/{a['id']}/complete", {"worker": "mac1", "results": {"edit": {"version": "1",
             "data": {"folder": "Lake A", "clips": 2, "length": 3.75, "uses": uses}}}})
        b = call("POST", "/api/jobs/claim", {"worker": "mac2", "kinds": ["edit"]})[1]["job"]
        assert b["params"]["variant"] == "B" and b["earlier"] == [{"variant": "A", "uses": uses}]
    finally:
        srv.shutdown()


def test_drone_clips_are_found_from_their_metadata(env):
    from campmemories_server.media import is_drone
    neo = {"format": {"tags": {"major_brand": "isom"}},
           "streams": [{"tags": {"encoder": "DJI NEO", "handler_name": "VideoHandler"}}, {"tags": {"handler_name": "DJI meta"}}]}
    osmo = {"format": {"tags": {}}, "streams": [{"tags": {"encoder": "DJI OsmoAction4"}}]}
    gopro = {"format": {"tags": {}}, "streams": [{"tags": {"encoder": "GoPro H.265 encoder"}}]}
    assert is_drone(neo) and not is_drone(osmo) and not is_drone(gopro)

    footage, s, store, scan = env
    make_clip(footage / "day1" / "a.mov")
    p = footage / "air" / "renamed_2026-07-09-ES_0001.mp4"   # renamed: only the metadata says it's a drone
    p.parent.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x180:d=2", "-c:v", "mpeg4",
                    "-metadata:s:v", "encoder=DJI NEO", "-metadata:s:v", "handler_name=DJI meta", str(p)], check=True)
    settle(scan)
    fps = {c["paths"][0]["rel"]: c["fp"] for c in store.clips()}
    assert store.drone_fps(list(fps.values())) == {fps["air/renamed_2026-07-09-ES_0001.mp4"]}

    # Clips found before drone detection existed are read again at the next scan
    with store.write() as db:
        db.execute("UPDATE clips SET probe=json_remove(probe, '$.drone')")
    assert len(store.probes_missing("drone", 10)) == 2
    scan.scan_all(20.0)
    assert store.probes_missing("drone", 10) == [] and len(store.drone_fps(list(fps.values()))) == 1


def test_drone_limit_default_and_claim(env):
    footage, s, store, scan = env
    make_clip(footage / "day1" / "a.mov")
    settle(scan)
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    store.pool_add("Footage", [""], 0.0)
    assert app.settings_get({}, {})["drone_default"] == {"unit": "pct", "value": 20.0}
    app.add_edit({}, {"title": "Default", "length": 30})
    assert app.settings_set({}, {"drone_default": {"unit": "min", "value": 1.5}})["drone_default"]["unit"] == "min"
    app.add_edit({}, {"title": "Saved default", "length": 30})
    app.add_edit({}, {"title": "No limit", "length": 30, "drone_max": None})
    for bad in ({"unit": "pct", "value": 140}, {"unit": "hours", "value": 1}, {"unit": "min", "value": "x"}):
        with pytest.raises(Exception):
            app.add_edit({}, {"title": "Bad", "drone_max": bad})
    got = {j["params"]["title"]: j["params"]["drone_max"] for j in
           (dict(r, params=json.loads(r["params"])) for r in store.edit_jobs())}
    assert got == {"Default": {"unit": "pct", "value": 20.0}, "Saved default": {"unit": "min", "value": 1.5},
                   "No limit": None}


def test_video_sources_show_and_use_only_pooled_footage(env):
    footage, s, store, scan = env
    make_clip(footage / "day1" / "a.mov")
    make_clip(footage / "day1" / "b.mov", color="blue")
    make_clip(footage / "day2" / "c.mov", color="green")
    settle(scan)
    lib = scan.lib
    lib.add_to_pool("Footage", ["day1/a.mov"], 20.0)
    assert [r["name"] for r in lib.browse(None, None, pooled_only=True)["roots"]] == ["Footage"]
    top = lib.browse("Footage", "", pooled_only=True)
    assert [f["name"] for f in top["folders"]] == ["day1"]                     # day2 has nothing pooled
    assert top["folders"][0]["pooled_clips"] == 1 and top["folders"][0]["ready"] == 0
    assert [f["name"] for f in lib.browse("Footage", "day1", pooled_only=True)["files"]] == ["a.mov"]
    assert len(lib.browse("Footage", "day1")["files"]) == 2                   # Add footage still shows everything

    for fp in [c["fp"] for c in store.clips()]:                               # all three indexed
        store.put_results(fp, {"describe": {"version": "d1", "data": []}, "moments": {"version": "1", "data": []}}, 30.0)
    assert lib.browse("Footage", "", pooled_only=True)["folders"][0]["ready"] == 1
    used = store.indexed_clips_under([{"root": "Footage", "path": "day1"}, {"root": "Footage", "path": "day2"}])
    assert [p[0]["rel"] for p in used.values()] == ["day1/a.mov"]            # indexed but not pooled: left out


XMP_PACKET = (b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
              b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
              b'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="4">'
              b'<dc:subject><rdf:Bag><rdf:li>Color War</rdf:li><rdf:li>Lake</rdf:li></rdf:Bag></dc:subject>'
              b'</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>')


def _box(kind: bytes, payload: bytes) -> bytes:
    import struct
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def tag_like_media_sherpa(path: Path) -> None:
    """Add XMP where CC Media Sherpa (and Adobe) put it: a top-level uuid box in an MP4; moov/udta/XMP_ in a MOV
    (here the moov is the last box, so growing it moves no picture data)."""
    import struct
    from campmemories_server.media import XMP_UUID
    data = path.read_bytes()
    if path.suffix.lower() == ".mp4":
        path.write_bytes(data + _box(b"uuid", XMP_UUID + XMP_PACKET))
        return
    pos, last = 0, None
    while pos < len(data):
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        last = (pos, size, kind)
        pos += size
    mpos, msize, kind = last
    assert kind == b"moov"
    moov = data[mpos + 8:mpos + msize]
    xmp = _box(b"XMP_", XMP_PACKET)
    out, p, found = b"", 0, False
    while p < len(moov):
        size, k = struct.unpack(">I4s", moov[p:p + 8])
        child = moov[p:p + size]
        if k == b"udta":
            child = _box(b"udta", child[8:] + xmp)
            found = True
        out += child
        p += size
    if not found:
        out += _box(b"udta", xmp)
    path.write_bytes(data[:mpos] + _box(b"moov", out))


def test_keywords_and_stars_from_media_sherpa(tmp_path):
    from campmemories_server.media import probe, read_xmp
    for name in ("a.mp4", "b.mov"):
        clip = make_clip(tmp_path / name)
        assert read_xmp(clip) == {"keywords": [], "stars": None}
        tag_like_media_sherpa(clip)
        info = probe(clip)                                          # still a valid clip to ffprobe
        assert info["duration"] > 1 and info["xmp"] == {"keywords": ["Color War", "Lake"], "stars": 4}
    side = make_clip(tmp_path / "c.mts")                            # can't hold XMP: a sidecar beside it
    (tmp_path / "c.xmp").write_bytes(XMP_PACKET.replace(b'xmp:Rating="4"', b''))
    assert read_xmp(side) == {"keywords": ["Color War", "Lake"], "stars": None}


def test_edits_use_keywords_and_skip_rejects(env):
    footage, s, store, scan = env
    tagged = make_clip(footage / "tagged.mp4")
    tag_like_media_sherpa(tagged)                                  # Color War, Lake, 4 stars
    rejected = make_clip(footage / "rejected.mp4", color="green")
    tag_like_media_sherpa(rejected)
    data = rejected.read_bytes()
    rejected.write_bytes(data.replace(b'xmp:Rating="4"', b'xmp:Rating="-1"'))   # same length: still a valid box
    make_clip(footage / "plain.mp4", color="blue")
    settle(scan)
    scan.lib.add_to_pool("Footage", [""], 20.0)
    while (j := store.claim("mac", 100, 30)) is not None:
        store.complete(j["id"], "mac", {"describe": {"version": "d1", "data": []}, "moments": {"version": "1", "data": []}}, 31)
    assert store.keyword_counts() == [{"name": "Color War", "clips": 2}, {"name": "Lake", "clips": 2}]
    files = {f["name"]: f for f in scan.lib.browse("Footage", "")["files"]}
    assert files["tagged.mp4"]["keywords"] == ["Color War", "Lake"] and files["tagged.mp4"]["stars"] == 4
    assert files["plain.mp4"]["keywords"] == [] and files["plain.mp4"]["stars"] is None

    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    with pytest.raises(Exception):
        app.add_edit({}, {"title": "x", "keywords": "Color War"})          # must be a list
    app.add_edit({}, {"title": "War", "keywords": [" color war "]})
    app.add_edit({}, {"title": "All"})
    app.add_edit({}, {"title": "Only", "prompt": "start on the lake, then only #COLOR_war, lots of #lake"})
    clips = {}
    while (r := app.claim({}, {"worker": "mac", "kinds": ["edit"]})["job"]) is not None:
        clips[r["params"]["title"]] = {c["paths"][0]["rel"]: c for c in r["clips"]}
        store.complete(r["id"], "mac", {"edit": {"version": "1", "data": {}}}, 40)
    assert set(clips["War"]) == {"tagged.mp4"}                     # keyword match ignores case; the reject is out
    assert set(clips["All"]) == {"tagged.mp4", "plain.mp4"}
    assert clips["War"]["tagged.mp4"]["stars"] == 4 and clips["All"]["plain.mp4"]["keywords"] == []
    edits = {e["title"]: e for e in app.edits({}, {})["edits"]}
    assert edits["War"]["keywords"] == ["color war"]
    assert set(clips["Only"]) == {"tagged.mp4"} and edits["Only"]["keywords"] == ["color-war"]   # from "only #tag"


def test_only_tags_in_the_prompt():
    from campmemories_server.api import only_tags, tag_key
    assert tag_key("#Color  War") == tag_key("color-war") == tag_key("color_war") == "color-war"
    assert only_tags("start on #sunset, only #Waterfront #color-war. And only #lake; lots of #campfire") == [
        "waterfront", "color-war", "lake"]
    assert only_tags("lots of #lake, the only way") == [] and only_tags("") == []


FULL = {"can": {"speech": True, "vision": True, "describe": True, "subjects": True, "edits": True},
        "machine": {"chip": "Apple M4 Max"}}
NO_SPEECH = {"can": {"speech": False, "vision": True, "describe": False, "subjects": True, "edits": True},
             "machine": {"chip": "Intel"}}
INDEX_ONLY = {"can": {"speech": True, "vision": True, "describe": True, "subjects": True, "edits": False}}


def test_several_macs_each_get_only_jobs_they_can_do(env):
    footage, s, store, scan = env
    for i in range(3):
        make_clip(footage / "day1" / f"c{i}.mov", color=["red", "green", "blue"][i])
    settle(scan)
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    app.handle("POST", "/api/pool", {}, {"root": "Footage", "paths": ["day1"]})
    app.handle("POST", "/api/edits", {}, {"title": "Wide", "variants": 1})
    app.handle("POST", "/api/edits", {}, {"title": "Tall", "variants": 1, "edit_for": "vertical"})
    app.handle("POST", "/api/edits", {}, {"title": "Steered", "variants": 1, "prompt": "campfire"})

    def claim(worker, caps, kinds=("index", "edit")):
        return app.handle("POST", "/api/jobs/claim", {}, {"worker": worker, "kinds": list(kinds), "caps": caps})["job"]

    # A Mac without Whisper never indexes (clips are indexed once, for good), but takes an edit it can do,
    # even though indexing jobs are ahead of it in the queue.
    j = claim("intel-mac", NO_SPEECH)
    assert j["kind"] == "edit" and j["params"]["title"] == "Wide"
    # A Mac with no edits folder only indexes; a full one takes the next index job.
    assert claim("index-mac", INDEX_ONLY)["kind"] == "index"
    assert claim("studio", FULL)["kind"] == "index"
    # Vertical needs Apple Vision; a Prompt needs SigLIP. A Mac with neither gets nothing but plain edits.
    bare = {"can": {"speech": False, "vision": False, "subjects": False, "edits": True}}
    assert claim("bare-mac", bare) is None
    # An older worker that sends no caps takes anything, as before.
    assert claim("old-mac", None)["kind"] == "index"

    # The pages say what each Mac takes, and warn when waiting work has no Mac that can do it.
    for name, caps in (("intel-mac", NO_SPEECH), ("bare-mac", bare)):
        store.report_worker(name, {"status": "idle", "caps": caps}, [], __import__("time").time())
    live = app.handle("GET", "/api/live", {}, None)
    intel = next(m for m in live["macs"] if m["name"] == "intel-mac")
    assert intel["machine"]["chip"] == "Intel" and "indexing" not in intel["takes"]["yes"]
    assert intel["takes"]["no"][0]["needs"] == "describing shots (Qwen3-VL) and speech to text (Whisper)"
    assert "vertical edits" in intel["takes"]["yes"] and "edits with a Prompt" in intel["takes"]["yes"]
    # Tall and Steered are waiting, and intel-mac can take both: nothing to warn about.
    assert not any("edit(s) wait" in p["text"] for p in live["problems"])
    # No index job is waiting now (all three claimed), so no warning about indexing either.
    assert not any("indexing job(s) wait" in p["text"] for p in live["problems"])
    store.forget_worker("intel-mac")
    app.handle("POST", "/api/edits", {}, {"title": "Tall 2", "variants": 1, "edit_for": "vertical"})
    live = app.handle("GET", "/api/live", {}, None)
    (warn,) = [p for p in live["problems"] if "edit(s) wait" in p["text"]]
    assert warn["text"].startswith("3 edit(s) wait for a Mac with") and "Apple Vision" in warn["text"]
    st = app.handle("GET", "/api/status", {}, None)
    assert [w["name"] for w in st["workers"]] == ["bare-mac"] and st["workers"][0]["takes"]["yes"] == ["edits"]

    # Forgetting a Mac that's gone for good takes it off the pages; an unknown name is a 404.
    assert app.handle("POST", "/api/workers/forget", {}, {"worker": "bare-mac"}) == {"ok": True}
    with pytest.raises(Exception) as e:
        app.handle("POST", "/api/workers/forget", {}, {"worker": "bare-mac"})
    assert getattr(e.value, "status", None) == 404

    # The admin renames a Mac: the label shows on the pages, the computer name stays its identity, and the
    # label survives Forget so a returning Mac comes back named. Empty (or its own name) goes back to the name.
    store.report_worker("bare-mac", {"status": "idle"}, [], __import__("time").time())
    assert app.handle("POST", "/api/workers/label", {}, {"worker": "bare-mac", "label": "  Office   mini "}) == \
        {"ok": True, "label": "Office mini"}
    (m,) = app.handle("GET", "/api/live", {}, None)["macs"]
    assert (m["name"], m["label"]) == ("bare-mac", "Office mini")
    assert app.handle("GET", "/api/status", {}, None)["workers"][0]["label"] == "Office mini"
    store.forget_worker("bare-mac")
    store.report_worker("bare-mac", {"status": "idle"}, [], __import__("time").time())
    assert app.handle("GET", "/api/live", {}, None)["macs"][0]["label"] == "Office mini"
    with pytest.raises(Exception) as e:
        app.handle("POST", "/api/workers/label", {}, {"worker": "bare-mac", "label": "x" * 41})
    assert getattr(e.value, "status", None) == 400
    app.handle("POST", "/api/workers/label", {}, {"worker": "bare-mac", "label": "bare-mac"})
    assert app.handle("GET", "/api/live", {}, None)["macs"][0]["label"] is None


def test_mesh_reads_what_each_mac_is_doing():
    from campmemories_server.live import activity
    assert activity("idle", None) is None
    assert activity("indexing", {"stage": "speech to text"}) == "speech"
    assert activity("indexing", {"stage": "describing shots"}) == "describe"
    assert activity("indexing", {"stage": "reading pictures"}) == "picture"
    assert activity("indexing", {"stage": "making the proxy"}) == "proxy"
    assert activity("indexing", {"stage": "uploading the proxy"}) == "proxy"
    assert activity("exporting", {"stage": "planning and rendering"}) == "edit"
    assert activity("indexing", {"stage": "checking the file"}) == "work"


def test_index_needs_and_several_wake_addresses():
    assert Settings.from_env({}).index_needs == ("speech", "vision", "describe")
    assert Settings.from_env({"CAMPMEMORIES_INDEX_NEEDS": ""}).index_needs == ()
    assert Settings.from_env({"CAMPMEMORIES_INDEX_NEEDS": "Vision"}).index_needs == ("vision",)
    with pytest.raises(ValueError):
        Settings.from_env({"CAMPMEMORIES_INDEX_NEEDS": "speach"})
    s = Settings.from_env({"CAMPMEMORIES_MAC_ADDRESS": "aa:bb:cc:dd:ee:01, AA-BB-CC-DD-EE-02"})
    assert s.mac_addresses() == ["aa:bb:cc:dd:ee:01", "AA-BB-CC-DD-EE-02"]
    assert Settings.from_env({"CAMPMEMORIES_MAC_ADDRESS": "aa:bb:cc:dd:ee:01"}).mac_addresses() == ["aa:bb:cc:dd:ee:01"]
    with pytest.raises(ValueError):
        Settings.from_env({"CAMPMEMORIES_MAC_ADDRESS": "aa:bb:cc:dd:ee:01, not-a-mac"})


def test_stalled_jobs_go_to_another_mac(env):
    footage, s, store, scan = env
    jid = store.add_job("edit", None, {"title": "Stuck"}, 0)
    store.add_job("edit", None, {"title": "Later"}, 0)

    # A job whose Mac keeps checking in but makes no progress goes back to the queue, and not to that Mac
    j = store.claim("slow-mac", 600, 100)
    assert j["id"] == jid
    store.heartbeat(jid, "slow-mac", 600, 300, "5.1")
    store.heartbeat(jid, "slow-mac", 600, 500, "9.1")           # moved on: progress at 500
    store.heartbeat(jid, "slow-mac", 600, 1300, "9.1")          # same mark: no progress since 500
    assert store.release_stalled(1350, 900) == []               # 850 s: not yet
    assert store.release_stalled(1401, 900) == [{"id": jid, "worker": "slow-mac", "state": "queued"}]
    j = store.job(jid)
    assert j["state"] == "queued" and json.loads(j["skip"]) == ["slow-mac"] and "No progress on slow-mac" in j["error"]
    with pytest.raises(PermissionError):                       # its next heartbeat: 409, and the Mac drops it
        store.heartbeat(jid, "slow-mac", 600, 1402, "9.1")

    no_one_else = lambda row: False
    someone_else = lambda row: True
    later = store.claim("slow-mac", 600, 1410, others_can=someone_else)
    assert later["id"] == jid + 1                              # it gets other work, not the job it stalled on
    store.complete(later["id"], "slow-mac", {}, 1411)
    assert store.claim("slow-mac", 600, 1412, others_can=someone_else) is None
    assert store.claim("fast-mac", 600, 1420)["id"] == jid     # another Mac takes the stuck one
    store.hand_on(jid, 1430)                                   # from the page: hand it on again
    j = store.job(jid)
    assert j["state"] == "queued" and json.loads(j["skip"]) == ["slow-mac", "fast-mac"] and "page" in j["error"]
    with pytest.raises(PermissionError):
        store.hand_on(jid, 1431)                               # only a running job can be handed on

    # With no other Mac able to take it, a Mac it stalled on may have it again
    assert store.claim("slow-mac", 600, 1440, others_can=someone_else) is None
    assert store.claim("slow-mac", 600, 1450, others_can=no_one_else)["id"] == jid

    # An older worker sends no progress mark: every heartbeat counts, so it's never taken for stalled
    store.heartbeat(jid, "slow-mac", 600, 2000)
    store.heartbeat(jid, "slow-mac", 600, 2500)
    assert store.release_stalled(2600, 900) == []

    # Stalling three times holds it for a look; Try again clears the record
    for k in range(2):  # it stalled once already (handing on from the page doesn't count)
        t = 10000 * (k + 1)
        assert store.claim("slow-mac", 600, t, others_can=no_one_else)["id"] == jid
        store.heartbeat(jid, "slow-mac", 600, t + 1, "1.0")
        assert store.release_stalled(t + 500, 300)[0]["state"] == ("review" if k == 1 else "queued")
    j = store.job(jid)
    assert j["state"] == "review" and j["stalls"] == 3 and "Stalled 3 times" in j["error"]
    store.retry(jid, 40001)
    j = store.job(jid)
    assert j["state"] == "queued" and j["skip"] is None and j["stalls"] == 0
    assert store.release_stalled(50000, 0) == []                 # 0 turns stall detection off


def test_run_on_one_mac_and_hand_on_from_the_page(env):
    footage, s, store, scan = env
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    for w in ("mini", "big"):
        app.handle("POST", "/api/workers/report", {}, {"worker": w, "status": "idle", "caps": FULL})
    with pytest.raises(Exception):
        app.add_edit({}, {"title": "x", "run_on": "a-mac-never-seen"})
    app.add_edit({}, {"title": "Mini only", "run_on": "mini"})
    assert app.edits({}, {})["edits"][0]["run_on"] == "mini"

    def claim(w):
        return app.handle("POST", "/api/jobs/claim", {}, {"worker": w, "kinds": ["edit"], "caps": FULL})["job"]

    assert claim("big") is None                                 # not for this Mac
    j = claim("mini")
    assert j["params"]["title"] == "Mini only"
    app.handle("POST", f"/api/jobs/{j['id']}/handon", {}, {})   # Start again: Run on keeps it on the same Mac
    assert claim("big") is None and claim("mini")["id"] == j["id"]

    app.add_edit({}, {"title": "Any"})
    j = claim("big")
    app.handle("POST", f"/api/jobs/{j['id']}/handon", {}, {})
    assert claim("big") is None                                 # mini is connected and can take it
    assert claim("mini")["id"] == j["id"]
    with pytest.raises(Exception):
        app.handle("POST", f"/api/jobs/{j['id']}/heartbeat", {}, {"worker": "big", "progress": "1.0"})


def test_macs_report_their_build_models_and_the_server_code_they_expect(env):
    from campmemories_server import code_id
    from campmemories_server.live import live_view

    footage, s, store, scan = env
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    assert code_id() == code_id() and len(code_id()) == 8          # the same every time: no clock, no paths
    st = app.handle("GET", "/api/status", {}, {})
    assert st["code"] == code_id()
    app.handle("POST", "/api/workers/report", {}, {
        "worker": "mini", "status": "idle", "build": "abc1234, built 2026-12-10", "server_code": code_id(),
        "models": [{"role": "Whisper", "model": "mlx-community/whisper-large-v3-turbo", "downloaded": True},
                   {"role": "SigLIP", "model": "google/siglip-base-patch16-224", "downloaded": False, "junk": 1}]})
    app.handle("POST", "/api/workers/report", {}, {"worker": "old-mac", "status": "idle", "build": "0" * 500,
                                                   "server_code": "deadbeef", "models": "not a list"})
    w = {x["name"]: x for x in app.handle("GET", "/api/status", {}, {})["workers"]}
    assert w["mini"]["build"].startswith("abc1234") and w["mini"]["server_code"] == code_id()
    assert w["mini"]["models"][1] == {"role": "SigLIP", "model": "google/siglip-base-patch16-224", "downloaded": False}
    assert len(w["old-mac"]["build"]) == 120 and w["old-mac"]["models"] == []
    import time
    v = live_view(store, s, {}, 0, time.time())
    assert v["server"]["code"] == code_id()
    macs = {m["name"]: m for m in v["macs"]}
    assert macs["mini"]["models"][0]["downloaded"] and macs["old-mac"]["server_code"] == "deadbeef"


def test_clips_indexed_before_describing_are_indexed_again(env, tmp_path):
    footage, s, store, scan = env
    make_clip(footage / "a.mov")
    scan.lib.add_to_pool("Footage", [""], 0.0)
    settle(scan)
    (job,) = store.jobs()
    fp = job["fp"]
    # An older Mac's results: analysis, but no shot descriptions. Not indexed, so it's queued again.
    claimed = store.claim("old-mac", 600, 20.0, ["index"])
    store.complete(claimed["id"], "old-mac", {"moments": {"version": "1", "data": []}}, 21.0)
    assert not store.is_indexed(fp) and store.counts()["pool"]["indexed"] == 0
    assert store.queue_pooled(22.0) == 1
    # A Mac that can't describe doesn't get it; one that can does, and then it's indexed for good.
    caps_old = {"can": {"speech": True, "vision": True, "subjects": True, "edits": True}}
    assert not matching.can_do(caps_old, "index", None) and matching.can_do(FULL, "index", None)
    again = store.claim("studio", 600, 23.0, ["index"])
    store.complete(again["id"], "studio", {"moments": {"version": "2", "data": []},
                                           "describe": {"version": "q@1", "data": [{"start": 0, "end": 2}]}}, 24.0)
    assert store.is_indexed(fp) and store.counts()["pool"]["indexed"] == 1 and store.queue_pooled(25.0) == 0
    # Leaving describing out of CAMPMEMORIES_INDEX_NEEDS makes the analysis alone enough.
    lenient = Store(tmp_path / "other.sqlite", ("moments",))
    assert lenient.index_layers == ("moments",)


def test_failures_get_a_plain_reason():
    from campmemories_server.live import plain_reason
    fire = ("LibsndfileError: Error opening '/Users/x/Library/Caches/CampMemories/music/a2d5.m4a': "
            "Format not recognised.")
    assert plain_reason(fire) == "The music file couldn't be read."
    assert "damaged" in plain_reason("ffmpeg: moov atom not found")
    assert plain_reason("Stalled 3 times (last on mac); held for a look").startswith("It stopped making progress")
    assert plain_reason("no usable moments") == "Something went wrong; the details are below."


def test_pause_resume_and_stop_from_the_mesh_view(env):
    """Pause keeps a Mac's job on hold for it (its app freezes the worker), however long; Resume carries on;
    Stop and return to queue puts the job back for any Mac without counting the try."""
    import time
    footage, s, store, scan = env
    for i in range(2):
        make_clip(footage / f"p{i}.mov", color=["red", "blue"][i])
    settle(scan)
    scan.lib.add_to_pool("Footage", ["p0.mov", "p1.mov"], 20.0)
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    t = time.time()
    claim = lambda w: app.handle("POST", "/api/jobs/claim", {}, {"worker": w})  # noqa: E731
    job = claim("mini")["job"]
    store.heartbeat(job["id"], "mini", s.lease_s, t, progress="a")
    store.report_worker("mini", {"status": "indexing", "job": {"id": job["id"]}}, [], t)

    app.handle("POST", "/api/workers/pause", {}, {"worker": "mini", "paused": True})
    got = claim("mini")
    assert got["job"] is None and got["paused"]                       # no new work while paused
    (m,) = app.handle("GET", "/api/live", {}, None)["macs"]
    assert m["paused"] and m["holding"] == job["id"] and m["activity"] is None
    assert any("paused with a job on hold" in p["text"] for p in app.handle("GET", "/api/live", {}, None)["problems"])
    # Frozen for an hour: no heartbeats. The job is neither taken for stale nor for stuck.
    later = t + 3600
    assert store.release_stalled(later, s.stall_s) == []
    assert store.claim("studio", s.lease_s, later)["id"] != job["id"]  # studio gets the other clip, not mini's
    app.handle("POST", "/api/workers/pause", {}, {"worker": "mini", "paused": False})
    store.heartbeat(job["id"], "mini", s.lease_s, time.time(), progress="b")   # carries on where it was
    assert not app.handle("GET", "/api/live", {}, None)["macs"][0]["paused"]

    # Stop and return to queue: paused, the job back for any Mac, the try not counted
    before = store.job(job["id"])["attempts"]
    out = app.handle("POST", "/api/workers/stop", {}, {"worker": "mini"})
    assert out["returned"] == [job["id"]]
    j = store.job(job["id"])
    assert j["state"] == "queued" and j["worker"] is None and j["attempts"] == before - 1
    with pytest.raises(PermissionError):                              # the Mac drops it at its next heartbeat
        store.heartbeat(job["id"], "mini", s.lease_s, time.time())
    assert claim("mini")["job"] is None and claim("other")["job"]["id"] == job["id"]
    assert app.handle("GET", "/api/status", {}, None)["workers"][0]["paused"]
    with pytest.raises(Exception):
        app.handle("POST", "/api/workers/pause", {}, {"worker": "mini", "paused": "yes"})


def test_finished_videos_and_their_posters_for_the_mesh(env):
    """The Mac sends a small JPEG still with each finished edit. The NAS keeps it apart from the job, serves it
    with the token, and /api/live counts the videos for the mesh view's Videos cluster."""
    import base64
    footage, s, store, scan = env
    make_clip(footage / "day1" / "v.mov")
    settle(scan)
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    app.handle("POST", "/api/pool", {}, {"root": "Footage", "paths": ["day1"]})
    app.handle("POST", "/api/edits", {}, {"title": "Fire", "variants": 2})
    jpeg = b"\xff\xd8" + b"x" * 500 + b"\xff\xd9"
    claim = lambda: app.handle("POST", "/api/jobs/claim", {}, {"worker": "mini", "kinds": ["edit"]})["job"]  # noqa: E731
    a = claim()
    app.handle("POST", f"/api/jobs/{a['id']}/complete", {}, {"worker": "mini", "results": {"edit": {
        "version": "1", "poster": base64.b64encode(jpeg).decode(), "data": {"files": ["Fire (A).mp4"], "uses": []}}}})
    b = claim()
    app.handle("POST", f"/api/jobs/{b['id']}/complete", {}, {"worker": "mini", "results": {"edit": {
        "version": "1", "poster": "not a picture", "data": {"files": [], "uses": []}}}})
    v = app.handle("GET", "/api/live", {}, None)["videos"]
    assert v["made"] == 2 and v["making"] == 0
    assert [(r["id"], r["poster"]) for r in sorted(v["recent"], key=lambda r: r["id"])] == [(a["id"], True), (b["id"], False)]
    assert v["recent"][0]["title"].startswith("Fire (")
    assert "poster" not in store.job(a["id"])["output"]                     # kept apart from the job
    assert store.poster(a["id"]) == jpeg and store.poster(b["id"]) is None

    srv = make_server(app, "secret", "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        req = urllib.request.Request(f"{base}/api/videos/{a['id']}/poster.jpg", headers={"Authorization": "Bearer secret"})
        with urllib.request.urlopen(req) as r:
            assert r.headers["Content-Type"] == "image/jpeg" and r.read() == jpeg
        for path, token, code in ((f"/api/videos/{a['id']}/poster.jpg", "", 401),
                                  (f"/api/videos/{b['id']}/poster.jpg", "secret", 404)):
            req = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {token}"})
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(req)
            assert e.value.code == code
    finally:
        srv.shutdown()


def test_settings_keep_ntfy_and_the_licence_key(env):
    footage, s, store, scan = env
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    got = app.handle("GET", "/api/settings", {}, None)
    assert got["ntfy"]["topic"] == "" and got["licence_key"] is None
    got = app.handle("POST", "/api/settings", {}, {"ntfy": {"topic": "camp-x", "events": {"night": True}},
                                                   "licence_key": " CI1-abc.\n def "})
    assert got["ntfy"]["topic"] == "camp-x" and got["ntfy"]["events"]["night"] and got["licence_key"] == "CI1-abc.def"
    assert app.handle("POST", "/api/settings", {}, {"licence_key": ""})["licence_key"] is None
    for bad in ({"ntfy": {"topic": "no spaces"}}, {"ntfy": "x"}):
        with pytest.raises(ApiError) as e:
            app.handle("POST", "/api/settings", {}, bad)
        assert e.value.status == 400
    app.handle("POST", "/api/settings", {}, {"ntfy": {"topic": ""}})
    with pytest.raises(ApiError) as e:
        app.handle("POST", "/api/notify/test", {}, {})
    assert e.value.status == 400


def test_the_language_model_interpreter_needs_the_describer():
    from campmemories_server import matching
    model = {"prompt": "kids at the lake", "interpreter": "model"}
    assert "describe" in matching.needs("edit", model)
    assert "describe" not in matching.needs("edit", {**model, "interpreter": "simple"})
    assert "describe" not in matching.needs("edit", {**model, "prompt": ""})   # nothing to read


def test_a_proxy_is_matched_to_its_original_only_when_name_length_and_size_agree():
    from campmemories_server.proxies import proxy_pairs

    uhd, hd = 3840 * 2160, 1920 * 1080

    def c(fp, rel, d, pixels):
        return {"fp": fp, "rels": [rel], "duration": d, "pixels": pixels}
    # the GoPro case: a ProRes proxy, in another folder, bigger on disk than the HEVC original (size isn't used)
    gopro = [c("orig", "GoPro/GX010114.MP4", 704.704, uhd), c("prox", "Week3 Proxies/GX010114_Proxy.mov", 704.704, hd)]
    assert proxy_pairs(gopro) == {"prox": "orig"}
    assert proxy_pairs([c("o", "a/B.mov", 30, hd), c("p", "Proxies/B.mov", 30, hd)]) == {"p": "o"}  # same size, folder
    assert proxy_pairs([c("o", "a/B.mov", 30, hd), c("p", "a/b proxy.MP4", 30.08, hd)]) == {"p": "o"}  # case, space
    # never merged: lengths 0.3 s apart (a short generic name used on two days), a bigger picture than the
    # "original", no proxy mark, or no original among the clips
    assert proxy_pairs([c("o", "d1/2026-07-21-CL_L.MP4", 4.371, hd), c("p", "d2/2026-07-21-CL_L_Proxy.mov", 4.738, hd)]) == {}
    assert proxy_pairs([c("o", "a/B.mov", 30, hd), c("p", "a/B_Proxy.mov", 30, uhd)]) == {}
    assert proxy_pairs([gopro[0], c("p", "07-12/GX010114.MP4", 704.704, hd)]) == {}
    assert proxy_pairs([gopro[1]]) == {}
    assert proxy_pairs([c("o", "a/Proxy.mov", 30, hd), c("p", "b/Proxy_proxy.mov", 30, hd)]) == {"p": "o"}
    # a name ending in an underscore: the mark takes it, the original keeps it
    assert proxy_pairs([c("o", "d/2026-07-10-ES_.MP4", 48.25, uhd), c("p", "d/2026-07-10-ES__Proxy.mov", 48.25, hd)]) == {"p": "o"}


def test_recent_uses_are_the_last_few_other_videos(tmp_path):
    store = Store(tmp_path / "c.sqlite")
    for i, g in enumerate(["g1", "g1", "g2", "g3"]):
        j = store.add_job("edit", None, {"group": g, "variant": "AB"[i % 2]}, 100 + i)
        with store.write() as db:
            db.execute("UPDATE jobs SET state='done', updated=?, output=? WHERE id=?",
                       (200 + i, json.dumps({"edit": {"data": {"uses": [[f"fp{i}", 1.0, 3.0]]}}}), j))
    assert store.recent_uses("g3", 2) == [["fp2", 1.0, 3.0], ["fp1", 1.0, 3.0], ["fp0", 1.0, 3.0]]  # g2, then g1
    assert store.recent_uses("g3", 1) == [["fp2", 1.0, 3.0]] and store.recent_uses(None, 0) == []


def test_music_library_lists_finder_tracks_and_tidies_old_uploads(tmp_path):
    from campmemories_server import music
    d = tmp_path / "music"
    (d / "Summer").mkdir(parents=True)
    (d / "Summer" / "The Dance.mp3").write_bytes(b"dance")       # put there in Finder
    (d / "notes.txt").write_text("x")
    (d / ".hidden.mp3").write_bytes(b"h")
    assert [t["name"] for t in music.tracks(d)] == ["Summer / The Dance"]
    assert music.resolve(d, "Summer/The Dance.mp3") == d / "Summer" / "The Dance.mp3"
    for bad in ("../x.mp3", "/etc/passwd", ".hidden.mp3", "notes.txt", "Summer/../notes.txt", None, 5):
        assert music.resolve(d, bad) is None
    assert music.safe_name("../a/b\\x:y.MP3", "mp3") == "x y.mp3" and music.safe_name(".mp3", "mp3") == "Track.mp3"

    # old random names: renamed to the uploaded name, repeat copies dropped, unknown ones left, old ids still work
    (d / "aaaaaaaaaaaaaaaa.mp3").write_bytes(b"song")
    (d / "bbbbbbbbbbbbbbbb.mp3").write_bytes(b"song")
    (d / "cccccccccccccccc.mp3").write_bytes(b"dance")
    (d / "dddddddddddddddd.m4a").write_bytes(b"other")
    (d / "0000000000000000.mp3").write_bytes(b"song")             # a copy with no name, sorted first
    (d / "eeeeeeeeeeeeeeee.m4a").write_bytes(b"chain")             # its name is right
    (d / "1111111111111111.m4a").write_bytes(b"chain")             # uploaded under the other's random name
    moved = music.tidy(d, {"aaaaaaaaaaaaaaaa.mp3": "Camp Song.mp3", "bbbbbbbbbbbbbbbb.mp3": "Camp Song.mp3",
                           "eeeeeeeeeeeeeeee.m4a": "The Chain.m4a", "1111111111111111.m4a": "eeeeeeeeeeeeeeee.m4a"})
    assert moved == {"aaaaaaaaaaaaaaaa.mp3": "Camp Song.mp3", "bbbbbbbbbbbbbbbb.mp3": "Camp Song.mp3",
                     "0000000000000000.mp3": "Camp Song.mp3", "cccccccccccccccc.mp3": "Summer/The Dance.mp3",
                     "eeeeeeeeeeeeeeee.m4a": "The Chain.m4a", "1111111111111111.m4a": "The Chain.m4a"}
    assert sorted(t["id"] for t in music.tracks(d)) == ["Camp Song.mp3", "Summer/The Dance.mp3", "The Chain.m4a",
                                                        "dddddddddddddddd.m4a"]
    assert music.resolve(d, "bbbbbbbbbbbbbbbb.mp3") == d / "Camp Song.mp3"
    assert music.tidy(d, {}) == {}                                  # nothing left to do the second time

    # a different song with a taken name gets " (2)"
    import io
    r = music.save(d, "Camp Song.mp3", io.BytesIO(b"new song"), 8)
    assert r["id"] == "Camp Song (2).mp3" and r["existing"] is False


def test_save_mp4_links_are_signed_and_expire(env, tmp_path, monkeypatch):
    from campmemories_server import api as api_mod
    footage, s, store, scan = env
    edits = tmp_path / "edits"
    (edits / "2026-12-20 Lake" / "Lake A").mkdir(parents=True)
    (edits / "2026-12-20 Lake" / "Lake A" / "Lake A.mp4").write_bytes(b"mp4-bytes")
    (edits / "2026-12-20 Lake" / "Lake A" / "Lake A - Premiere.xml").write_text("<xml/>")
    (tmp_path / "secret.mp4").write_bytes(b"not yours")
    s.edits = edits
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    srv = make_server(app, "secret", "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def done(folder, files):
        jid = store.add_job("edit", None, {"group": f"g{folder}", "title": "Lake", "variant": "A"}, 1000.0)
        with store._db() as db:
            db.execute("UPDATE jobs SET state='done', output=? WHERE id=?",
                       (json.dumps({"edit": {"data": {"folder": folder, "files": files}}}), jid))
        return jid

    def get(path):
        try:
            with urllib.request.urlopen(base + path) as r:
                return r.status, r.read(), r.headers.get("Content-Disposition")
        except urllib.error.HTTPError as e:
            return e.code, e.read(), None
    try:
        good = done("2026-12-20 Lake/Lake A", ["Lake A.mp4", "Lake A - Premiere.xml"])
        sneaky = done("..", ["secret.mp4"])                       # a folder outside the share is never served
        gone = done("2026-12-20 Lake/Lake B", ["Lake B.mp4"])     # not on the share (yet)
        variants = {v["id"]: v for g in app.edits({}, {})["edits"] for v in g["variants"]}
        links = variants[good]["downloads"]
        assert [d["name"] for d in links] == ["Lake A.mp4"] and links[0]["bytes"] == 9      # only the MP4
        assert variants[sneaky]["downloads"] == [] and variants[gone]["downloads"] == []
        assert {g["title"]: g["music"] for g in app.edits({}, {})["edits"]}["Lake"] is None
        code, body, disp = get(links[0]["url"])                                              # no token needed
        assert code == 200 and body == b"mp4-bytes" and disp.startswith("attachment") and "Lake%20A.mp4" in disp
        url = links[0]["url"].split("/")
        tampered = "/".join(url[:5] + ["0" * 32] + url[6:])
        assert get(tampered)[0] == 404
        other = "/".join(url[:2] + [str(sneaky)] + url[3:])                                  # a link for another job
        assert get(other)[0] == 404
        monkeypatch.setattr(api_mod, "now", lambda: 10.0 ** 12)                              # far in the future
        assert get(links[0]["url"])[0] == 404
        s.edits = None
        monkeypatch.undo()
        assert app.edits({}, {})["downloads"] is False
    finally:
        srv.shutdown()


def test_cloud_key_cap_spend_and_claim(env):
    footage, s, store, scan = env
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    got = app.handle("GET", "/api/cloud", {}, None)
    assert got["has_key"] is False and got["cap_usd"] == 25.0 and got["spent_usd"] == 0
    assert got["estimate"]["measured"] is False and got["estimate"]["plan_usd"] > 0
    with pytest.raises(ApiError) as e:
        app.handle("POST", "/api/cloud", {}, {"key": "not-a-key"})
    assert e.value.status == 400
    with pytest.raises(ApiError):
        app.handle("POST", "/api/cloud", {}, {"cap_usd": 5000})
    got = app.handle("POST", "/api/cloud", {}, {"key": " sk-ant-test-1234 ", "cap_usd": 2})
    assert got["has_key"] and got["key_hint"] == "…1234" and got["cap_usd"] == 2.0
    assert "sk-ant" not in json.dumps(got) and "sk-ant" not in json.dumps(app.handle("GET", "/api/settings", {}, None))

    group = app.handle("POST", "/api/edits", {}, {"title": "Lake", "prompt": "kids at the lake", "cloud": True,
                                                  "variants": 2})["group"]
    job = app.handle("POST", "/api/jobs/claim", {}, {"worker": "mac"})["job"]
    assert job["params"]["cloud"] is True and job["cloud"] == {"key": "sk-ant-test-1234", "left_usd": 2.0}
    assert "keyword_counts" in job and "cloud_off" not in job
    assert "sk-ant" not in json.dumps(store.jobs())                    # the key is never kept in a job

    app.handle("POST", "/api/cloud/usage", {}, {"job": job["id"], "worker": "mac", "what": "plan the cut",
                                                "model": "claude-opus-5-5", "usd": 1.5, "input_tokens": 9000})
    got = app.handle("GET", "/api/cloud", {}, None)
    assert got["spent_usd"] == 1.5 and got["left_usd"] == 0.5
    edits = app.handle("GET", "/api/edits", {}, None)["edits"]
    assert edits[0]["cloud"] is True and edits[0]["variants"][0]["cloud_usd"] == 1.5
    with pytest.raises(ApiError):
        app.handle("POST", "/api/cloud/usage", {}, {"job": job["id"], "usd": -1})

    store.complete(job["id"], "mac", {}, 1e10)
    job = app.handle("POST", "/api/jobs/claim", {}, {"worker": "mac"})["job"]  # variant B: the cap is reached
    assert job["params"]["group"] == group and "cloud" not in job and "cap is reached" in job["cloud_off"]

    app.handle("POST", "/api/cloud", {}, {"key": ""})                     # removed: the next video gets no Claude
    assert app.handle("GET", "/api/cloud", {}, None)["has_key"] is False


def make_card(path, pix="yuva444p10le", size="320x180", seconds=1, codec="prores_ks"):
    src = f"color=red:s={size}:d={seconds}:r=24,format=yuva444p,colorchannelmixer=aa=0.5"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-c:v", codec, "-pix_fmt", pix,
                    *(["-frames:v", "1"] if path.suffix == ".png" else []), str(path)], check=True)
    return path


def test_end_cards_library_default_and_vertical_version(env, tmp_path):
    import io
    from campmemories_server.api import ApiError
    footage, s, store, scan = env
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)
    d = s.data / "endcards"
    assert app.card_list({}, None) == {"cards": [], "default": None}
    logo, plain = make_card(tmp_path / "a.mov").read_bytes(), make_card(tmp_path / "b.mov", "yuv422p10le").read_bytes()
    up = app.put_card("Logo.mov", io.BytesIO(logo), len(logo))
    assert (up["id"], up["alpha"], up["width"], up["sound"], up["existing"]) == ("Logo.mov", True, 320, False, False)
    assert app.put_card("again.mov", io.BytesIO(logo), len(logo))["id"] == "Logo.mov"      # the same file: no copy
    for name, data in (("x.mp4", logo), ("junk.mov", b"not a clip")):
        with pytest.raises(ApiError):
            app.put_card(name, io.BytesIO(data), len(data))
    assert [p.name for p in d.iterdir()] == ["Logo.mov"]                                   # nothing left behind

    (d / "Camp").mkdir()                                                                   # put there in Finder
    make_card(d / "Camp" / "Still.png", "rgba", codec="png")
    (d / "Solid.mov").write_bytes(plain)
    cards = {c["name"]: c for c in app.card_list({}, None)["cards"]}
    assert list(cards) == ["Camp / Still", "Logo", "Solid"]
    assert cards["Camp / Still"]["duration"] is None and cards["Camp / Still"]["alpha"] is True
    assert cards["Solid"]["alpha"] is False and cards["Logo"]["vertical"] is None
    tall = make_card(tmp_path / "t.mov", size="180x320").read_bytes()
    assert app.put_card("whatever.mov", io.BytesIO(tall), len(tall), "Logo.mov")["id"] == "Logo - Vertical.mov"
    cards = {c["name"]: c for c in app.card_list({}, None)["cards"]}
    assert len(cards) == 3 and cards["Logo"]["vertical"]["height"] == 320                  # one card, two shapes
    with pytest.raises(ApiError, match="already has a vertical"):
        app.put_card("w.mov", io.BytesIO(tall), len(tall), "Logo.mov")

    # none until a default is set; a video can still say none; a default whose file is gone means none
    params = lambda **b: json.loads(store.get_job(app.add_edit({}, {"title": "x", **b})["jobs"][0])["params"])["end_card"]
    assert params() is None
    with pytest.raises(ApiError, match="unknown end card"):
        app.settings_set({}, {"end_card_default": "../token.txt"})
    assert app.settings_set({}, {"end_card_default": "Logo.mov"})["end_card_default"] == "Logo.mov"
    got = params()
    assert got["id"] == "Logo.mov" and got["name"] == "Logo" and got["vertical"]["id"] == "Logo - Vertical.mov"
    assert params(end_card=None) is None and params(end_card="Camp/Still.png")["name"] == "Still"
    assert {(e["end_card"] or {}).get("name") for e in app.edits({}, None)["edits"]} == {None, "Logo", "Still"}
    (d / "Logo.mov").unlink()
    assert app.card_list({}, None)["default"] is None and params() is None


def test_fades_default_and_per_video(env):
    from campmemories_server import matching
    from campmemories_server.api import ApiError
    footage, s, store, scan = env
    app = App(store, s, lambda: None, lambda: {}, None, scan.lib)

    def made(**b):
        p = json.loads(store.get_job(app.add_edit({}, {"title": "x", **b})["jobs"][0])["params"])
        return p["fade_in"], p["fade_out"]
    assert app.settings_get({}, None)["fade_default"] == {"in": 0, "out": 0} and made() == (0, 0)
    assert made(fade_in=0.5, fade_out=2) == (0.5, 2)
    for bad in ({"fade_in": 9}, {"fade_out": -1}, {"fade_out": "soon"}, {"fade_in": [1]}):
        with pytest.raises(ApiError, match="a fade is"):
            made(**bad)
    assert app.settings_set({}, {"fade_default": {"in": 1, "out": 2}})["fade_default"] == {"in": 1, "out": 2}
    assert made() == (1, 2) and made(fade_in=0) == (0, 2) and made(fade_in=0, fade_out=0) == (0, 0)
    assert {(e["fade_in"], e["fade_out"]) for e in app.edits({}, None)["edits"]} == {(0, 0), (0.5, 2), (1, 2), (0, 2)}
    with pytest.raises(ApiError):
        app.settings_set({}, {"fade_default": {"in": 7}})
    # a Mac app from before fades doesn't get these videos
    old = {"can": {"edits": True, "endcard": True}}
    new = {"can": {**old["can"], "fades": True}}
    for p in ({"fade_in": 1}, {"fade_out": 0.5}):
        assert not matching.can_do(old, "edit", p) and matching.can_do(new, "edit", p)
    assert matching.can_do(old, "edit", {"fade_in": 0, "fade_out": 0})


def test_end_card_videos_wait_for_a_mac_that_knows_them():
    from campmemories_server import matching
    old = {"can": {"speech": True, "vision": True, "describe": True, "subjects": True, "edits": True}}
    new = {"can": {**old["can"], "endcard": True}}
    card = {"end_card": {"id": "Logo.mov"}}
    assert matching.can_do(old, "edit", {}) and not matching.can_do(old, "edit", card) and matching.can_do(new, "edit", card)
