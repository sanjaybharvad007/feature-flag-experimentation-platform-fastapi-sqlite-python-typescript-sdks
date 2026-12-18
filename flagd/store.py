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
