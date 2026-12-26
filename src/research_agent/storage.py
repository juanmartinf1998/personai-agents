"""Server SQLite database: traces, scheduled tasks, inbox and documents (RAG).

Stored in DATA_DIR (default ./data). On Render's free plan the disk is wiped on restart: to keep the
data, mount a persistent disk and point DATA_DIR at it.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS traces (
    id TEXT PRIMARY KEY, ts REAL, role TEXT, agent TEXT, model TEXT, question TEXT, status TEXT,
    duration_ms INTEGER, llm_calls INTEGER, tool_calls INTEGER, input_tokens INTEGER, output_tokens INTEGER,
    cache_read INTEGER, cache_write INTEGER, cost_usd REAL, error TEXT, spans TEXT
);
CREATE INDEX IF NOT EXISTS traces_ts ON traces(ts);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, workspace TEXT, kind TEXT, title TEXT, params TEXT, every_hours INTEGER,
    next_run REAL, last_run REAL, enabled INTEGER DEFAULT 1, state TEXT, created REAL, last_status TEXT
);

CREATE TABLE IF NOT EXISTS inbox (
    id TEXT PRIMARY KEY, workspace TEXT, ts REAL, task_id TEXT, title TEXT, body TEXT, items TEXT,
    read INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS inbox_ws ON inbox(workspace, ts);

CREATE TABLE IF NOT EXISTS rag_docs (
    id TEXT PRIMARY KEY, workspace TEXT, name TEXT, ts REAL, pages INTEGER, chunks INTEGER, chars INTEGER,
    embedder TEXT
);
CREATE TABLE IF NOT EXISTS rag_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id TEXT, workspace TEXT, idx INTEGER, page INTEGER,
    text TEXT, embedding BLOB
);
CREATE INDEX IF NOT EXISTS rag_chunks_ws ON rag_chunks(workspace);
"""


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Database:
    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            data_dir = Path(os.environ.get("DATA_DIR", "data"))
            data_dir.mkdir(parents=True, exist_ok=True)
            path = data_dir / "agents.db"
        self.path = str(path)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.execute("PRAGMA journal_mode=WAL") if self.path != ":memory:" else None

    def execute(self, sql: str, params: tuple | list = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def executemany(self, sql: str, rows: list[tuple]) -> None:
        with self.lock:
            self.conn.executemany(sql, rows)
            self.conn.commit()

    def query(self, sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None


# ---------- Traces ----------

class Trace:
    """Collects the events of one run (model calls, tools) for the dashboard."""

    def __init__(self, agent: str, role: str, model: str, question: str) -> None:
        self.id = new_id()
        self.ts = time.time()
        self.t0 = time.perf_counter()
        self.agent, self.role, self.model, self.question = agent, role, model, question[:300]
        self.spans: list[dict[str, Any]] = []
        self.error: str | None = None

    def offset(self) -> int:
        return int((time.perf_counter() - self.t0) * 1000)

    def record(self, kind: str, data: dict[str, Any]) -> None:
        at = self.offset()
        if kind == "llm_call":
            self.spans.append({"type": "llm", "end": at, "start": at - data.get("duration_ms", 0), **{
                k: data.get(k) for k in ("step", "duration_ms", "input_tokens", "output_tokens", "cache_read",
                                         "cache_write", "stop_reason", "tools")}})
        elif kind == "tool_result":
            self.spans.append({"type": "tool", "end": at, "start": at - (data.get("duration_ms") or 0),
                               "name": data.get("name"), "duration_ms": data.get("duration_ms"),
                               "error": bool(data.get("error")), "step": data.get("step")})
        elif kind == "subagent" and data.get("status") in {"start", "done"}:
            self.spans.append({"type": "subagent", "at": at, "status": data["status"],
                               "agent": data.get("agent")})
        elif kind == "error":
            self.error = str(data.get("message", ""))[:500]

    def save(self, db: Database, summary: dict[str, Any] | None) -> None:
        s = summary or {}
        db.execute(
            "INSERT INTO traces VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.id, self.ts, self.role, self.agent, self.model, self.question,
                "error" if self.error else "ok", self.offset(),
                sum(1 for x in self.spans if x["type"] == "llm"),
                sum(1 for x in self.spans if x["type"] == "tool"),
                s.get("input_tokens", 0), s.get("output_tokens", 0),
                s.get("cache_read_tokens", 0), s.get("cache_write_tokens", 0),
                s.get("cost_usd"), self.error, json.dumps(self.spans),
            ),
        )


def trace_stats(db: Database, days: int = 30) -> dict[str, Any]:
    since = time.time() - days * 86400
    day_start = time.time() - (time.time() % 86400)
    total = db.one(
        "SELECT COUNT(*) runs, COALESCE(SUM(cost_usd),0) cost, COALESCE(AVG(duration_ms),0) avg_ms, "
        "COALESCE(SUM(input_tokens),0) inp, COALESCE(SUM(cache_read),0) cread, COALESCE(SUM(cache_write),0) cwrite, "
        "COALESCE(SUM(output_tokens),0) outp, SUM(status='error') errors FROM traces WHERE ts >= ?", (since,)) or {}
    today = db.one("SELECT COUNT(*) runs, COALESCE(SUM(cost_usd),0) cost FROM traces WHERE ts >= ?",
                   (day_start,)) or {}
    by_day = db.query(
        "SELECT date(ts, 'unixepoch', 'localtime') day, agent, COALESCE(SUM(cost_usd),0) cost, COUNT(*) runs "
        "FROM traces WHERE ts >= ? GROUP BY day, agent ORDER BY day", (since,))
    by_agent = db.query(
        "SELECT agent, COUNT(*) runs, COALESCE(SUM(cost_usd),0) cost, COALESCE(AVG(duration_ms),0) avg_ms "
        "FROM traces WHERE ts >= ? GROUP BY agent ORDER BY runs DESC", (since,))
    by_model = db.query(
        "SELECT model, COUNT(*) runs, COALESCE(SUM(cost_usd),0) cost, COALESCE(AVG(duration_ms),0) avg_ms "
        "FROM traces WHERE ts >= ? GROUP BY model ORDER BY runs DESC", (since,))
    all_input = (total.get("inp") or 0) + (total.get("cread") or 0) + (total.get("cwrite") or 0)
    return {
        "days": days,
        "runs": total.get("runs") or 0,
        "errors": total.get("errors") or 0,
        "cost_usd": total.get("cost") or 0,
        "avg_ms": round(total.get("avg_ms") or 0),
        "output_tokens": total.get("outp") or 0,
        "input_tokens": all_input,
        "cache_hit_rate": round((total.get("cread") or 0) / all_input, 3) if all_input else 0,
        "today_runs": today.get("runs") or 0,
        "today_cost": today.get("cost") or 0,
        "by_day": by_day,
        "by_agent": by_agent,
        "by_model": by_model,
    }
