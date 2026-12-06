"""Season catalog. SQLite here; the production version is PostgreSQL on the NAS with the same tables.

One row per clip (keyed by content fingerprint, so moved or renamed files are recognised),
one row per candidate moment with raw features, and a record of every edit and the source
ranges it used, so later edits can avoid repeating them.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS clips (
    fp TEXT PRIMARY KEY, path TEXT NOT NULL, name TEXT NOT NULL,
    day TEXT, shot_at TEXT, camera TEXT, duration REAL,
    probe TEXT, crop TEXT, analysis_version TEXT,
    unusable_s REAL DEFAULT 0, ingested_at TEXT
);
CREATE TABLE IF NOT EXISTS moments (
    id INTEGER PRIMARY KEY, fp TEXT NOT NULL REFERENCES clips(fp),
    start REAL, end REAL, shot INTEGER,
    motion REAL, sharp REAL, loud REAL, onset REAL, luma REAL,
    cull TEXT, cue TEXT, cue_text TEXT, descr BLOB
);
CREATE INDEX IF NOT EXISTS moments_fp ON moments(fp);
CREATE TABLE IF NOT EXISTS edits (
    id INTEGER PRIMARY KEY, created TEXT, name TEXT, length REAL, out_dir TEXT, params TEXT
);
CREATE TABLE IF NOT EXISTS uses (
    edit_id INTEGER REFERENCES edits(id), fp TEXT, src_in REAL, src_out REAL
);
"""

MOMENT_COLS = ("start", "end", "shot", "motion", "sharp", "loud", "onset", "luma", "cull", "cue", "cue_text")


class Catalog:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # --- clips ------------------------------------------------------------------
    def clip(self, fp: str) -> dict | None:
        r = self.db.execute("SELECT * FROM clips WHERE fp=?", (fp,)).fetchone()
        return self._clip(r) if r else None

    def clips(self, days: list[str] | None = None) -> list[dict]:
        q, args = "SELECT * FROM clips", []
        if days:
            q += f" WHERE day IN ({','.join('?' * len(days))})"
            args = days
        return [self._clip(r) for r in self.db.execute(q + " ORDER BY day, COALESCE(shot_at, ''), name", args)]

    @staticmethod
    def _clip(r) -> dict:
        d = dict(r)
        d["probe"] = json.loads(d["probe"]) if d["probe"] else {}
        d["crop"] = json.loads(d["crop"]) if d["crop"] else {"top": 0, "bottom": 0}
        return d

    def update_path(self, fp: str, path: str) -> None:
        self.db.execute("UPDATE clips SET path=?, name=? WHERE fp=?", (path, Path(path).name, fp))
        self.db.commit()

    def put_clip(self, clip: dict, rows: list[dict]) -> None:
        with self.db:
            self.db.execute("DELETE FROM moments WHERE fp=?", (clip["fp"],))
            self.db.execute(
                "INSERT OR REPLACE INTO clips (fp,path,name,day,shot_at,camera,duration,probe,crop,"
                "analysis_version,unusable_s,ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (clip["fp"], clip["path"], clip["name"], clip["day"], clip["shot_at"], clip["camera"],
                 clip["duration"], json.dumps(clip["probe"]), json.dumps(clip["crop"]),
                 clip["analysis_version"], clip.get("unusable_s", 0.0), datetime.now().isoformat(timespec="seconds")),
            )
            self.db.executemany(
                f"INSERT INTO moments (fp,{','.join(MOMENT_COLS)},descr) VALUES (?,{','.join('?' * len(MOMENT_COLS))},?)",
                [(clip["fp"], *(r[c] for c in MOMENT_COLS),
                  None if r.get("desc") is None else np.asarray(r["desc"], dtype=np.float16).tobytes())
                 for r in rows],
            )

    # --- moments ----------------------------------------------------------------
    def moments(self, fps: list[str]) -> list[dict]:
        if not fps:
            return []
        out = []
        q = (f"SELECT m.*, c.camera, c.day FROM moments m JOIN clips c ON c.fp=m.fp "
             f"WHERE m.fp IN ({','.join('?' * len(fps))})")
        for r in self.db.execute(q, fps):
            d = dict(r)
            b = d.pop("descr")
            d["desc"] = np.frombuffer(b, dtype=np.float16) if b else None
            out.append(d)
        return out

    # --- edits and reuse -----------------------------------------------------------
    def record_edit(self, name: str, length: float, out_dir: str, params: dict, clips: list[dict]) -> int:
        with self.db:
            cur = self.db.execute(
                "INSERT INTO edits (created,name,length,out_dir,params) VALUES (?,?,?,?,?)",
                (datetime.now().isoformat(timespec="seconds"), name, length, out_dir, json.dumps(params)),
            )
            eid = cur.lastrowid
            self.db.executemany("INSERT INTO uses (edit_id,fp,src_in,src_out) VALUES (?,?,?,?)",
                                [(eid, c["fp"], c["src_in"], c["src_out"]) for c in clips])
        return eid

    def recent_uses(self, last_n_edits: int) -> list[tuple[str, float, float]]:
        if last_n_edits <= 0:
            return []
        q = ("SELECT fp, src_in, src_out FROM uses WHERE edit_id IN "
             "(SELECT id FROM edits ORDER BY id DESC LIMIT ?)")
        return [(r["fp"], r["src_in"], r["src_out"]) for r in self.db.execute(q, (last_n_edits,))]

    def uses_for_group(self, group: str) -> list[tuple[str, float, float]]:
        """Source ranges used by earlier variants of one queued video, so the next variant picks others."""
        q = ("SELECT fp, src_in, src_out FROM uses WHERE edit_id IN "
             "(SELECT id FROM edits WHERE json_extract(params, '$.group') = ?)")
        return [(r["fp"], r["src_in"], r["src_out"]) for r in self.db.execute(q, (group,))]

    def cuts_for_group(self, group: str) -> list[tuple[str, list[tuple[str, float, float]]]]:
        """Each earlier variant of one queued video: its name and the source ranges it used."""
        q = "SELECT id, name FROM edits WHERE json_extract(params, '$.group') = ? ORDER BY id"
        return [(e["name"], [(r["fp"], r["src_in"], r["src_out"]) for r in
                             self.db.execute("SELECT fp, src_in, src_out FROM uses WHERE edit_id = ?", (e["id"],))])
                for e in self.db.execute(q, (group,)).fetchall()]

    def edit_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM edits").fetchone()[0]
