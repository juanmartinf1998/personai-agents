"""Reply language and statement currency."""

from pathlib import Path

from fastapi.testclient import TestClient

from research_agent.finance.currency import describe, detect_currency
from research_agent.language import detect_language, language_instruction, user_part
from research_agent.server import create_app

ROOT = Path(__file__).resolve().parents[1]


def test_detects_common_languages():
    assert detect_language("¿En qué gasté más el mes pasado?") == "Spanish"
    assert detect_language("cuanto gaste en el super") == "Spanish"
    assert detect_language("Where did my money go last month?") == "English"
    assert detect_language("Quanto gastei no mercado?") == "Portuguese"
    assert detect_language("ok") is None


def test_instruction_uses_only_the_current_question():
    q = "Question: Where did my money go?\nAnswer: ...\n\nCurrent question: ¿y en noviembre cuánto gasté?"
    assert user_part(q).strip().startswith("¿y en noviembre")
    assert "Spanish" in language_instruction(q)
    assert "English by default" in language_instruction("ok")


def test_agent_tells_the_model_the_language():
    from test_agent import FakeClient, block_text, response

    from research_agent.agent import ResearchAgent

    client = FakeClient([response([block_text("# Informe")], "end_turn")])
    ResearchAgent(client=client, tools={}).run("¿Cuáles son las ventajas de Rust sobre Go?")
    assert "The user writes in Spanish" in client.calls[0]["system"]


def test_currency_from_explicit_signals_and_local_hints():
    assert detect_currency(["resumen.csv", "Saldo en pesos argentinos"])[0] == "ARS"
    assert detect_currency(["Amount (US$)"])[0] == "USD"
    assert detect_currency(["Importe €"])[0] == "EUR"
    assert detect_currency(["statement.csv", "COTO SUC 112", "EDENOR - FACTURA", "CARGA SUBE"])[0] == "ARS"
    assert detect_currency(["statement.csv", "WALMART #12", "ZELLE TO JOHN", "DOORDASH*BURGERS"])[0] == "USD"
    assert detect_currency(["statement.csv", "Groceries", "Coffee"])[0] is None


def test_describe_formats_like_the_country():
    assert "$ 65.000,50" in describe("ARS")
    assert "$65,000.50" in describe("USD")


def test_import_reports_the_currency(tmp_path):
    c = TestClient(create_app(password="secret", web_dir=tmp_path))
    data = (ROOT / "examples" / "ars" / "Resumen Banco Ficticio ARS.csv").read_bytes()
    res = c.post("/api/finance/import", headers={"Authorization": "Bearer secret"},
                 files={"file": ("resumen.csv", data, "text/csv")}, data={"use_ai": "false"})
    body = res.json()
    assert res.status_code == 200 and body["currency"] == "ARS" and len(body["transactions"]) == 223


def test_finance_agent_prompt_and_sql_mention_the_currency():
    from research_agent.finance import FinanceAgent

    agent = FinanceAgent([{"date": "2026-11-01", "description": "COTO", "amount": -65000.0, "category": "Groceries"}],
                         client=object(), currency="ARS")
    assert "ARS (Argentine peso" in agent.system_prompt() and "Never shorten" in agent.system_prompt()
    assert agent.run_sql("SELECT SUM(amount) AS total FROM transactions").endswith("(amounts in ARS)")
