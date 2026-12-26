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


# ---------- Prompt enhancer and forced language ----------

def test_enhancer_rewrites_and_the_agent_uses_it():
    from test_agent import FakeClient, block_text, response

    from research_agent.agent import ResearchAgent

    client = FakeClient([response([block_text("Compará las ventajas de Rust y Go para construir APIs web en 2026.")],
                                  "end_turn"),
                         response([block_text("# Informe")], "end_turn")])
    agent = ResearchAgent(client=client, tools={})
    agent.enhance = True
    events = []
    agent.run("rust vs go apis", on_event=lambda k, d: events.append((k, d)))
    assert "Write it in" in client.calls[0]["system"]  # first call = the enhancer
    assert client.calls[1]["messages"][0]["content"].startswith("Compará las ventajas")
    assert ("enhanced", {"original": "rust vs go apis",
                         "text": "Compará las ventajas de Rust y Go para construir APIs web en 2026."}) in events


def test_enhancer_failure_keeps_the_question():
    from research_agent.prompt_enhancer import enhance

    class Broken:
        class messages:
            @staticmethod
            def create(**kw):
                raise RuntimeError("offline")

    assert enhance(Broken(), "m", "finance", "cuanto gaste", "Spanish")[0] == "cuanto gaste"


def test_enhancer_keeps_previous_turns_and_only_rewrites_the_current_question():
    from test_agent import FakeClient, block_text, response

    from research_agent.agent import ResearchAgent

    client = FakeClient([response([block_text("¿Cuánto gasté en supermercados en noviembre de 2026?")], "end_turn"),
                         response([block_text("ok")], "end_turn")])
    agent = ResearchAgent(client=client, tools={})
    agent.enhance = True
    agent.run("Previous conversation (for context):\nQuestion: x\nAnswer: y\n\nCurrent question: y en el super?")
    sent = client.calls[1]["messages"][0]["content"]
    assert sent.startswith("Previous conversation") and sent.endswith("noviembre de 2026?")


def test_forced_language_wins_over_detection():
    from test_agent import FakeClient, block_text, response

    from research_agent.agent import ResearchAgent

    client = FakeClient([response([block_text("# Report")], "end_turn")])
    agent = ResearchAgent(client=client, tools={})
    agent.reply_language = "Spanish"
    agent.run("Where did my money go last month?")
    assert "The user writes in Spanish" in client.calls[0]["system"]


def test_server_passes_language_and_improve(tmp_path):
    seen = {}

    class Spy:
        def __init__(self, model, max_steps, **kw):
            self.model = model

        def run(self, question, on_event=None):
            from research_agent.agent import ResearchResult, Usage

            seen.update(language=self.reply_language, improve=self.enhance)
            on_event("done", {"step": 1, "usage": Usage()})
            return ResearchResult(question=question, report="ok", usage=Usage(), model=self.model)

    c = TestClient(create_app(agent_factory=Spy, password="secret", web_dir=tmp_path))
    res = c.post("/api/research", headers={"Authorization": "Bearer secret"},
                 json={"question": "hello there", "language": "Spanish", "improve": True})
    assert res.status_code == 200 and seen == {"language": "Spanish", "improve": True}
    bad = c.post("/api/research", headers={"Authorization": "Bearer secret"},
                 json={"question": "hello there", "language": "Klingon"})
    assert bad.status_code == 422
