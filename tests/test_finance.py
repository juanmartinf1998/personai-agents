"""Finance assistant tests: reading statements, categories, SQL, charts and server."""

import io
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace as NS

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from research_agent.finance import (
    FinanceAgent,
    categorize,
    detect_mapping,
    normalize,
    parse_amount,
    read_table,
)
from research_agent.finance.categorize import categorize_by_rules
from research_agent.finance.parsing import detect_day_first
from research_agent.server import create_app

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_CSV = (ROOT / "examples" / "sample-statement.csv").read_bytes()
SAMPLE_XLSX = (ROOT / "web" / "samples" / "sample-statement.xlsx").read_bytes()
SAMPLE_JSON = json.loads((ROOT / "web" / "samples" / "sample-finance.json").read_text())


# ---------- Amounts ----------

@pytest.mark.parametrize("raw, expected", [
    ("1,234.56", 1234.56),
    ("$ 1,234.56", 1234.56),
    ("-1,234.56", -1234.56),
    ("(500.00)", -500.0),
    ("1.234,56", 1234.56),
    ("1.234.567", 1234567.0),
    ("12,5", 12.5),
    ("1,234", 1234.0),
    ("15.5", 15.5),
    ("120.00 DR", -120.0),
    (42, 42.0),
    ("", None),
    ("abc", None),
])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == expected


@pytest.mark.parametrize("values, day_first", [
    (["11/25/2026", "11/03/2026"], False),  # US: month first
    (["25/11/2026", "03/11/2026"], True),  # Europe / Latin America: day first
    (["01/02/2026"], False),  # ambiguous: assume US
])
def test_detects_date_order(values, day_first):
    assert detect_day_first(pd.Series(values)) is day_first


# ---------- Reading ----------

def test_reads_us_statement_with_title_rows_and_debit_credit():
    df = read_table("statement.csv", SAMPLE_CSV)
    mapping = detect_mapping(list(df.columns))
    assert (mapping.date, mapping.description, mapping.debit, mapping.credit) == (
        "Date", "Description", "Debit", "Credit")
    result = normalize(df, mapping)
    assert len(result.transactions) == len(SAMPLE_JSON)
    assert round(sum(t["amount"] for t in result.transactions), 2) == round(sum(t["amount"] for t in SAMPLE_JSON), 2)
    assert [t["date"] for t in result.transactions] == [t["date"] for t in SAMPLE_JSON]
    first = result.transactions[0]
    assert first["date"] == "2026-08-01" and first["amount"] == 5200


def test_reads_spanish_statement_with_day_first_and_decimal_commas():
    csv = "Fecha;Concepto;Débito;Crédito\n25/11/2026;COTO;1.234,50;\n03/11/2026;SUELDO;;850.000,00\n"
    df = read_table("extracto.csv", csv.encode())
    result = normalize(df, detect_mapping(list(df.columns)))
    assert [(t["date"], t["amount"]) for t in result.transactions] == [("2026-11-03", 850000.0),
                                                                       ("2026-11-25", -1234.5)]


def test_reads_excel_with_a_single_amount_column():
    df = pd.DataFrame({
        "Date": pd.to_datetime(["2026-11-02", "2026-11-05", "2026-11-07"]),
        "Description": ["NETFLIX.COM", "SALARY", "Total"],
        "Amount": [-15.49, 5200.0, None],
    })
    buf = io.BytesIO()
    df.to_excel(buf, index=False)
    table = read_table("tx.xlsx", buf.getvalue())
    result = normalize(table, detect_mapping(list(table.columns)))
    assert [t["amount"] for t in result.transactions] == [-15.49, 5200.0]
    assert any("1 row was skipped" in w for w in result.warnings)


def test_warns_when_all_amounts_are_positive():
    csv = b"date,memo,amount\n11/01/2026,COSTCO,150\n11/02/2026,UBER,8\n"
    df = read_table("a.csv", csv)
    result = normalize(df, detect_mapping(list(df.columns)))
    assert any("Flip signs" in w for w in result.warnings)


def test_unsupported_format():
    with pytest.raises(ValueError):
        read_table("photo.png", b"x")


# ---------- Categories ----------

def test_basic_rules():
    assert categorize_by_rules("DOORDASH*BURGERS", -1) == "Dining & delivery"
    assert categorize_by_rules("PG&E Electric autopay", -1) == "Utilities"
    assert categorize_by_rules("PAYROLL ACME", 100) == "Income"
    assert categorize_by_rules("PEDIDOSYA*SUSHI", -1) == "Dining & delivery"  # Argentine merchants too
    assert categorize_by_rules("WEIRD COMPANY LLC", -1) is None


def test_ai_categorizes_what_the_rules_dont_know():
    class FakeClient:
        def __init__(self):
            self.messages = self
            self.calls = 0

        def create(self, **kwargs):
            self.calls += 1
            assert "WEIRD COMPANY LLC" in kwargs["messages"][0]["content"]
            block = NS(type="tool_use", input={"assignments": [{"id": 0, "category": "Shopping"}]})
            return NS(content=[block], usage=NS(input_tokens=50, output_tokens=10))

    txs = [
        {"description": "WEIRD COMPANY LLC", "amount": -100, "category": None},
        {"description": "WEIRD COMPANY LLC", "amount": -200, "category": None},
        {"description": "SAFEWAY #1", "amount": -300, "category": None},
        {"description": "MYSTERY DEPOSIT", "amount": 50, "category": None},
    ]
    client = FakeClient()
    usage = categorize(txs, client=client)
    assert [t["category"] for t in txs] == ["Shopping", "Shopping", "Groceries", "Income"]
    assert client.calls == 1 and usage["input_tokens"] == 50


# ---------- Agent tools ----------

@pytest.fixture
def agent():
    return FinanceAgent(SAMPLE_JSON, client=object())


def test_sql_sums_expenses_by_category(agent):
    out = agent.run_sql(
        "SELECT category, -SUM(amount) AS total FROM transactions WHERE amount < 0 "
        "GROUP BY category ORDER BY total DESC LIMIT 3"
    )
    assert out.splitlines()[0] == "category | total"
    assert "Housing" in out.splitlines()[1]


@pytest.mark.parametrize("query", [
    "DELETE FROM transactions",
    "SELECT 1; DROP TABLE transactions",
    "WITH x AS (SELECT 1) DELETE FROM transactions",
    "ATTACH DATABASE '/tmp/x.db' AS x",
])
def test_sql_cannot_modify_data(agent, query):
    with pytest.raises((ValueError, sqlite3.Error)):
        agent.run_sql(query)
    assert agent.run_sql("SELECT COUNT(*) FROM transactions").splitlines()[1] == str(len(SAMPLE_JSON))


def test_sql_truncates_long_results(agent):
    out = agent.run_sql("SELECT * FROM transactions")
    assert "only the first 60 rows" in out


def test_chart_is_validated_and_emitted(agent):
    events = []
    agent._emit = lambda k, d: events.append((k, d))
    agent.make_chart("bar", "Spending", ["Aug", "Sep"], [{"name": "Spending", "values": [1, 2]}])
    assert events[0][0] == "chart" and agent.charts[0]["labels"] == ["Aug", "Sep"]
    with pytest.raises(ValueError):
        agent.make_chart("bar", "Bad", ["a", "b"], [{"name": "x", "values": [1]}])
    with pytest.raises(ValueError):
        agent.make_chart("pie", "Bad", ["a"], [{"name": "x", "values": [1]}])


def test_prompt_summarizes_the_data(agent):
    prompt = agent.system_prompt()
    assert f"{len(SAMPLE_JSON)} transactions" in prompt and "2026-08" in prompt and "Groceries" in prompt


def test_full_flow_with_sql_and_chart():
    def tool(id_, name, input_):
        return NS(type="tool_use", id=id_, name=name, input=input_)

    responses = [
        NS(stop_reason="tool_use", usage=NS(input_tokens=10, output_tokens=5), content=[
            tool("a", "run_sql", {"query": "SELECT month, -SUM(amount) FROM transactions WHERE amount<0 GROUP BY month"})]),
        NS(stop_reason="tool_use", usage=NS(input_tokens=10, output_tokens=5), content=[
            tool("b", "make_chart", {"type": "bar", "title": "Spending by month", "labels": ["Aug"],
                                     "series": [{"name": "Spending", "values": [100]}]})]),
        NS(stop_reason="end_turn", usage=NS(input_tokens=10, output_tokens=5),
           content=[NS(type="text", text="You spent **$100**.")]),
    ]

    class FakeClient:
        def __init__(self):
            self.messages = self
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            return responses.pop(0)

    client = FakeClient()
    result = FinanceAgent(SAMPLE_JSON, client=client).run("How much did I spend per month?")
    assert result.report == "You spent **$100**."
    assert result.charts[0]["title"] == "Spending by month"
    sql_result = client.calls[1]["messages"][-1]["content"][0]
    assert sql_result["is_error"] is False and "2026-08" in sql_result["content"]


# ---------- Server ----------

AUTH = {"Authorization": "Bearer secret"}


def make_client(finance_agent=FinanceAgent, client_factory=lambda: None):
    return TestClient(create_app(
        agent_factory=lambda **k: None, finance_agent_factory=finance_agent,
        client_factory=client_factory, password="secret", daily_limit=5,
    ))


def test_import_without_ai():
    c = make_client()
    res = c.post("/api/finance/import", headers=AUTH, data={"use_ai": "false"},
                 files={"file": ("statement.csv", SAMPLE_CSV, "text/csv")})
    assert res.status_code == 200, res.text
    data = res.json()
    assert len(data["transactions"]) == len(SAMPLE_JSON)
    assert all(t["category"] for t in data["transactions"])
    assert c.get("/api/me", headers=AUTH).json()["remaining_today"] == 5  # no AI, no quota used


def test_import_invalid_file():
    c = make_client()
    res = c.post("/api/finance/import", headers=AUTH, data={"use_ai": "false"},
                 files={"file": ("x.csv", b"hello\nworld\n", "text/csv")})
    assert res.status_code == 400


def test_import_requires_password():
    res = make_client().post("/api/finance/import", files={"file": ("x.csv", SAMPLE_CSV, "text/csv")})
    assert res.status_code == 401


def test_ask_streams_chart_and_report():
    class FakeFinance:
        def __init__(self, transactions, model, **kwargs):
            self.n = len(transactions)

        def run(self, question, on_event):
            assert "Current question" in question and "before" in question
            chart = {"type": "bar", "title": "T", "labels": ["a"], "series": [], "format": "currency"}
            on_event("chart", {"chart": chart})
            from research_agent.agent import ResearchResult, Usage
            return ResearchResult(question, f"{self.n} transactions", usage=Usage(1, 1), model="claude-haiku-5-5",
                                  charts=[chart])

    c = make_client(finance_agent=FakeFinance)
    res = c.post("/api/finance/ask", headers=AUTH, json={
        "question": "And in October?",
        "transactions": SAMPLE_JSON[:10],
        "previous": [{"question": "before", "answer": "answer"}],
    })
    events = [json.loads(line[6:]) for line in res.text.splitlines() if line.startswith("data: ")]
    assert [e["type"] for e in events] == ["chart", "report"]
    assert events[-1]["report"] == "10 transactions" and events[-1]["charts"][0]["title"] == "T"


def test_ask_validates_transactions():
    res = make_client().post("/api/finance/ask", headers=AUTH, json={
        "question": "hello", "transactions": [{"date": "yesterday", "description": "x", "amount": 1}]})
    assert res.status_code == 422


def test_import_the_sample_excel():
    res = make_client().post("/api/finance/import", headers=AUTH, data={"use_ai": "false"}, files={
        "file": ("sample-statement.xlsx", SAMPLE_XLSX,
                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert res.status_code == 200, res.text
    data = res.json()
    assert len(data["transactions"]) == len(SAMPLE_JSON)
    total = round(sum(t["amount"] for t in data["transactions"]), 2)
    assert total == round(sum(t["amount"] for t in SAMPLE_JSON), 2)
