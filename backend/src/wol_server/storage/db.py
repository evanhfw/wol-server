"""SQLite persistence for samples, schedules, and key-value state."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any

from wol_server.core.config import get_env_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
  ts INTEGER NOT NULL,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  ok INTEGER NOT NULL,
  rtt REAL,
  data TEXT
);
CREATE INDEX IF NOT EXISTS idx_samples_lookup ON samples(kind, name, ts);
CREATE TABLE IF NOT EXISTS state (
  k TEXT PRIMARY KEY,
  v TEXT,
  updated INTEGER
);
CREATE TABLE IF NOT EXISTS schedules (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  host TEXT NOT NULL,
  action TEXT NOT NULL,
  at TEXT NOT NULL,
  days TEXT NOT NULL DEFAULT '*',
  enabled INTEGER NOT NULL DEFAULT 1,
  last_run TEXT
);
"""

_db_lock = threading.Lock()
_initialized_paths: set[str] = set()


def _db_path() -> str:
    return get_env_settings()["db_path"]


def ensure_db(db_path: str | None = None) -> str:
    """Create SQLite schema and WAL mode if not yet initialized for this path."""
    path = db_path or _db_path()
    if path in _initialized_paths:
        return path
    with _db_lock:
        if path in _initialized_paths:
            return path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(path, timeout=5)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.chmod(path + suffix, 0o600)
            except OSError:
                pass
        _initialized_paths.add(path)
    return path


@contextmanager
def db_conn():
    """Yield a SQLite connection with Row factory and auto-commit."""
    path = ensure_db()
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def record_sample(kind: str, name: str, ok: bool, rtt: float | None = None, data: Any = None) -> None:
    with db_conn() as c:
        c.execute(
            "INSERT INTO samples(ts,kind,name,ok,rtt,data) VALUES(?,?,?,?,?,?)",
            (
                int(time.time()),
                kind,
                name,
                1 if ok else 0,
                rtt,
                json.dumps(data, separators=(",", ":")) if data is not None else None,
            ),
        )


def prune_samples() -> None:
    retention_days = get_env_settings()["retention_days"]
    cutoff = int(time.time()) - retention_days * 86400
    with db_conn() as c:
        c.execute("DELETE FROM samples WHERE ts < ?", (cutoff,))


def host_tail(name: str, limit: int = 30) -> list[float]:
    with db_conn() as c:
        rows = c.execute(
            "SELECT rtt FROM samples WHERE kind='host' AND name=? AND rtt IS NOT NULL "
            "ORDER BY ts DESC LIMIT ?",
            (name, limit),
        ).fetchall()
    return [round(r["rtt"], 1) for r in reversed(rows)]


def host_uptime(name: str, hours: int = 24) -> float | None:
    since = int(time.time()) - hours * 3600
    with db_conn() as c:
        row = c.execute(
            "SELECT AVG(ok) a FROM samples WHERE kind='host' AND name=? AND ts>=?",
            (name, since),
        ).fetchone()
    return round(row["a"] * 100, 1) if row and row["a"] is not None else None


def service_uptime(name: str, hours: int = 24) -> float | None:
    since = int(time.time()) - hours * 3600
    with db_conn() as c:
        row = c.execute(
            "SELECT AVG(ok) a FROM samples WHERE kind='service' AND name=? AND ts>=?",
            (name, since),
        ).fetchone()
    return round(row["a"] * 100, 1) if row and row["a"] is not None else None


def host_bars(name: str, hours: int = 24, buckets: int = 96) -> list[float | None]:
    bucket = max(60, (hours * 3600) // buckets)
    end = (int(time.time()) // bucket) * bucket
    since = end - (buckets - 1) * bucket
    with db_conn() as c:
        rows = c.execute(
            "SELECT (ts/?)*? b, AVG(ok) a FROM samples "
            "WHERE kind='host' AND name=? AND ts>=? GROUP BY b ORDER BY b",
            (bucket, bucket, name, since),
        ).fetchall()
    out: list[float | None] = [None] * buckets
    for r in rows:
        idx = int((r["b"] - since) // bucket)
        if 0 <= idx < buckets:
            out[idx] = round(r["a"], 2)
    return out


def has_been_online(name: str, hours: int = 168) -> bool:
    with db_conn() as c:
        row = c.execute(
            "SELECT 1 FROM samples WHERE kind='host' AND name=? AND ok=1 AND ts>=? LIMIT 1",
            (name, int(time.time()) - hours * 3600),
        ).fetchone()
    return bool(row)


def history_buckets(hours: int = 24) -> dict[str, Any]:
    hours = max(1, min(168, int(hours)))
    bucket = 300 if hours <= 24 else 1800
    since = int(time.time()) - hours * 3600
    out: dict[str, list[dict[str, Any]]] = {}
    with db_conn() as c:
        rows = c.execute(
            "SELECT name, (ts/?)*? b, AVG(ok) up, AVG(rtt) rtt, COUNT(*) n "
            "FROM samples WHERE kind='host' AND ts>=? GROUP BY name, b ORDER BY b",
            (bucket, bucket, since),
        ).fetchall()
    for r in rows:
        out.setdefault(r["name"], []).append({
            "ts": r["b"],
            "up": round(r["up"], 2),
            "rtt": round(r["rtt"], 1) if r["rtt"] is not None else None,
            "n": r["n"],
        })
    return {"hours": hours, "bucket": bucket, "hosts": out}


def list_schedules() -> list[dict[str, Any]]:
    with db_conn() as c:
        rows = c.execute("SELECT * FROM schedules ORDER BY at, id").fetchall()
    return [dict(r) for r in rows]


def add_schedule(host: str, action: str, at: str, days: str) -> int:
    with db_conn() as c:
        cur = c.execute(
            "INSERT INTO schedules(host,action,at,days,enabled) VALUES(?,?,?,?,1)",
            (host, action, at, days),
        )
        return int(cur.lastrowid)


def delete_schedule(sid: int) -> int:
    with db_conn() as c:
        return c.execute("DELETE FROM schedules WHERE id=?", (sid,)).rowcount


def toggle_schedule(sid: int) -> dict[str, Any] | None:
    with db_conn() as c:
        c.execute("UPDATE schedules SET enabled=1-enabled WHERE id=?", (sid,))
        row = c.execute("SELECT * FROM schedules WHERE id=?", (sid,)).fetchone()
    return dict(row) if row else None


def mark_schedule_run(sid: int, day: str) -> bool:
    with db_conn() as c:
        cur = c.execute(
            "UPDATE schedules SET last_run=? WHERE id=? AND (last_run IS NULL OR last_run<>?)",
            (day, sid, day),
        )
        return cur.rowcount == 1


def set_state(key: str, value: Any) -> None:
    with db_conn() as c:
        c.execute(
            "INSERT INTO state(k,v,updated) VALUES(?,?,?) "
            "ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated=excluded.updated",
            (key, str(value), int(time.time())),
        )


def get_state(key: str) -> str | None:
    with db_conn() as c:
        row = c.execute("SELECT v FROM state WHERE k=?", (key,)).fetchone()
    return row["v"] if row else None


def del_state(key: str) -> None:
    with db_conn() as c:
        c.execute("DELETE FROM state WHERE k=?", (key,))


def set_expected_off(name: str, seconds: int | None = None) -> None:
    set_state(f"off:{name}", "inf" if seconds is None else str(int(time.time()) + seconds))


def expected_off(name: str) -> bool:
    v = get_state(f"off:{name}")
    if v == "inf":
        return True
    return v is not None and v.isdigit() and int(v) > time.time()


def clear_expected_off(name: str) -> None:
    del_state(f"off:{name}")
