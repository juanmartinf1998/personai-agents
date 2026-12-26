"""Automated agent evaluations.

Each case in evals/cases.json runs an agent on fixed data (sample finances, a recorded miniature
catalog, the sample PDF) and checks the answer with objective checks and, when needed, an LLM judge
that scores it against a rubric.

Usage:
    agents-evals                                   # all cases with the default model
    agents-evals --agent docs                      # a single agent
    agents-evals --model claude-haiku-5-5 --model ollama/llama3.2   # compare models
    agents-evals --live                            # include cases that search the real web

Results are saved in evals/results/*.json and shown in the app's Dashboard.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from .agent import ResearchAgent
from .finance import FinanceAgent
from .finance.agent import build_database
from .llm import make_client
from .minis import MiniAgent, MiniResult
from .rag import DocStore, RagAgent, get_embedder
from .storage import Database

ROOT = Path(__file__).resolve().parents[2]
EVALS_DIR = ROOT / "evals"
WEB_DIR = ROOT / "web"


def norm(text: str) -> str:
    return unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()


def numbers_in(text: str) -> list[float]:
    """Finds numbers in US or European format: 1,234.56 · 1.234.567,89 · 1234."""
    out = []
    for raw in re.findall(r"\d[\d.,]*", text):
        raw = raw.rstrip(".,")
        if "," in raw and "." in raw:
            raw = raw.replace(".", "").replace(",", ".") if raw.rfind(",") > raw.rfind(".") else raw.replace(",", "")
        elif "," in raw:
            raw = raw.replace(",", ".") if len(raw.split(",")[-1]) <= 2 else raw.replace(",", "")
        elif raw.count(".") >= 1 and all(len(p) == 3 for p in raw.split(".")[1:]):
            raw = raw.replace(".", "")
        try:
            out.append(float(raw))
        except ValueError:
            continue
    return out


# ---------- Building agents with fixed data ----------

class FixtureSearcher:
    """Always returns the same catalog, so the eval measures how the model chooses, not search luck."""

    def __init__(self, path: Path) -> None:
        self.results = [MiniResult(**r) for r in json.loads(path.read_text(encoding="utf-8"))]

    def search(self, query: str, sites: list[str]) -> tuple[list[MiniResult], list[str]]:
        return list(self.results), []


class Context:
    def __init__(self) -> None:
        self.transactions = json.loads((WEB_DIR / "samples" / "sample-finance.json").read_text(encoding="utf-8"))
        self.finance_db = build_database(self.transactions)
        self.searcher = FixtureSearcher(EVALS_DIR / "fixtures" / "minis.json")
        self.docs = DocStore(Database(":memory:"), get_embedder())
        self.docs.add("evals", "crypt-guide.pdf", (WEB_DIR / "samples" / "crypt-guide.pdf").read_bytes())

    def agent(self, case: dict[str, Any], model: str) -> Any:
        kind = case["agent"]
        if kind == "finance":
            return FinanceAgent(self.transactions, model=model)
        if kind == "minis":
            return MiniAgent(sites=["printables", "myminifactory", "thingiverse", "cults3d"],
                             prefs=case.get("prefs", {}), searcher=self.searcher, model=model)
        if kind == "docs":
            return RagAgent(store=self.docs, workspace="evals", model=model)
        if kind == "research":
            return ResearchAgent(model=model, max_steps=8, max_words=400)
        raise ValueError(f"Unknown agent: {kind}")

    def sql_value(self, sql: str) -> Any:
        try:
            row = self.finance_db.execute(sql).fetchone()
        except sqlite3.Error as exc:
            raise ValueError(f"Invalid case SQL: {exc}") from exc
        return row[0] if row else None


# ---------- Checks ----------

def judge(answer: str, question: str, rubric: str, model: str) -> tuple[bool, str]:
    client = make_client(model)
    response = client.messages.create(
        model=model,
        max_tokens=300,
        tools=[{
            "name": "verdict",
            "description": "Scores the answer against the rubric.",
            "input_schema": {"type": "object", "properties": {
                "score": {"type": "integer", "minimum": 1, "maximum": 5},
                "reason": {"type": "string"}}, "required": ["score", "reason"]},
        }],
        tool_choice={"type": "tool", "name": "verdict"},
        messages=[{"role": "user", "content": (
            f"You are a strict evaluator. User question:\n{question}\n\nAgent answer:\n{answer}\n\n"
            f"Rubric:\n{rubric}\n\nScore from 1 (very bad) to 5 (perfect). Pass = 4 or more.")}],
    )
    block = next(b for b in response.content if b.type == "tool_use")
    score = int(block.input.get("score", 1))
    return score >= 4, f"judge {score}/5: {block.input.get('reason', '')}"


def run_check(check: dict[str, Any], case: dict[str, Any], out: dict[str, Any], ctx: Context,
              judge_model: str) -> tuple[bool, str]:
    kind = check["type"]
    answer = out["answer"]
    text = norm(answer)
    rec = out.get("recommendation") or {}
    best = ((rec.get("best") or {}).get("item")) or {}
    if kind == "contains_all":
        missing = [v for v in check["values"] if norm(v) not in text]
        return not missing, f"missing: {missing}" if missing else "ok"
    if kind == "contains_any":
        return any(norm(v) in text for v in check["values"]), f"any of {check['values']}"
    if kind == "number_sql":
        expected = float(ctx.sql_value(check["sql"]) or 0)
        tol = max(1.0, abs(expected) * check.get("tolerance", 0.005))
        found = numbers_in(answer)
        ok = any(abs(n - expected) <= tol for n in found)
        return ok, f"expected ≈ {expected:,.2f}"
    if kind == "answer_sql":
        expected = str(ctx.sql_value(check["sql"]))
        return norm(expected) in text, f"expected: {expected}"
    if kind == "tool_used":
        return check["name"] in out["tools"], f"tools: {out['tools']}"
    if kind == "citation":
        return bool(re.search(r"\[\d+\]", answer)), "citation [n]"
    if kind == "min_urls":
        urls = set(re.findall(r"https?://\S+", answer))
        return len(urls) >= check["value"], f"{len(urls)} URLs"
    if kind == "max_cost":
        cost = out.get("cost_usd") or 0
        return cost <= check["usd"], f"US$ {cost:.4f}"
    if kind == "best_title_contains":
        return norm(check["value"]) in norm(best.get("title", "")), f"best: {best.get('title')}"
    if kind == "best_title_excludes":
        return norm(check["value"]) not in norm(best.get("title", "")), f"best: {best.get('title')}"
    if kind == "best_not_paid":
        return best.get("free") is not False, f"price: {best.get('price')}"
    if kind == "judge":
        full = answer if not rec else json.dumps(rec, ensure_ascii=False)[:4000]
        return judge(full, case["question"], check["rubric"], judge_model)
    return False, f"unknown check: {kind}"


# ---------- Running ----------

def run_case(case: dict[str, Any], model: str, ctx: Context, judge_model: str) -> dict[str, Any]:
    tools: list[str] = []
    started = time.perf_counter()
    try:
        agent = ctx.agent(case, model)
        result = agent.run(case["question"], on_event=lambda k, d: tools.append(d["name"]) if k == "tool_call" else None)
        rec = result.extra.get("recommendation")
        answer = result.report or (json.dumps(rec, ensure_ascii=False) if rec else "")
        out = {"answer": answer, "recommendation": rec, "tools": tools, "cost_usd": result.cost_usd,
               "tokens": result.usage.total_input + result.usage.output_tokens}
        error = None
    except Exception as exc:  # noqa: BLE001 — a case that crashes counts as failed
        out = {"answer": "", "recommendation": None, "tools": tools, "cost_usd": 0, "tokens": 0}
        error = f"{type(exc).__name__}: {exc}"
    out["latency_s"] = round(time.perf_counter() - started, 2)
    checks = []
    if error is None:
        for check in case["checks"]:
            try:
                ok, detail = run_check(check, case, out, ctx, judge_model)
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, f"check error: {exc}"
            checks.append({"type": check["type"], "ok": ok, "detail": detail[:300]})
    passed = error is None and all(c["ok"] for c in checks)
    return {"id": case["id"], "agent": case["agent"], "passed": passed, "error": error, "checks": checks,
            "answer": out["answer"][:2000], **{k: out[k] for k in ("tools", "cost_usd", "tokens", "latency_s")}}


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    by_agent: dict[str, dict[str, int]] = {}
    for r in results:
        a = by_agent.setdefault(r["agent"], {"passed": 0, "total": 0})
        a["total"] += 1
        a["passed"] += int(r["passed"])
    total = len(results)
    passed = sum(int(r["passed"]) for r in results)
    return {
        "passed": passed, "total": total, "pass_rate": round(passed / total, 3) if total else 0,
        "cost_usd": round(sum(r["cost_usd"] or 0 for r in results), 5),
        "avg_latency_s": round(sum(r["latency_s"] for r in results) / total, 2) if total else 0,
        "by_agent": by_agent,
    }


def previous_result(model: str) -> dict[str, Any] | None:
    files = sorted((EVALS_DIR / "results").glob("*.json"), reverse=True)
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        if data.get("model") == model:
            return data
    return None


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    from rich.console import Console
    from rich.table import Table

    parser = argparse.ArgumentParser(description="Evaluates the agents with fixed cases.")
    parser.add_argument("--model", action="append", help="Model to evaluate (repeat to compare)")
    parser.add_argument("--agent", choices=["finance", "minis", "docs", "research"])
    parser.add_argument("--case", help="Run a single case by id")
    parser.add_argument("--live", action="store_true", help="Include cases that use the real web")
    parser.add_argument("--judge-model", default="claude-haiku-5-5")
    args = parser.parse_args(argv)

    console = Console()
    cases = json.loads((EVALS_DIR / "cases.json").read_text(encoding="utf-8"))
    cases = [c for c in cases if (args.live or not c.get("live")) and (not args.agent or c["agent"] == args.agent)
             and (not args.case or c["id"] == args.case)]
    if not cases:
        console.print("No cases to run.")
        return 1
    ctx = Context()
    console.print(f"Document search: {ctx.docs.mode}")
    comparison = []
    for model in args.model or ["claude-haiku-5-5"]:
        prev = previous_result(model)
        results = []
        with console.status(f"Evaluating {model}…") as status:
            for case in cases:
                status.update(f"{model} · {case['id']}")
                results.append(run_case(case, model, ctx, args.judge_model))
        summary = summarize(results)
        table = Table(title=f"{model}: {summary['passed']}/{summary['total']} passed")
        for col in ("case", "agent", "ok", "detail", "s", "US$"):
            table.add_column(col)
        prev_status = {r["id"]: r["passed"] for r in (prev or {}).get("results", [])}
        for r in results:
            mark = "✅" if r["passed"] else "❌"
            if prev_status.get(r["id"]) is True and not r["passed"]:
                mark += " regression"
            detail = r["error"] or "; ".join(c["detail"] for c in r["checks"] if not c["ok"]) or "ok"
            table.add_row(r["id"], r["agent"], mark, detail[:70], str(r["latency_s"]), f"{r['cost_usd'] or 0:.4f}")
        console.print(table)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")  # noqa: DTZ005 (local time)
        out = {"started": stamp, "model": model, "summary": summary, "results": results}
        path = EVALS_DIR / "results" / f"{stamp}_{model.replace('/', '-')}.json"
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        comparison.append((model, summary))
    if len(comparison) > 1:
        t = Table(title="Model comparison")
        for col in ("model", "passed", "cost US$", "avg latency (s)"):
            t.add_column(col)
        for model, s in comparison:
            t.add_row(model, f"{s['passed']}/{s['total']}", f"{s['cost_usd']:.4f}", str(s["avg_latency_s"]))
        console.print(t)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
