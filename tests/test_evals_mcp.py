"""Tests for the evals (checks and a run with a fake model) and the MCP server."""

import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from research_agent import evals
from research_agent.evals import Context, numbers_in, run_case, run_check, summarize


@pytest.mark.parametrize("text, expected", [
    ("You spent $1,234,567.89 in total", [1234567.89]),
    ("about 1,234.50 dollars", [1234.5]),
    ("it was 500 coins and 3 days.", [500.0, 3.0]),
    ("Gastaste $ 1.234.567,89", [1234567.89]),
])
def test_numbers_in_us_and_european_format(text, expected):
    assert numbers_in(text) == expected


@pytest.fixture(scope="module")
def ctx():
    return Context()


def test_numeric_check_with_sql(ctx):
    sql = "SELECT -SUM(amount) FROM transactions WHERE category='Groceries' AND month='2026-11'"
    expected = ctx.sql_value(sql)
    case = {"question": "q"}
    out = {"answer": f"You spent ${expected:,.2f} on groceries.", "tools": ["run_sql"]}
    ok, _ = run_check({"type": "number_sql", "sql": sql}, case, out, ctx, "x")
    assert ok
    out["answer"] = "You spent $1,000."
    assert not run_check({"type": "number_sql", "sql": "SELECT 5000"}, case, out, ctx, "x")[0]


def test_minis_checks(ctx):
    out = {"answer": "", "tools": [], "recommendation": {"best": {"item": {"title": "Owlbear Bust", "free": None}}}}
    assert run_check({"type": "best_title_contains", "value": "owlbear"}, {}, out, ctx, "x")[0]
    assert not run_check({"type": "best_title_excludes", "value": "bust"}, {}, out, ctx, "x")[0]
    assert run_check({"type": "best_not_paid"}, {}, out, ctx, "x")[0]


def test_full_run_with_a_fake_model(ctx, monkeypatch):
    responses = [
        NS(stop_reason="tool_use", usage=NS(input_tokens=10, output_tokens=5), content=[
            NS(type="tool_use", id="a", name="search_documents", input={"query": "burgomaster"})]),
        NS(stop_reason="end_turn", usage=NS(input_tokens=10, output_tokens=5),
           content=[NS(type="text", text="He pays 500 gold coins [1].")]),
    ]

    class Fake:
        messages = None

        def create(self, **kw):
            return responses.pop(0)

    fake = Fake()
    fake.messages = fake
    monkeypatch.setattr("research_agent.agent.make_client", lambda model="": fake)
    case = {"id": "doc", "agent": "docs", "question": "How much does he pay?",
            "checks": [{"type": "contains_all", "values": ["500"]}, {"type": "citation"},
                       {"type": "tool_used", "name": "search_documents"}]}
    result = run_case(case, "claude-haiku-5-5", ctx, "x")
    assert result["passed"], result
    assert summarize([result])["pass_rate"] == 1.0


def test_cases_are_valid():
    cases = json.loads((evals.EVALS_DIR / "cases.json").read_text(encoding="utf-8"))
    assert len({c["id"] for c in cases}) == len(cases)
    assert {c["agent"] for c in cases} == {"finance", "minis", "docs", "research"}


def test_mcp_server_exposes_the_tools():
    from research_agent.mcp_server import mcp
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert names == {"research", "find_miniatures", "ask_documents", "analyze_finances"}
