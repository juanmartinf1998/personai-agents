"""Finance agent: answers questions by querying the transactions with SQL and drawing charts."""

from __future__ import annotations

import sqlite3
import time
from datetime import date
from typing import Any

from ..agent import LANGUAGE_RULE, ResearchResult, ToolAgent
from .categorize import CATEGORIES
from .currency import describe as describe_currency

MAX_SQL_ROWS = 60
SQL_TIMEOUT_S = 3
CHART_TYPES = {"bar", "hbar", "line"}

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "run_sql",
        "description": (
            "Runs a read-only SQL query (SQLite) on the `transactions` table and returns up to "
            f"{MAX_SQL_ROWS} rows. Columns: id INTEGER, date TEXT 'YYYY-MM-DD', month TEXT 'YYYY-MM', "
            "description TEXT, amount REAL (negative = expense, positive = income), category TEXT. "
            "To add up expenses use -SUM(amount) with WHERE amount < 0."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "A single SELECT statement."}},
            "required": ["query"],
        },
    },
    {
        "name": "make_chart",
        "description": (
            "Shows the user a chart next to your answer. Use it when it helps to see a comparison or a "
            "trend (at most 2 per answer). Values must come from run_sql."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": sorted(CHART_TYPES),
                    "description": "hbar for rankings by category or merchant; line or bar for monthly trends.",
                },
                "title": {"type": "string"},
                "labels": {"type": "array", "items": {"type": "string"}, "maxItems": 40},
                "series": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "values": {"type": "array", "items": {"type": "number"}},
                        },
                        "required": ["name", "values"],
                    },
                },
                "format": {"type": "string", "enum": ["currency", "number"], "default": "currency"},
            },
            "required": ["type", "title", "labels", "series"],
        },
    },
]

SYSTEM_PROMPT = """You are a personal finance assistant. Today is {today}.
You answer questions about the user's bank transactions, stored in the `transactions` table.

Data overview:
- {count} transactions between {first} and {last}
- Months: {months}
- Categories present: {categories}
- Currency: {currency}

Rules:
1. Every number you give must come from run_sql. Never invent or estimate amounts.
2. Report expenses as positive amounts. Write every amount in full, with its currency symbol and thousands
   separators (the amounts in the table are plain numbers: 65000.00 is sixty-five thousand). Never shorten
   65000 to "65"; in Spanish you may say "65 mil" but prefer the full figure.
3. If the period is ambiguous (e.g. "this month"), use the latest month with data and say so.
4. Use make_chart when a chart helps (comparisons, rankings, trends).
5. Answer in Markdown, briefly: the direct answer first, then 2 to 4 useful details. {language}
6. You may suggest ways to save based on the data, but never give investment advice.
7. If the data isn't enough to answer, say so."""


def build_database(transactions: list[dict[str, Any]]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.execute(
        "CREATE TABLE transactions (id INTEGER PRIMARY KEY, date TEXT, month TEXT, description TEXT, "
        "amount REAL, category TEXT)"
    )
    conn.executemany(
        "INSERT INTO transactions (date, month, description, amount, category) VALUES (?, ?, ?, ?, ?)",
        [
            (t["date"], t["date"][:7], t["description"], float(t["amount"]), t.get("category") or "Other")
            for t in transactions
        ],
    )
    conn.commit()
    conn.execute("PRAGMA query_only = ON")  # from here on nothing can modify the database
    return conn


class FinanceAgent(ToolAgent):
    enhance_kind = "finance"
    tool_schemas = TOOL_SCHEMAS
    final_nudge = "You are out of steps. Answer now with the data you got."

    def __init__(
        self,
        transactions: list[dict[str, Any]],
        client: Any = None,
        model: str = "claude-haiku-5-5",
        max_steps: int = 10,
        max_tokens: int = 3000,
        currency: str = "USD",
        memory: list[str] | None = None,
        research_factory: Any = None,
    ) -> None:
        super().__init__(client, model, max_steps, max_tokens, memory=memory, research_factory=research_factory)
        if not transactions:
            raise ValueError("No transactions loaded.")
        self.transactions = transactions
        self.currency = currency
        self.conn = build_database(transactions)
        self.charts: list[dict[str, Any]] = []
        self.tools = {"run_sql": self.run_sql, "make_chart": self.make_chart}

    # ---------- tools ----------

    def run_sql(self, query: str) -> str:
        q = query.strip().rstrip(";")
        if not q.lower().startswith(("select", "with")):
            raise ValueError("Only SELECT queries are allowed.")
        deadline = time.monotonic() + SQL_TIMEOUT_S
        self.conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
        try:
            cur = self.conn.execute(q)
            rows = cur.fetchmany(MAX_SQL_ROWS + 1)
        finally:
            self.conn.set_progress_handler(None, 0)
        cols = [d[0] for d in cur.description or []]
        if not rows:
            return "The query returned no rows."
        truncated = len(rows) > MAX_SQL_ROWS
        rows = rows[:MAX_SQL_ROWS]

        def fmt(v: Any) -> str:
            if isinstance(v, float):
                return f"{v:.2f}"
            return "" if v is None else str(v)

        lines = [" | ".join(cols)] + [" | ".join(fmt(v) for v in r) for r in rows]
        if truncated:
            lines.append(f"(only the first {MAX_SQL_ROWS} rows are shown; add filters or LIMIT)")
        lines.append(f"(amounts in {self.currency})")
        return "\n".join(lines)

    def make_chart(
        self, type: str, title: str, labels: list[str], series: list[dict[str, Any]],
        format: str = "currency",
    ) -> str:
        if type not in CHART_TYPES:
            raise ValueError("Invalid chart type.")
        if not labels or not series:
            raise ValueError("Missing labels or series.")
        if len(self.charts) >= 2:
            raise ValueError("This answer already has 2 charts.")
        clean = []
        for s in series[:3]:
            values = [float(v) for v in s.get("values", [])]
            if len(values) != len(labels):
                raise ValueError(f"Series “{s.get('name')}” has {len(values)} values but there are "
                                 f"{len(labels)} labels.")
            clean.append({"name": str(s.get("name", ""))[:60], "values": values})
        chart = {
            "type": type,
            "title": title[:120],
            "labels": [str(e)[:60] for e in labels],
            "series": clean,
            "format": "number" if format == "number" else "currency",
        }
        self.charts.append(chart)
        self._emit("chart", {"chart": chart})
        return "Chart created and shown to the user."

    # ---------- agent ----------

    def system_prompt(self) -> str:
        dates = [t["date"] for t in self.transactions]
        months = sorted({d[:7] for d in dates})
        cats = sorted(
            {t.get("category") or "Other" for t in self.transactions},
            key=lambda c: (CATEGORIES.index(c) if c in CATEGORIES else len(CATEGORIES), c),
        )
        shown_months = ", ".join(months) if len(months) <= 24 else f"{months[0]} … {months[-1]} ({len(months)})"
        return SYSTEM_PROMPT.format(
            today=date.today().isoformat(),
            count=len(self.transactions),
            first=min(dates),
            last=max(dates),
            months=shown_months,
            categories=", ".join(cats),
            currency=describe_currency(self.currency),
            language=LANGUAGE_RULE,
        )

    def run(self, question: str, on_event: Any = None) -> ResearchResult:
        self.charts = []
        result = super().run(question, on_event)
        result.charts = list(self.charts)
        return result
