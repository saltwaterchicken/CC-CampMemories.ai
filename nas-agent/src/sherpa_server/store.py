"""The season catalog and the overnight job queue, in one SQLite file in the data folder.

SQLite keeps the server app a single container that installs the same way on every NAS. One writer
(the Mac) plus the scanner is far below what SQLite handles. The plan's PostgreSQL can replace it later
behind the same HTTP API, without touching the Mac side.

Nothing is ever deleted from the catalog: a clip whose file disappears is marked missing, and its
analysis is kept, so moving footage back (or restoring it) costs nothing.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA_VERSION = 1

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
    worker TEXT, lease_until REAL, created REAL, updated REAL, error TEXT
);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state, id);
CREATE TABLE IF NOT EXISTS results (
    fp TEXT, layer TEXT, version TEXT, data TEXT, updated REAL, PRIMARY KEY (fp, layer)
);
CREATE TABLE IF NOT EXISTS problems (root TEXT, rel TEXT, error TEXT, at REAL, PRIMARY KEY (root, rel));
"""

JOB_STATES = ("queued", "running", "done", "review")


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._lock = threading.Lock()  # one writer at a time; reads stay concurrent
        db = self._db()
        db.executescript(SCHEMA)  # runs as its own transaction
        db.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))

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
        """Record a file. Returns True when the clip is new to the catalog (and queues it for analysis)."""
        with self.write() as db:
            new = db.execute("SELECT 1 FROM clips WHERE fp=?", (fp,)).fetchone() is None
            if new:
                db.execute("INSERT INTO clips (fp, size, probe, first_seen) VALUES (?,?,?,?)",
                           (fp, size, json.dumps(probe), now))
                db.execute("INSERT INTO jobs (kind, fp, state, created, updated) VALUES ('analyze', ?, 'queued', ?, ?)",
                           (fp, now, now))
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

    # --- analysis results ------------------------------------------------------------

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

    def claim(self, worker: str, lease_s: float, now: float, kinds: list[str] | None = None) -> dict | None:
        """Hand the oldest waiting job to a worker. A running job whose lease ran out (the Mac slept or
        crashed) counts as waiting again."""
        with self.write() as db:
            q = "SELECT * FROM jobs WHERE (state='queued' OR (state='running' AND lease_until<?))"
            args: list = [now]
            if kinds:
                q += f" AND kind IN ({','.join('?' * len(kinds))})"
                args += kinds
            row = db.execute(q + " ORDER BY id LIMIT 1", args).fetchone()
            if row is None:
                return None
            db.execute("UPDATE jobs SET state='running', worker=?, lease_until=?, attempts=attempts+1, updated=? WHERE id=?",
                       (worker, now + lease_s, now, row["id"]))
        return self.job(row["id"])

    def _own(self, db, job_id: int, worker: str):
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise KeyError(job_id)
        if row["state"] != "running" or row["worker"] != worker:
            raise PermissionError(f"job {job_id} is not running for {worker}")
        return row

    def heartbeat(self, job_id: int, worker: str, lease_s: float, now: float) -> None:
        with self.write() as db:
            self._own(db, job_id, worker)
            db.execute("UPDATE jobs SET lease_until=?, updated=? WHERE id=?", (now + lease_s, now, job_id))

    def complete(self, job_id: int, worker: str, results: dict, now: float) -> None:
        with self.write() as db:
            row = self._own(db, job_id, worker)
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

    def retry(self, job_id: int, now: float) -> None:
        with self.write() as db:
            if db.execute("UPDATE jobs SET state='queued', attempts=0, worker=NULL, lease_until=NULL, updated=? "
                          "WHERE id=? AND state IN ('review','done')", (now, job_id)).rowcount == 0:
                raise KeyError(job_id)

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
        return {"clips": c["n"] - c["m"], "missing": c["m"], "bytes": c["b"], "hours": round(hours / 3600, 2),
                "jobs": jobs, "problems": problems}

    def problems(self, limit: int = 100) -> list[dict]:
        return [dict(r) for r in self.read("SELECT * FROM problems ORDER BY at DESC LIMIT ?", (limit,))]


def now() -> float:
    return time.time()
