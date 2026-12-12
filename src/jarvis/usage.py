"""LLM usage log (SQLite). Standard library only, so the client fallback can log too."""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  pantheon TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  input_tokens INTEGER DEFAULT 0,
  output_tokens INTEGER DEFAULT 0,
  status INTEGER,
  ms INTEGER,
  via TEXT DEFAULT 'gateway'
);
CREATE INDEX IF NOT EXISTS calls_by_day ON calls (pantheon, ts);
"""


def _db() -> sqlite3.Connection:
    config.ensure_home()
    conn = sqlite3.connect(config.home() / "jarvis.db", timeout=5)
    conn.executescript(SCHEMA)
    return conn


def record(pantheon: str, provider: str, model: str, input_tokens: int = 0, output_tokens: int = 0,
           status: int | None = None, ms: int | None = None, via: str = "gateway") -> None:
    with _db() as conn:
        conn.execute(
            "INSERT INTO calls (ts, pantheon, provider, model, input_tokens, output_tokens, status, ms, via)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (time.time(), pantheon, provider, model, input_tokens or 0, output_tokens or 0, status, ms, via),
        )


def _midnight() -> float:
    now = datetime.now()
    return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def today(pantheon: str) -> tuple[int, int]:
    """(requests, tokens) used by `pantheon` since local midnight."""
    with _db() as conn:
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(input_tokens + output_tokens), 0) FROM calls WHERE pantheon=? AND ts>=?",
            (pantheon, _midnight()),
        ).fetchone()
    return int(row[0]), int(row[1])


def summary(days: int = 7) -> list[dict]:
    since = time.time() - days * 86400
    with _db() as conn:
        rows = conn.execute(
            "SELECT pantheon, provider, model, COUNT(*), SUM(input_tokens), SUM(output_tokens),"
            " SUM(CASE WHEN status >= 400 THEN 1 ELSE 0 END), MAX(ts)"
            " FROM calls WHERE ts>=? GROUP BY pantheon, provider, model ORDER BY MAX(ts) DESC",
            (since,),
        ).fetchall()
    return [
        {"pantheon": r[0], "provider": r[1], "model": r[2], "calls": r[3], "input_tokens": r[4] or 0,
         "output_tokens": r[5] or 0, "errors": r[6] or 0, "last": datetime.fromtimestamp(r[7]).isoformat(timespec="seconds")}
        for r in rows
    ]
