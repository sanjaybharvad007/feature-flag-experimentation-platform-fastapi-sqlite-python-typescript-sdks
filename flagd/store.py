"""Persistence in SQLite: flags with versions, an audit log, exposures and metric events."""
import json
import sqlite3
import threading
import time

from .rules import validate

SCHEMA = """
CREATE TABLE IF NOT EXISTS flags (
    key        TEXT PRIMARY KEY,
    config     TEXT NOT NULL,
    version    INTEGER NOT NULL,
    archived   INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    at      REAL NOT NULL,
    actor   TEXT NOT NULL,
    action  TEXT NOT NULL,
    key     TEXT NOT NULL,
    version INTEGER NOT NULL,
    before  TEXT,
    after   TEXT
);
CREATE TABLE IF NOT EXISTS exposures (
    flag    TEXT NOT NULL,
    unit    TEXT NOT NULL,
    variant TEXT NOT NULL,
    at      REAL NOT NULL,
    PRIMARY KEY (flag, unit)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS events (
    unit   TEXT NOT NULL,
    metric TEXT NOT NULL,
    value  REAL NOT NULL,
    at     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_metric_unit ON events(metric, unit);
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
INSERT OR IGNORE INTO meta VALUES ('ruleset_version', 0);
"""


class Conflict(Exception):
    """Someone else changed the flag since the caller read it."""


class NotFound(KeyError):
    pass


class Store:
    def __init__(self, path: str = ":memory:", clock=time.time):
        self._lock, self.clock = threading.RLock(), clock
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)

    # flags ---------------------------------------------------------------------------------------------
    def _query(self, sql, args=()):
        """Every read goes through here. The connection is shared between threads, and two threads stepping
        cursors on one connection at the same time return each other's rows; the lock prevents that."""
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    def _row(self, key):
        rows = self._query("SELECT config, version, archived, updated_at FROM flags WHERE key = ?", (key,))
        return rows[0] if rows else None

    def _write(self, actor, action, key, before, after, version, archived=0):
        """One transaction: the flag, the audit entry and the ruleset version change together or not at all."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("INSERT INTO flags (key, config, version, archived, updated_at) VALUES (?,?,?,?,?) "
                            "ON CONFLICT(key) DO UPDATE SET config = excluded.config, version = excluded.version, archived = excluded.archived, updated_at = excluded.updated_at",
                            (key, json.dumps(after), version, archived, self.clock()))
            self.db.execute("INSERT INTO audit_log (at, actor, action, key, version, before, after) VALUES (?,?,?,?,?,?,?)",
                            (self.clock(), actor, action, key, version, json.dumps(before) if before is not None else None, json.dumps(after)))
            self.db.execute("UPDATE meta SET value = value + 1 WHERE name = 'ruleset_version'")
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def create(self, flag: dict, actor: str) -> dict:
        flag = validate(flag)
        with self._lock:
            if self._row(flag["key"]) is not None:
                raise Conflict(f"flag {flag['key']!r} already exists")
            self._write(actor, "create", flag["key"], None, flag, 1)
            return self.get(flag["key"])

    def get(self, key: str) -> dict:
        row = self._row(key)
        if row is None:
            raise NotFound(key)
        return {"flag": json.loads(row[0]), "version": row[1], "archived": bool(row[2]), "updated_at": row[3]}

    def update(self, key: str, changes: dict, actor: str, expected_version: int = None, action: str = "update") -> dict:
        """Apply changes on top of the stored flag. With expected_version, fail if the flag moved on (optimistic locking)."""
        with self._lock:
            current = self.get(key)
            if expected_version is not None and expected_version != current["version"]:
                raise Conflict(f"flag {key!r} is at version {current['version']}, not {expected_version}")
            merged = validate({**current["flag"], **changes, "key": key})
            self._write(actor, action, key, current["flag"], merged, current["version"] + 1, int(current["archived"]))
            return self.get(key)

    def archive(self, key: str, actor: str) -> dict:
        with self._lock:
            current = self.get(key)
            self._write(actor, "archive", key, current["flag"], {**current["flag"], "enabled": False}, current["version"] + 1, archived=1)
            return self.get(key)

    def list(self, include_archived: bool = False) -> list:
        with self._lock:
            rows = self._query("SELECT key FROM flags" + ("" if include_archived else " WHERE archived = 0") + " ORDER BY key")
            return [self.get(r[0]) for r in rows]

    def ruleset(self) -> dict:
        """Everything an SDK needs to evaluate locally, with a version that changes on every write."""
        with self._lock:
            version = self.ruleset_version()
            flags = {r[0]: json.loads(r[1]) for r in self._query("SELECT key, config FROM flags WHERE archived = 0 ORDER BY key")}
        return {"version": version, "flags": flags}

    def ruleset_version(self) -> int:
        return self._query("SELECT value FROM meta WHERE name = 'ruleset_version'")[0][0]

    def audit(self, key: str = None, limit: int = 100) -> list:
        where, args = ("WHERE key = ?", (key,)) if key else ("", ())
        rows = self._query(f"SELECT at, actor, action, key, version, before, after FROM audit_log {where} ORDER BY id DESC LIMIT ?", (*args, limit))
        return [{"at": r[0], "actor": r[1], "action": r[2], "key": r[3], "version": r[4], "before": json.loads(r[5]) if r[5] else None, "after": json.loads(r[6])} for r in rows]

    # experiment data -----------------------------------------------------------------------------------
    def record_exposures(self, rows) -> int:
        """rows of (flag, unit, variant). A unit's first exposure to a flag is kept; later ones are ignored.
        Returns how many were new."""
        now = self.clock()
        with self._lock:
            before = self.db.total_changes
            self.db.execute("BEGIN")
            self.db.executemany("INSERT OR IGNORE INTO exposures (flag, unit, variant, at) VALUES (?,?,?,?)", [(f, u, v, now) for f, u, v in rows])
            self.db.execute("COMMIT")
            return self.db.total_changes - before

    def record_events(self, rows) -> int:
        """rows of (unit, metric, value)."""
        now = self.clock()
        rows = [(u, m, float(v), now) for u, m, v in rows]
        with self._lock:
            self.db.execute("BEGIN")
            self.db.executemany("INSERT INTO events (unit, metric, value, at) VALUES (?,?,?,?)", rows)
            self.db.execute("COMMIT")
        return len(rows)

    def experiment_data(self, flag: str, metric: str) -> dict:
        """Per variant: one value per exposed unit, the sum of that unit's metric events after its exposure
        (0 if none). Events before exposure are not caused by the variant and are left out."""
        rows = self._query(
            "SELECT x.variant, coalesce(sum(e.value), 0) FROM exposures x LEFT JOIN events e ON e.unit = x.unit AND e.metric = ? AND e.at >= x.at "
            "WHERE x.flag = ? GROUP BY x.variant, x.unit", (metric, flag))
        out = {}
        for variant, value in rows:
            out.setdefault(variant, []).append(value)
        return out

    def exposure_counts(self, flag: str) -> dict:
        return dict(self._query("SELECT variant, count(*) FROM exposures WHERE flag = ? GROUP BY variant", (flag,)))
