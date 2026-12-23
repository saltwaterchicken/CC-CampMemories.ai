"""The season catalog and the overnight job queue, in one SQLite file in the data folder.

SQLite keeps the server app a single container that installs the same way on every NAS. One writer
(the Mac) plus the scanner is far below what SQLite handles. The plan's PostgreSQL can replace it later
behind the same HTTP API, without touching the Mac side.

Nothing is ever deleted from the catalog: a clip whose file disappears is marked missing, and its
analysis is kept, so moving footage back (or restoring it) costs nothing.

The pool: every clip on the shares is listed and fingerprinted, but only clips someone added to the pool
(a file, or a folder and everything that later arrives in it) are queued for indexing on the Mac.
A clip counts as indexed once it has the "moments" layer, however it got there.
"""

from __future__ import annotations

import base64
import binascii
import json
import sqlite3
import threading
import re
import time
from pathlib import Path

SCHEMA_VERSION = 3
INDEX_LAYER = "moments"
# What a clip needs before it counts as indexed: the analysis, and one description per shot (Qwen3-VL). A clip
# indexed before describing existed lacks "describe", so it's queued again and fully re-indexed.
INDEX_LAYERS = (INDEX_LAYER, "describe")
# Lower runs first: indexing new footage always goes ahead of making edits.
PRIORITY = {"index": 0, "edit": 10}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS clips (
    fp TEXT PRIMARY KEY, size INTEGER, probe TEXT, first_seen REAL, missing INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS paths (
    root TEXT, rel TEXT, fp TEXT REFERENCES clips(fp), size INTEGER, mtime REAL, seen REAL,
    PRIMARY KEY (root, rel)
);
CREATE INDEX IF NOT EXISTS paths_fp ON paths(fp);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, kind TEXT, fp TEXT, state TEXT, attempts INTEGER DEFAULT 0,
    worker TEXT, lease_until REAL, created REAL, updated REAL, error TEXT, priority INTEGER DEFAULT 0, params TEXT,
    output TEXT
);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state, id);
CREATE TABLE IF NOT EXISTS results (
    fp TEXT, layer TEXT, version TEXT, data TEXT, updated REAL, PRIMARY KEY (fp, layer)
);
CREATE TABLE IF NOT EXISTS problems (root TEXT, rel TEXT, error TEXT, at REAL, PRIMARY KEY (root, rel));
CREATE TABLE IF NOT EXISTS pool (root TEXT, rel TEXT, added REAL, PRIMARY KEY (root, rel));
CREATE TABLE IF NOT EXISTS workers (name TEXT PRIMARY KEY, report TEXT, first_seen REAL, last_seen REAL);
CREATE TABLE IF NOT EXISTS speeds (at REAL, worker TEXT, kind TEXT, value REAL);
-- A name the admin gave a Mac (by its computer name). Kept when the Mac is forgotten, so it comes back named.
CREATE TABLE IF NOT EXISTS labels (name TEXT PRIMARY KEY, label TEXT, updated REAL);
-- Macs paused from the mesh view: they get no jobs, and a job one holds waits for it (the Mac app freezes the worker).
CREATE TABLE IF NOT EXISTS paused (name TEXT PRIMARY KEY, at REAL);
-- A small still of each finished video (sent by the Mac with the edit), for the mesh view's Videos cluster.
CREATE TABLE IF NOT EXISTS posters (job INTEGER PRIMARY KEY, jpeg BLOB, at REAL);
-- What Claude (cloud AI) cost, call by call, as each Mac reports it: the month's spend is checked against the cap.
CREATE TABLE IF NOT EXISTS cloud_usage (at REAL, month TEXT, job INTEGER, worker TEXT, what TEXT, model TEXT,
                                        usd REAL, tokens TEXT);
CREATE INDEX IF NOT EXISTS speeds_at ON speeds(at);
CREATE INDEX IF NOT EXISTS cloud_month ON cloud_usage(month);
"""

# True when path row p sits in the pool: its share, a folder above it, or the file itself was added.
POOLED = ("EXISTS (SELECT 1 FROM pool q WHERE q.root=p.root AND (q.rel='' OR q.rel=p.rel "
          "OR substr(p.rel, 1, length(q.rel) + 1) = q.rel || '/'))")


def indexed_sql(layers: tuple[str, ...]) -> str:
    """True when path row p's clip has every layer it needs to count as indexed."""
    return "(" + " AND ".join(f"EXISTS (SELECT 1 FROM results r WHERE r.fp=p.fp AND r.layer='{x}')"
                              for x in layers) + ")"


JOB_STATES = ("queued", "running", "done", "review", "dismissed")  # dismissed: a review job set aside by hand
# What a Mac may report about its link to the server, and how long the history is kept.
SPEED_KINDS = ("rtt_ms", "down_mbps", "up_mbps", "read_MBps", "upload_MBps")
SPEED_KEEP_S = 7 * 86400


class Store:
    def __init__(self, path: Path | str, index_layers: tuple[str, ...] = INDEX_LAYERS):
        self.path = str(path)
        assert all(re.fullmatch(r"[a-z_]+", x) for x in index_layers)
        self.index_layers = index_layers
        self.indexed = indexed_sql(index_layers)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._lock = threading.Lock()  # one writer at a time; reads stay concurrent
        db = self._db()
        db.executescript(SCHEMA)  # runs as its own transaction
        self._migrate(db)
        db.execute("CREATE INDEX IF NOT EXISTS jobs_claim ON jobs(state, priority, id)")

    def _migrate(self, db: sqlite3.Connection) -> None:
        row = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        old = int(row[0]) if row else SCHEMA_VERSION
        cols = {r[1] for r in db.execute("PRAGMA table_info(jobs)")}
        for col, kind in (("priority", "INTEGER DEFAULT 0"), ("params", "TEXT"), ("output", "TEXT"),
                          ("progress", "TEXT"), ("progress_at", "REAL"), ("skip", "TEXT"), ("stalls", "INTEGER DEFAULT 0")):
            if col not in cols:
                db.execute(f"ALTER TABLE jobs ADD COLUMN {col} {kind}")
        if old < 2:
            # Version 1 queued every clip it found. Now only pooled clips are queued, so drop the
            # automatic jobs that never finished; finished ones (and their results) stay.
            db.execute("DELETE FROM jobs WHERE kind='analyze' AND state!='done'")
            db.execute("UPDATE jobs SET kind='index' WHERE kind='analyze'")
        db.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))

    def _db(self) -> sqlite3.Connection:
        """One connection per thread; WAL lets the API read while the scanner writes."""
        db = getattr(self._local, "db", None)
        if db is None:
            db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            self._local.db = db
        return db

    class _Tx:
        def __init__(self, store: "Store"):
            self.store = store

        def __enter__(self) -> sqlite3.Connection:
            self.store._lock.acquire()
            self.db = self.store._db()
            self.db.execute("BEGIN IMMEDIATE")
            return self.db

        def __exit__(self, exc_type, exc, tb):
            try:
                self.db.execute("ROLLBACK" if exc_type else "COMMIT")
            finally:
                self.store._lock.release()

    def write(self) -> "_Tx":
        return Store._Tx(self)

    def read(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        return self._db().execute(sql, args).fetchall()

    # --- files and clips -------------------------------------------------------------

    def known_paths(self, root: str) -> dict[str, tuple[int, float]]:
        return {r["rel"]: (r["size"], r["mtime"]) for r in self.read("SELECT rel, size, mtime FROM paths WHERE root=?", (root,))}

    def touch_paths(self, root: str, rels: list[str], now: float) -> None:
        with self.write() as db:
            db.executemany("UPDATE paths SET seen=? WHERE root=? AND rel=?", [(now, root, r) for r in rels])

    def add_file(self, root: str, rel: str, fp: str, size: int, mtime: float, probe: dict, now: float) -> bool:
        """Record a file. Returns True when the clip is new to the catalog. Queuing is left to the pool."""
        with self.write() as db:
            new = db.execute("SELECT 1 FROM clips WHERE fp=?", (fp,)).fetchone() is None
            if new:
                db.execute("INSERT INTO clips (fp, size, probe, first_seen) VALUES (?,?,?,?)",
                           (fp, size, json.dumps(probe), now))
            else:
                db.execute("UPDATE clips SET missing=0 WHERE fp=?", (fp,))
            db.execute("INSERT OR REPLACE INTO paths (root, rel, fp, size, mtime, seen) VALUES (?,?,?,?,?,?)",
                       (root, rel, fp, size, mtime, now))
            db.execute("DELETE FROM problems WHERE root=? AND rel=?", (root, rel))
            return new

    def note_problem(self, root: str, rel: str, error: str, now: float) -> None:
        with self.write() as db:
            db.execute("INSERT OR REPLACE INTO problems VALUES (?,?,?,?)", (root, rel, error[:500], now))

    def problem(self, root: str, rel: str) -> sqlite3.Row | None:
        rows = self.read("SELECT * FROM problems WHERE root=? AND rel=?", (root, rel))
        return rows[0] if rows else None

    def forget_unseen(self, root: str, before: float, listed: set[str]) -> int:
        """After a full scan: drop paths that weren't seen and problems for files that are gone.
        Clips left with no path are marked missing, never deleted."""
        with self.write() as db:
            gone = db.execute("SELECT DISTINCT fp FROM paths WHERE root=? AND seen<?", (root, before)).fetchall()
            db.execute("DELETE FROM paths WHERE root=? AND seen<?", (root, before))
            stale = [r["rel"] for r in db.execute("SELECT rel FROM problems WHERE root=?", (root,)) if r["rel"] not in listed]
            db.executemany("DELETE FROM problems WHERE root=? AND rel=?", [(root, r) for r in stale])
            n = 0
            for r in gone:
                if db.execute("SELECT 1 FROM paths WHERE fp=?", (r["fp"],)).fetchone() is None:
                    db.execute("UPDATE clips SET missing=1 WHERE fp=?", (r["fp"],))
                    n += 1
            # A failed (or set-aside) index job whose file is gone has nothing left to fix: clear it, so it stops
            # showing as a problem. If the file comes back, the pool queues it again. Waiting and running jobs are
            # left alone: a clip being moved is briefly missing between scans.
            db.execute("DELETE FROM jobs WHERE kind='index' AND state IN ('review','dismissed') "
                       "AND fp IN (SELECT fp FROM clips WHERE missing=1)")
            return n

    def clip(self, fp: str) -> dict | None:
        rows = self.read("SELECT * FROM clips WHERE fp=?", (fp,))
        return self._clip_dict(rows[0]) if rows else None

    def clips(self, since: float = 0.0, limit: int = 500, offset: int = 0, include_missing: bool = False,
              newest_first: bool = False) -> list[dict]:
        where = "first_seen>=?" + ("" if include_missing else " AND missing=0")
        order = "first_seen DESC, fp DESC" if newest_first else "first_seen, fp"
        rows = self.read(f"SELECT * FROM clips WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                         (since, limit, offset))
        return [self._clip_dict(r) for r in rows]

    def _clip_dict(self, r: sqlite3.Row) -> dict:
        paths = self.read("SELECT root, rel FROM paths WHERE fp=? ORDER BY root, rel", (r["fp"],))
        layers = self.read("SELECT layer, version FROM results WHERE fp=? ORDER BY layer", (r["fp"],))
        return {"fp": r["fp"], "size": r["size"], "probe": json.loads(r["probe"]), "first_seen": r["first_seen"],
                "missing": bool(r["missing"]), "paths": [{"root": p["root"], "rel": p["rel"]} for p in paths],
                "results": {x["layer"]: x["version"] for x in layers}}

    # --- the pool ------------------------------------------------------------------------

    def pool_add(self, root: str, rels: list[str], now: float) -> int:
        with self.write() as db:
            db.executemany("INSERT OR IGNORE INTO pool VALUES (?,?,?)", [(root, r, now) for r in rels])
        return self.queue_pooled(now)

    def pool_remove(self, root: str, rels: list[str], now: float) -> int:
        """Take entries out of the pool. Index jobs not yet started for clips no longer pooled are dropped;
        results already made are kept."""
        with self.write() as db:
            db.executemany("DELETE FROM pool WHERE root=? AND rel=?", [(root, r) for r in rels])
            return db.execute(f"DELETE FROM jobs WHERE kind='index' AND state='queued' AND fp NOT IN "
                              f"(SELECT p.fp FROM paths p WHERE {POOLED})").rowcount

    def pool_entries(self) -> list[dict]:
        return [dict(r) for r in self.read("SELECT root, rel, added FROM pool ORDER BY root, rel")]

    def queue_pooled(self, now: float) -> int:
        """Queue an index job for every pooled clip that has no results and no job under way.
        A clip whose job is waiting for review, or was dismissed, isn't queued again until someone retries it."""
        with self.write() as db:
            return db.execute(
                f"INSERT INTO jobs (kind, fp, state, priority, created, updated) "
                f"SELECT 'index', fp, 'queued', {PRIORITY['index']}, ?, ? FROM ("
                f"  SELECT DISTINCT p.fp FROM paths p JOIN clips c ON c.fp=p.fp WHERE c.missing=0 AND {POOLED} "
                f"  AND NOT {self.indexed} AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.fp=p.fp AND j.kind='index' "
                f"  AND j.state IN ('queued','running','review','dismissed')) ORDER BY p.root, p.rel)",
                (now, now)).rowcount

    def pooled_paths(self, fp: str) -> list[dict]:
        return [dict(r) for r in self.read(f"SELECT p.root, p.rel FROM paths p WHERE p.fp=? AND {POOLED} "
                                           "ORDER BY p.root, p.rel", (fp,))]

    def unindexed_paths(self) -> list[dict]:
        return [dict(r) for r in self.read(f"SELECT p.root, p.rel, p.fp FROM paths p JOIN clips c ON c.fp=p.fp "
                                           f"WHERE c.missing=0 AND NOT {self.indexed} ORDER BY p.root, p.rel")]

    def pooled_indexed(self) -> list[str]:
        return [r["fp"] for r in self.read(f"SELECT DISTINCT p.fp FROM paths p JOIN clips c ON c.fp=p.fp "
                                           f"WHERE c.missing=0 AND {POOLED} AND {self.indexed}")]

    def is_pooled(self, root: str, rel: str) -> bool:
        return bool(self.read(f"SELECT 1 FROM (SELECT ? root, ? rel) p WHERE {POOLED}", (root, rel)))

    def is_indexed(self, fp: str) -> bool:
        return bool(self.read(f"SELECT 1 FROM (SELECT ? fp) p WHERE {self.indexed}", (fp,)))

    def file_states(self, root: str, rels: list[str]) -> dict[str, dict]:
        """For the browser: each file's clip and where it stands."""
        out: dict[str, dict] = {}
        for i in range(0, len(rels), 500):
            part = rels[i:i + 500]
            q = (f"SELECT p.rel, p.fp, {POOLED} in_pool, {self.indexed} has_index, "
                 f"(SELECT j.state FROM jobs j WHERE j.fp=p.fp AND j.kind='index' ORDER BY j.id DESC LIMIT 1) job, "
                 f"c.probe FROM paths p JOIN clips c ON c.fp=p.fp WHERE p.root=? AND p.rel IN ({','.join('?' * len(part))})")
            for r in self.read(q, (root, *part)):
                state = ("indexed" if r["has_index"] else {"queued": "queued", "running": "indexing", "review": "review", "dismissed": "set aside"}
                         .get(r["job"], "in pool" if r["in_pool"] else "not in pool"))
                pr = json.loads(r["probe"])
                x = pr.get("xmp") or {}
                out[r["rel"]] = {"fp": r["fp"], "state": state, "pooled": bool(r["in_pool"]),
                                 "duration": pr.get("duration"), "keywords": x.get("keywords") or [],
                                 "stars": x.get("stars")}
        return out

    def get_meta(self, key: str, default=None):
        row = self.read("SELECT value FROM meta WHERE key=?", (key,))
        return json.loads(row[0]["value"]) if row else default

    def set_meta(self, key: str, value) -> None:
        with self.write() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value)))

    def drone_fps(self, fps: list[str]) -> set[str]:
        out = set()
        for i in range(0, len(fps), 500):
            part = fps[i:i + 500]
            out |= {r["fp"] for r in self.read(f"SELECT fp FROM clips WHERE fp IN ({','.join('?' * len(part))}) "
                                               "AND json_extract(probe, '$.drone') = 1", tuple(part))}
        return out

    def tags_for(self, fps: list[str]) -> dict[str, dict]:
        """Keywords and stars (from CC Media Sherpa or Premiere) for each clip that has any."""
        out = {}
        for i in range(0, len(fps), 500):
            part = fps[i:i + 500]
            for r in self.read(f"SELECT fp, json_extract(probe, '$.xmp') x FROM clips WHERE fp IN "
                               f"({','.join('?' * len(part))}) AND json_type(probe, '$.xmp') = 'object'", tuple(part)):
                x = json.loads(r["x"])
                if x.get("keywords") or x.get("stars") is not None:
                    out[r["fp"]] = {"keywords": x.get("keywords") or [], "stars": x.get("stars")}
        return out

    def keyword_counts(self) -> list[dict]:
        """Every keyword on present, pooled clips, with how many clips carry it, most used first."""
        counts: dict[str, list] = {}
        for r in self.read(f"SELECT DISTINCT c.fp, json_extract(c.probe, '$.xmp.keywords') k FROM clips c "
                           f"JOIN paths p ON p.fp=c.fp WHERE c.missing=0 AND {POOLED} "
                           f"AND json_type(c.probe, '$.xmp.keywords') = 'array'"):
            for k in json.loads(r["k"]):
                e = counts.setdefault(k.casefold(), [k, 0])
                e[1] += 1
        return [{"name": n, "clips": c} for n, c in sorted(counts.values(), key=lambda e: (-e[1], e[0].casefold()))]

    def probes_missing(self, key: str, limit: int) -> list[dict]:
        """Present clips whose stored probe predates `key` (e.g. "drone"), with one path each, to read again."""
        return [dict(r) for r in self.read(
            "SELECT c.fp, (SELECT p.root FROM paths p WHERE p.fp=c.fp LIMIT 1) root, "
            "(SELECT p.rel FROM paths p WHERE p.fp=c.fp LIMIT 1) rel FROM clips c "
            f"WHERE c.missing=0 AND json_type(c.probe, '$.{key}') IS NULL LIMIT ?", (limit,))]

    def mark_probe_unknown(self, fp: str, key: str) -> None:
        """Couldn't read it again: store the key as null so the clip isn't retried every scan."""
        with self.write() as db:
            db.execute(f"UPDATE clips SET probe=json_set(probe, '$.{key}', json('null')) WHERE fp=?", (fp,))

    def update_probe(self, fp: str, info: dict) -> None:
        with self.write() as db:
            db.execute("UPDATE clips SET probe=? WHERE fp=?", (json.dumps(info), fp))

    def folder_summary(self, root: str, rel: str) -> dict:
        """Clips in a folder and everything below it: how many, how many pooled and indexed."""
        where, args = ("p.root=?", [root]) if not rel else             ("p.root=? AND substr(p.rel, 1, length(?) + 1) = ? || '/'", [root, rel, rel])
        r = self.read(f"SELECT COUNT(*) n, COALESCE(SUM({POOLED}),0) in_pool, COALESCE(SUM({self.indexed}),0) has_index, "
                      f"COALESCE(SUM({POOLED} AND {self.indexed}),0) ready, "
                      f"COALESCE(SUM(json_extract(c.probe,'$.duration')),0) secs "
                      f"FROM paths p JOIN clips c ON c.fp=p.fp WHERE {where}", tuple(args))[0]
        return {"clips": r["n"], "pooled_clips": r["in_pool"], "indexed": r["has_index"], "ready": r["ready"],
                "seconds": round(r["secs"])}

    # --- analysis results ------------------------------------------------------------

    def put_results(self, fp: str, results: dict, now: float) -> None:
        """Several layers at once, e.g. read back from a clip's .cc-index folder."""
        with self.write() as db:
            if db.execute("SELECT 1 FROM clips WHERE fp=?", (fp,)).fetchone() is None:
                raise KeyError(fp)
            for layer, r in results.items():
                db.execute("INSERT OR REPLACE INTO results VALUES (?,?,?,?,?)",
                           (fp, layer, str(r.get("version", "")), json.dumps(r.get("data")), now))

    def results_for(self, fp: str) -> dict:
        return {r["layer"]: {"version": r["version"], "data": json.loads(r["data"])}
                for r in self.read("SELECT layer, version, data FROM results WHERE fp=? ORDER BY layer", (fp,))}


    def put_result(self, fp: str, layer: str, version: str, data, now: float) -> None:
        with self.write() as db:
            if db.execute("SELECT 1 FROM clips WHERE fp=?", (fp,)).fetchone() is None:
                raise KeyError(fp)
            db.execute("INSERT OR REPLACE INTO results VALUES (?,?,?,?,?)", (fp, layer, str(version), json.dumps(data), now))

    def result(self, fp: str, layer: str) -> dict | None:
        rows = self.read("SELECT * FROM results WHERE fp=? AND layer=?", (fp, layer))
        if not rows:
            return None
        r = rows[0]
        return {"fp": fp, "layer": layer, "version": r["version"], "data": json.loads(r["data"]), "updated": r["updated"]}

    # --- job queue ---------------------------------------------------------------------

    def claim(self, worker: str, lease_s: float, now: float, kinds: list[str] | None = None,
              can_do=None, others_can=None) -> dict | None:
        """Hand the next waiting job to a worker: indexing before edits, then oldest first. A running job
        whose lease ran out (the Mac slept or crashed) counts as waiting again. Variants of one video go out
        one at a time, so each can steer clear of the moments the ones before it used.

        With several Macs, can_do(kind, params) says whether this one can do a job in full (matching.py);
        jobs it can't do are left for another Mac, and it gets the next one it can. A video set to run on
        one Mac ("run_on") goes only to that Mac. A job taken back from this Mac (it stalled, or was handed
        on) goes to it again only if others_can(row) says no other connected Mac can take it."""

        def fits(r) -> bool:
            if can_do is not None and not can_do(r["kind"], r["params"]):
                return False
            run_on = (json.loads(r["params"]) if r["params"] else {}).get("run_on")
            if run_on:
                return run_on == worker
            if worker in json.loads(r["skip"] or "[]"):
                return others_can is not None and not others_can(r)
            return True

        with self.write() as db:
            # A job held by a paused Mac isn't stale: its worker is frozen on purpose and carries on at Resume.
            q = ("SELECT * FROM jobs WHERE (state='queued' OR (state='running' AND lease_until<? "
                 "AND worker NOT IN (SELECT name FROM paused))) "
                 "AND NOT (kind='edit' AND EXISTS (SELECT 1 FROM jobs o WHERE o.kind='edit' AND o.id<>jobs.id "
                 "AND o.state='running' AND o.lease_until>=? "
                 "AND json_extract(o.params,'$.group')=json_extract(jobs.params,'$.group')))")
            args: list = [now, now]
            if kinds:
                q += f" AND kind IN ({','.join('?' * len(kinds))})"
                args += kinds
            cur = db.execute(q + " ORDER BY priority, id", args)
            row = None
            while row is None and (batch := cur.fetchmany(200)):
                row = next((r for r in batch if fits(r)), None)
            cur.close()
            if row is None:
                return None
            db.execute("UPDATE jobs SET state='running', worker=?, lease_until=?, attempts=attempts+1, updated=?, "
                       "progress=NULL, progress_at=? WHERE id=?", (worker, now + lease_s, now, now, row["id"]))
        return self.job(row["id"])

    def earlier_variants(self, job: dict) -> list[dict]:
        """The finished variants of the same video as this edit job: their letter and the source ranges
        they used, as the Mac reported them."""
        group = json.loads(job["params"]).get("group") if job.get("params") else None
        if not group:
            return []
        out = []
        for r in self.read("SELECT params, output FROM jobs WHERE kind='edit' AND state='done' AND id<>? "
                           "AND json_extract(params,'$.group')=? ORDER BY id", (job["id"], group)):
            data = ((json.loads(r["output"] or "{}").get("edit") or {}).get("data") or {})
            if data.get("uses"):
                out.append({"variant": json.loads(r["params"]).get("variant"), "uses": data["uses"]})
        return out

    def music_names(self) -> dict[str, str]:
        """{music id: the name it was uploaded with}, from the videos that used it (music.tidy)."""
        out = {}
        for r in self.read("SELECT json_extract(params,'$.music') m, json_extract(params,'$.music_name') n FROM jobs "
                           "WHERE kind='edit' AND json_extract(params,'$.music') IS NOT NULL ORDER BY id"):
            if r["n"]:
                out[r["m"]] = r["n"]
        return out

    def recent_uses(self, group: str | None, videos: int) -> list[list]:
        """The moments ([fp, in, out]) the last `videos` finished videos used, other than this one (`group`):
        every finished variant of each, as the Macs reported them."""
        if videos <= 0:
            return []
        groups: list[str] = []
        out: list[list] = []
        for r in self.read("SELECT params, output FROM jobs WHERE kind='edit' AND state='done' ORDER BY updated DESC, id DESC"):
            g = json.loads(r["params"] or "{}").get("group")
            if not g or g == group:
                continue
            if g not in groups:
                if len(groups) >= videos:
                    break
                groups.append(g)
            out += ((json.loads(r["output"] or "{}").get("edit") or {}).get("data") or {}).get("uses") or []
        return out

    def clip_facts(self, fps: list[str]) -> list[dict]:
        """For telling proxies from originals (proxies.py): each clip's paths, length and picture size."""
        out = []
        for i in range(0, len(fps), 500):
            part = fps[i:i + 500]
            rels: dict[str, list[str]] = {}
            for r in self.read(f"SELECT fp, rel FROM paths WHERE fp IN ({','.join('?' * len(part))})", tuple(part)):
                rels.setdefault(r["fp"], []).append(r["rel"])
            for r in self.read(f"SELECT fp, json_extract(probe, '$.duration') d, json_extract(probe, '$.width') w, "
                               f"json_extract(probe, '$.height') h FROM clips WHERE fp IN ({','.join('?' * len(part))})",
                               tuple(part)):
                out.append({"fp": r["fp"], "rels": rels.get(r["fp"], []), "duration": r["d"],
                            "pixels": (r["w"] or 0) * (r["h"] or 0)})
        return out

    def _own(self, db, job_id: int, worker: str):
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise KeyError(job_id)
        if row["state"] != "running" or row["worker"] != worker:
            raise PermissionError(f"job {job_id} is not running for {worker}")
        return row

    def heartbeat(self, job_id: int, worker: str, lease_s: float, now: float, progress: str | None = None) -> None:
        """The Mac is still on the job. `progress` is its progress mark: a new mark counts as progress. An older
        worker sends none; then every heartbeat counts, as before (no stall detection for it)."""
        with self.write() as db:
            row = self._own(db, job_id, worker)
            moved = progress is None or progress != row["progress"]
            db.execute("UPDATE jobs SET lease_until=?, updated=?, progress=?, progress_at=? WHERE id=?",
                       (now + lease_s, now, progress, now if moved else row["progress_at"], job_id))

    def _give_back(self, db, row, why: str, now: float, max_stalls: int | None = None) -> str:
        skip = json.loads(row["skip"] or "[]")
        if row["worker"] and row["worker"] not in skip:
            skip.append(row["worker"])
        stalls = (row["stalls"] or 0) + (1 if max_stalls else 0)
        state = "review" if max_stalls and stalls >= max_stalls else "queued"
        db.execute("UPDATE jobs SET state=?, worker=NULL, lease_until=NULL, progress=NULL, progress_at=NULL, "
                   "skip=?, stalls=?, error=?, updated=? WHERE id=?",
                   (state, json.dumps(skip), stalls, why[:2000], now, row["id"]))
        return state

    def release_stalled(self, now: float, stall_s: float, max_stalls: int = 3) -> list[dict]:
        """Running jobs whose Mac keeps checking in but has made no progress for stall_s: back to the queue
        for another Mac (or held for review after max_stalls). The Mac learns at its next heartbeat."""
        if not stall_s:
            return []
        out = []
        with self.write() as db:
            for row in db.execute("SELECT * FROM jobs WHERE state='running' AND progress_at IS NOT NULL "
                                  "AND progress_at < ? AND lease_until >= ? AND worker NOT IN (SELECT name FROM paused)",
                                  (now - stall_s, now)).fetchall():
                why = f"No progress on {row['worker']} for {round(stall_s / 60)} min, so it went to another Mac"
                state = self._give_back(db, row, why, now, max_stalls)
                if state == "review":
                    why = f"Stalled {max_stalls} times (last on {row['worker']}); held for a look"
                    db.execute("UPDATE jobs SET error=? WHERE id=?", (why, row["id"]))
                out.append({"id": row["id"], "worker": row["worker"], "state": state})
        return out

    def hand_on(self, job_id: int, now: float) -> None:
        """From the page: take a running job from its Mac and let another one have it."""
        with self.write() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["state"] != "running":
                raise PermissionError(f"job {job_id} isn't running")
            self._give_back(db, row, f"Handed on from {row['worker']} on the server page", now)

    def complete(self, job_id: int, worker: str, results: dict, now: float) -> None:
        with self.write() as db:
            row = self._own(db, job_id, worker)
            if not row["fp"]:
                # An edit: no clip to file results under. What the Mac made (folder, files) stays with the job;
                # its poster (a small JPEG still) goes in its own table, not in the job.
                edit = (results or {}).get("edit")
                if isinstance(edit, dict) and "poster" in edit:
                    jpeg = _poster(edit.pop("poster"))
                    if jpeg:
                        db.execute("INSERT OR REPLACE INTO posters VALUES (?, ?, ?)", (job_id, jpeg, now))
                db.execute("UPDATE jobs SET state='done', lease_until=NULL, error=NULL, output=?, updated=? WHERE id=?",
                           (json.dumps(results or {}), now, job_id))
                return
            for layer, r in (results or {}).items():
                db.execute("INSERT OR REPLACE INTO results VALUES (?,?,?,?,?)",
                           (row["fp"], layer, str(r.get("version", "")), json.dumps(r.get("data")), now))
            db.execute("UPDATE jobs SET state='done', lease_until=NULL, error=NULL, updated=? WHERE id=?", (now, job_id))

    def fail(self, job_id: int, worker: str, error: str, max_attempts: int, now: float) -> str:
        with self.write() as db:
            row = self._own(db, job_id, worker)
            state = "queued" if row["attempts"] < max_attempts else "review"
            db.execute("UPDATE jobs SET state=?, lease_until=NULL, error=?, updated=? WHERE id=?",
                       (state, error[:2000], now, job_id))
            return state

    def add_job(self, kind: str, fp: str | None, params: dict | None, now: float, priority: int | None = None) -> int:
        if kind not in PRIORITY:
            raise ValueError(f"kind must be one of {', '.join(PRIORITY)}")
        with self.write() as db:
            return db.execute("INSERT INTO jobs (kind, fp, state, priority, params, created, updated) "
                              "VALUES (?,?,'queued',?,?,?,?)",
                              (kind, fp, PRIORITY[kind] if priority is None else priority, json.dumps(params or {}),
                               now, now)).lastrowid

    def cancel(self, job_id: int) -> None:
        """Take a job that hasn't started out of the queue."""
        with self.write() as db:
            if db.execute("DELETE FROM jobs WHERE id=? AND state IN ('queued','review')", (job_id,)).rowcount == 0:
                raise KeyError(job_id)

    def get_job(self, job_id: int) -> dict | None:
        rows = self.read("SELECT * FROM jobs WHERE id=?", (job_id,))
        return dict(rows[0]) if rows else None

    def edit_jobs(self, limit: int = 300) -> list[dict]:
        return [dict(r) for r in self.read("SELECT * FROM jobs WHERE kind='edit' ORDER BY id DESC LIMIT ?", (limit,))]

    def indexed_clips_under(self, sources: list[dict]) -> dict[str, list[dict]]:
        """Indexed, present, pooled clips in the given folders or files ({root, path}; path "" = the whole
        share), or in the whole pool when sources is empty. Pooled copies of each clip come first."""
        base = (f"SELECT DISTINCT p.fp, p.root, p.rel, {POOLED} AS pooled FROM paths p JOIN clips c ON c.fp=p.fp "
                f"WHERE c.missing=0 AND {self.indexed}")
        rows = []
        if not sources:
            rows = self.read(base + f" AND {POOLED}")
        for src in sources:  # only pooled copies: the pool is what edits are made from
            root, rel = src["root"], src.get("path", "").strip("/")
            rows += self.read(base + f" AND {POOLED} AND p.root=? AND (?='' OR p.rel=? OR substr(p.rel, 1, length(?) + 1) = ? || '/')",
                              (root, rel, rel, rel, rel))
        out: dict[str, list[dict]] = {}
        for r in sorted(rows, key=lambda r: -r["pooled"]):
            paths = out.setdefault(r["fp"], [])
            if {"root": r["root"], "rel": r["rel"]} not in paths:
                paths.append({"root": r["root"], "rel": r["rel"]})
        for fp in list(out):  # every copy, so the Mac can find one it has mounted
            for p in self.read("SELECT root, rel FROM paths WHERE fp=?", (fp,)):
                if {"root": p["root"], "rel": p["rel"]} not in out[fp]:
                    out[fp].append({"root": p["root"], "rel": p["rel"]})
        return out

    def retry(self, job_id: int, now: float) -> None:
        with self.write() as db:
            if db.execute("UPDATE jobs SET state='queued', attempts=0, worker=NULL, lease_until=NULL, skip=NULL, "
                          "stalls=0, updated=? "
                          "WHERE id=? AND state IN ('review','done','dismissed')", (now, job_id)).rowcount == 0:
                raise KeyError(job_id)

    def dismiss(self, job_id: int, now: float) -> None:
        """Set a failed job aside: no longer a problem, not queued again, still retryable."""
        with self.write() as db:
            if db.execute("UPDATE jobs SET state='dismissed', updated=? WHERE id=? AND state='review'",
                          (now, job_id)).rowcount == 0:
                raise KeyError(job_id)

    def paths_for(self, fp: str) -> list[dict]:
        return [dict(r) for r in self.read("SELECT root, rel FROM paths WHERE fp=? ORDER BY root, rel", (fp,))]

    def job(self, job_id: int) -> dict | None:
        rows = self.read("SELECT * FROM jobs WHERE id=?", (job_id,))
        return dict(rows[0]) if rows else None

    def jobs(self, state: str | None = None, limit: int = 200) -> list[dict]:
        if state:
            return [dict(r) for r in self.read("SELECT * FROM jobs WHERE state=? ORDER BY id LIMIT ?", (state, limit))]
        return [dict(r) for r in self.read("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,))]

    def waiting_jobs(self, now: float) -> int:
        return self.read("SELECT COUNT(*) n FROM jobs WHERE state='queued' OR (state='running' AND lease_until<?)",
                         (now,))[0]["n"]

    def counts(self) -> dict:
        c = self.read("SELECT COUNT(*) n, COALESCE(SUM(missing),0) m, COALESCE(SUM(size),0) b FROM clips")[0]
        hours = sum(json.loads(r["probe"]).get("duration", 0) for r in self.read("SELECT probe FROM clips WHERE missing=0"))
        jobs = {s: 0 for s in JOB_STATES}
        for r in self.read("SELECT state, COUNT(*) n FROM jobs GROUP BY state"):
            jobs[r["state"]] = r["n"]
        problems = self.read("SELECT COUNT(*) n FROM problems")[0]["n"]
        pool = self.read(f"SELECT COUNT(DISTINCT p.fp) n FROM paths p JOIN clips c ON c.fp=p.fp "
                         f"WHERE c.missing=0 AND ({POOLED} OR {self.indexed})")[0]["n"]  # what edits can draw on
        indexed = self.read(f"SELECT COUNT(*) n FROM clips p WHERE p.missing=0 AND {self.indexed}")[0]["n"]
        return {"clips": c["n"] - c["m"], "missing": c["m"], "bytes": c["b"], "hours": round(hours / 3600, 2),
                "jobs": jobs, "problems": problems, "pool": {"clips": pool, "indexed": indexed}}

    def problems(self, limit: int = 100) -> list[dict]:
        return [dict(r) for r in self.read("SELECT * FROM problems ORDER BY at DESC LIMIT ?", (limit,))]


    # --- Macs reporting in, and the link's speed -----------------------------------------

    def report_worker(self, name: str, report: dict, samples: list[tuple[str, float]], now: float) -> None:
        with self.write() as db:
            db.execute("INSERT INTO workers VALUES (?,?,?,?) ON CONFLICT(name) DO UPDATE SET report=excluded.report, "
                       "last_seen=excluded.last_seen", (name, json.dumps(report), now, now))
            db.executemany("INSERT INTO speeds VALUES (?,?,?,?)", [(now, name, k, v) for k, v in samples])
            db.execute("DELETE FROM speeds WHERE at<?", (now - SPEED_KEEP_S,))

    def set_label(self, name: str, label: str, now: float) -> None:
        """The name people see for a Mac. An empty label goes back to its computer name."""
        with self.write() as db:
            if label:
                db.execute("INSERT OR REPLACE INTO labels VALUES (?, ?, ?)", (name, label, now))
            else:
                db.execute("DELETE FROM labels WHERE name=?", (name,))

    def set_paused(self, name: str, paused: bool, now: float, lease_s: float) -> None:
        """Pause a Mac from the mesh view, or resume it. At Resume, a job it held gets a fresh lease and progress
        clock, so it isn't taken for stale or stuck because of the time it sat frozen."""
        with self.write() as db:
            if paused:
                db.execute("INSERT OR IGNORE INTO paused VALUES (?, ?)", (name, now))
            else:
                db.execute("DELETE FROM paused WHERE name=?", (name,))
                db.execute("UPDATE jobs SET lease_until=?, progress_at=CASE WHEN progress_at IS NULL THEN NULL ELSE ? END "
                           "WHERE state='running' AND worker=?", (now + lease_s, now, name))

    def paused(self) -> dict[str, float]:
        return {r["name"]: r["at"] for r in self.read("SELECT name, at FROM paused")}

    def stop_worker(self, name: str, now: float) -> list[int]:
        """Stop and return to queue: pause the Mac and put the jobs it holds back in the queue for any Mac. The
        try doesn't count against the job. The Mac drops them at its next heartbeat (409)."""
        with self.write() as db:
            db.execute("INSERT OR IGNORE INTO paused VALUES (?, ?)", (name, now))
            ids = [r["id"] for r in db.execute("SELECT id FROM jobs WHERE state='running' AND worker=?", (name,))]
            db.execute("UPDATE jobs SET state='queued', worker=NULL, lease_until=NULL, progress=NULL, progress_at=NULL, "
                       "attempts=MAX(attempts-1, 0), error=?, updated=? WHERE state='running' AND worker=?",
                       (f"Stopped on {name} from the mesh view and returned to the queue", now, name))
            return ids

    def held_jobs(self) -> dict[str, int]:
        """The running job each Mac holds, by Mac."""
        return {r["worker"]: r["id"] for r in self.read("SELECT worker, id FROM jobs WHERE state='running'")}

    def poster(self, job_id: int) -> bytes | None:
        rows = self.read("SELECT jpeg FROM posters WHERE job=?", (job_id,))
        return bytes(rows[0]["jpeg"]) if rows else None

    def videos(self, recent: int = 16) -> dict:
        """For the mesh view's Videos: how many edits are done, being made and waiting, and the latest done ones
        (newest first) with whether each has a poster."""
        n = {r["state"]: r["n"] for r in self.read("SELECT state, COUNT(*) AS n FROM jobs WHERE kind='edit' GROUP BY state")}
        rows = self.read("SELECT j.id, j.params, j.worker, j.updated, p.job IS NOT NULL AS poster FROM jobs j "
                         "LEFT JOIN posters p ON p.job=j.id WHERE j.kind='edit' AND j.state='done' "
                         "ORDER BY j.updated DESC LIMIT ?", (recent,))
        return {"made": n.get("done", 0), "making": n.get("running", 0), "queued": n.get("queued", 0),
                "recent": [{"id": r["id"], "params": r["params"], "worker": r["worker"], "at": r["updated"],
                            "poster": bool(r["poster"])}
                           for r in rows]}

    # --- Claude (cloud AI) spend ---------------------------------------------------------------------------

    @staticmethod
    def month(at: float | None = None) -> str:
        """The NAS's calendar month, "2026-12": the cap starts again on the 1st."""
        return time.strftime("%Y-%m", time.localtime(at if at is not None else time.time()))

    def add_cloud_usage(self, job: int | None, worker: str, what: str, model: str, usd: float, tokens: dict,
                        at: float) -> None:
        with self.write() as db:
            db.execute("INSERT INTO cloud_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (at, self.month(at), job, worker, what, model, usd, json.dumps(tokens)))

    def cloud_spent(self, month: str) -> float:
        return float(self.read("SELECT COALESCE(SUM(usd), 0) AS s FROM cloud_usage WHERE month=?", (month,))[0]["s"])

    def cloud_average(self, what: str, last: int = 20) -> tuple[float | None, int]:
        """The average cost of the last few calls of one kind ("read the Prompt", "plan the cut"), and how many."""
        rows = self.read("SELECT usd FROM cloud_usage WHERE what=? ORDER BY at DESC LIMIT ?", (what, last))
        return (sum(r["usd"] for r in rows) / len(rows) if rows else None), len(rows)

    def cloud_by_job(self) -> dict[int, float]:
        return {r["job"]: r["s"] for r in self.read(
            "SELECT job, SUM(usd) AS s FROM cloud_usage WHERE job IS NOT NULL GROUP BY job")}

    def labels(self) -> dict[str, str]:
        return {r["name"]: r["label"] for r in self.read("SELECT name, label FROM labels")}

    def forget_worker(self, name: str) -> bool:
        """Drop a Mac that's gone for good from the live page (its link history too). Jobs it made are kept.
        If it reports again, it simply comes back."""
        with self.write() as db:
            db.execute("DELETE FROM speeds WHERE worker=?", (name,))
            return db.execute("DELETE FROM workers WHERE name=?", (name,)).rowcount > 0

    def queued_needs(self, limit: int = 2000) -> list[tuple[str, str | None]]:
        """(kind, params) of waiting jobs, for checking that some Mac can take them."""
        return [(r["kind"], r["params"]) for r in self.read(
            "SELECT kind, params FROM jobs WHERE state='queued' ORDER BY priority, id LIMIT ?", (limit,))]

    def workers(self) -> list[dict]:
        return [{"name": r["name"], "first_seen": r["first_seen"], "last_seen": r["last_seen"],
                 "report": json.loads(r["report"] or "{}")}
                for r in self.read("SELECT * FROM workers ORDER BY last_seen DESC")]

    def speeds(self, since: float) -> list[dict]:
        return [dict(r) for r in self.read("SELECT at, worker, kind, value FROM speeds WHERE at>=? ORDER BY at", (since,))]

    def clip_name(self, fp: str | None) -> str | None:
        if not fp:
            return None
        rows = self.read("SELECT root, rel FROM paths WHERE fp=? ORDER BY seen DESC LIMIT 1", (fp,))
        return f"{rows[0]['root']}/{rows[0]['rel']}" if rows else None

    def recent_jobs(self, states: tuple[str, ...], limit: int = 10) -> list[dict]:
        q = f"SELECT * FROM jobs WHERE state IN ({','.join('?' * len(states))}) ORDER BY updated DESC LIMIT ?"
        return [dict(r) for r in self.read(q, (*states, limit))]

    def queued_by_kind(self) -> dict:
        return {r["kind"]: r["n"] for r in self.read("SELECT kind, COUNT(*) n FROM jobs WHERE state='queued' GROUP BY kind")}


def now() -> float:
    return time.time()


def _poster(b64) -> bytes | None:
    """A poster as sent by the Mac: base64 JPEG, at most 200 KB. Anything else is dropped."""
    if not isinstance(b64, str) or len(b64) > 300_000:
        return None
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        return None
    return raw if raw.startswith(b"\xff\xd8") and len(raw) <= 200_000 else None
