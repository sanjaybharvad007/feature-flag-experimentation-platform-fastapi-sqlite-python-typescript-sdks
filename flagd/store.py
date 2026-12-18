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
