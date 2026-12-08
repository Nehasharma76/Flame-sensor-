"""Persistent storage (SQLite): event history + sensor readings.

Survives page reloads and restarts, can be exported as CSV, and is size-limited so it
never grows without bound. Uses only the standard library.
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime
from pathlib import Path

import pandas as pd

import config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, sensor TEXT, location TEXT, event TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, sensor TEXT NOT NULL, room TEXT,
    flame INTEGER, smoke REAL, temp REAL, score REAL, status TEXT
);
CREATE INDEX IF NOT EXISTS idx_readings_sensor_ts ON readings(sensor, ts);
"""


class EventStore:
    """Thread-safe wrapper around one SQLite file (``":memory:"`` for tests)."""

    def __init__(self, path: str | Path = config.DB_FILE, max_rows: int = config.MAX_STORED_ROWS) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.executescript(_SCHEMA)
        self.max_rows = max_rows

    # --------------------------------------------------------------- writing
    def add_event(self, ts: datetime, sensor: str, location: str, event: str) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO events(ts, sensor, location, event) VALUES (?,?,?,?)",
                             (ts.isoformat(timespec="seconds"), sensor, location, event))

    def add_readings(self, ts: datetime, sensors, room_names) -> None:
        """Store one snapshot of every sensor state (``sensors`` = list of SensorState)."""
        rows = [(ts.isoformat(timespec="seconds"), s.sensor_id, room_names.get(s.room_id, s.room_id),
                 s.flame, s.smoke, s.temp, s.score, s.status) for s in sensors]
        with self._lock, self._db:
            self._db.executemany(
                "INSERT INTO readings(ts, sensor, room, flame, smoke, temp, score, status) "
                "VALUES (?,?,?,?,?,?,?,?)", rows)
            self._db.execute(
                "DELETE FROM readings WHERE id <= (SELECT MAX(id) FROM readings) - ?", (self.max_rows,))

    # --------------------------------------------------------------- reading
    def events(self, limit: int = 500) -> pd.DataFrame:
        with self._lock:
            return pd.read_sql_query(
                "SELECT ts AS Time, sensor AS Sensor, location AS Location, event AS Event "
                "FROM events ORDER BY id DESC LIMIT ?", self._db, params=(limit,))

    def readings(self, sensor: str | None = None, limit: int = 2000) -> pd.DataFrame:
        sql = "SELECT ts, sensor, room, flame, smoke, temp, score, status FROM readings"
        params: tuple = ()
        if sensor:
            sql, params = sql + " WHERE sensor = ?", (sensor,)
        with self._lock:
            return pd.read_sql_query(sql + " ORDER BY id DESC LIMIT ?", self._db, params=params + (limit,))

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {t: self._db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    for t in ("events", "readings")}

    def clear_events(self) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM events")

    def close(self) -> None:
        with self._lock:
            self._db.close()
