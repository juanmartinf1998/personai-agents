"""Scheduled tasks and the notifications inbox.

Task kinds:
- minis_watch: watches a miniature search and notifies when new models appear. No AI: 0 tokens.
- research_digest: runs the researcher every N hours on a topic and drops the report in the inbox.
  Uses tokens and counts toward your daily quota.

The scheduler checks every minute which tasks are due. On Render's free plan the server sleeps when
idle: overdue tasks catch up when it wakes (or ping it externally every 10 minutes).
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from typing import Any

from .storage import Database, new_id

TASK_KINDS = {"minis_watch", "research_digest"}
MIN_EVERY_HOURS = {"minis_watch": 6, "research_digest": 24}
MAX_TASKS = 20
DEMO_TTL_S = 24 * 3600


class Scheduler:
    def __init__(
        self,
        db: Database,
        searcher: Any,
        research_factory: Callable[..., Any],
        can_spend: Callable[[], bool] = lambda: True,
        default_model: str = "claude-haiku-5-5",
        on_tick: Callable[[], None] | None = None,
    ) -> None:
        self.db = db
        self.searcher = searcher
        self.research_factory = research_factory
        self.can_spend = can_spend
        self.default_model = default_model
        self.on_tick = on_tick
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._run_lock = threading.Lock()

    # ---------- CRUD ----------

    def create(self, workspace: str, kind: str, title: str, params: dict[str, Any], every_hours: int,
               run_now: bool = True) -> dict[str, Any]:
        if kind not in TASK_KINDS:
            raise ValueError("Unknown task kind.")
        count = self.db.one("SELECT COUNT(*) n FROM tasks WHERE workspace=?", (workspace,))
        if count and count["n"] >= MAX_TASKS:
            raise ValueError(f"At most {MAX_TASKS} tasks.")
        every = max(int(every_hours), MIN_EVERY_HOURS[kind])
        task_id = new_id()
        now = time.time()
        self.db.execute(
            "INSERT INTO tasks (id, workspace, kind, title, params, every_hours, next_run, last_run, enabled, "
            "state, created, last_status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_id, workspace, kind, title[:120], json.dumps(params), every, now if run_now else now + every * 3600,
             None, 1, "{}", now, None),
        )
        return self.get(workspace, task_id) or {}

    def get(self, workspace: str, task_id: str) -> dict[str, Any] | None:
        row = self.db.one("SELECT * FROM tasks WHERE workspace=? AND id=?", (workspace, task_id))
        return self._public(row) if row else None

    def list(self, workspace: str) -> list[dict[str, Any]]:
        return [self._public(r) for r in self.db.query(
            "SELECT * FROM tasks WHERE workspace=? ORDER BY created DESC", (workspace,))]

    def update(self, workspace: str, task_id: str, enabled: bool) -> None:
        self.db.execute("UPDATE tasks SET enabled=? WHERE workspace=? AND id=?", (int(enabled), workspace, task_id))

    def delete(self, workspace: str, task_id: str) -> None:
        self.db.execute("DELETE FROM tasks WHERE workspace=? AND id=?", (workspace, task_id))

    @staticmethod
    def _public(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        out["params"] = json.loads(out.get("params") or "{}")
        out.pop("state", None)
        out["enabled"] = bool(out["enabled"])
        return out

    # ---------- Inbox ----------

    def notify(self, workspace: str, title: str, body: str, items: list[dict[str, Any]] | None = None,
               task_id: str | None = None) -> None:
        self.db.execute("INSERT INTO inbox VALUES (?,?,?,?,?,?,?,?)",
                        (new_id(), workspace, time.time(), task_id, title[:160], body, json.dumps(items or []), 0))
        # keep the latest 100 notifications per workspace
        self.db.execute(
            "DELETE FROM inbox WHERE workspace=? AND id NOT IN "
            "(SELECT id FROM inbox WHERE workspace=? ORDER BY ts DESC LIMIT 100)", (workspace, workspace))

    def inbox(self, workspace: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT * FROM inbox WHERE workspace=? ORDER BY ts DESC LIMIT ?", (workspace, limit))
        for r in rows:
            r["items"] = json.loads(r["items"] or "[]")
            r["read"] = bool(r["read"])
        return rows

    def unread(self, workspace: str) -> int:
        row = self.db.one("SELECT COUNT(*) n FROM inbox WHERE workspace=? AND read=0", (workspace,))
        return row["n"] if row else 0

    def mark_read(self, workspace: str, ids: list[str] | None = None) -> None:
        if ids:
            self.db.execute(f"UPDATE inbox SET read=1 WHERE workspace=? AND id IN ({','.join('?' * len(ids))})",
                            (workspace, *ids))
        else:
            self.db.execute("UPDATE inbox SET read=1 WHERE workspace=?", (workspace,))

    # ---------- Running ----------

    def run_task(self, task_id: str) -> str:
        row = self.db.one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not row:
            return "not found"
        params = json.loads(row["params"] or "{}")
        state = json.loads(row["state"] or "{}")
        try:
            if row["kind"] == "minis_watch":
                status = self._run_minis_watch(row, params, state)
            else:
                status = self._run_research(row, params)
        except Exception as exc:  # noqa: BLE001 — a failing task must not stop the rest
            status = f"error: {type(exc).__name__}: {exc}"[:200]
        now = time.time()
        self.db.execute("UPDATE tasks SET last_run=?, next_run=?, state=?, last_status=? WHERE id=?",
                        (now, now + row["every_hours"] * 3600, json.dumps(state), status, task_id))
        return status

    def _run_minis_watch(self, row: dict[str, Any], params: dict[str, Any], state: dict[str, Any]) -> str:
        results, errors = self.searcher.search(params.get("query", ""), params.get("sites") or ["printables"])
        seen = set(state.get("seen", []))
        first_run = not state.get("initialized")
        fresh = [r for r in results if r.url not in seen]
        state["seen"] = list(seen | {r.url for r in results})[-500:]
        state["initialized"] = True
        items = [r.as_dict() for r in fresh[:12]]
        if first_run:
            self.notify(row["workspace"], f"👀 Watching “{params.get('query')}”",
                        f"Found {len(results)} models today. I'll let you know when new ones appear.", items[:6],
                        row["id"])
            return f"initial: {len(results)} models"
        if fresh:
            self.notify(row["workspace"], f"🆕 {len(fresh)} new models: “{params.get('query')}”",
                        "These models appeared since the last check.", items, row["id"])
        return f"{len(fresh)} new" + (f" · errors: {', '.join(errors)}" if errors else "")

    def _run_research(self, row: dict[str, Any], params: dict[str, Any]) -> str:
        if not self.can_spend():
            return "skipped: no daily quota left"
        agent = self.research_factory(model=params.get("model") or self.default_model, max_steps=8, max_words=500)
        result = agent.run(params.get("question", ""))
        cost = result.cost_usd
        footer = f"\n\n---\n*{result.usage.total_input + result.usage.output_tokens:,} tokens" + (
            f" · US$ {cost:.4f}*" if cost is not None else "*")
        self.notify(row["workspace"], f"📰 {row['title']}", (result.report or "No report.") + footer, None,
                    row["id"])
        return "ok"

    def run_due(self) -> int:
        if not self._run_lock.acquire(blocking=False):
            return 0
        try:
            due = self.db.query("SELECT id FROM tasks WHERE enabled=1 AND next_run <= ? ORDER BY next_run",
                                (time.time(),))
            for row in due:
                self.run_task(row["id"])
            if self.on_tick:
                self.on_tick()
            return len(due)
        finally:
            self._run_lock.release()

    def start(self, interval_s: int = 60) -> None:
        if self._thread or os.environ.get("SCHEDULER", "1") in {"0", "false", "no"}:
            return

        def loop() -> None:
            if self._stop.wait(5):  # first pass shortly after startup: catches up on overdue tasks
                return
            self.run_due()
            while not self._stop.wait(interval_s):
                self.run_due()

        self._thread = threading.Thread(target=loop, daemon=True, name="scheduler")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
