"""Cross-cutting tests: models (Claude/Ollama), caching, memory, collaboration, traces, RAG and tasks."""

import json
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from research_agent.agent import ResearchAgent, ResearchResult, ToolAgent
from research_agent.llm import OllamaClient, Usage, available_models, to_openai_messages
from research_agent.minis import MiniResult
from research_agent.rag import DocStore, RagAgent, chunk_pages
from research_agent.rag.index import bm25_scores
from research_agent.scheduler import Scheduler
from research_agent.server import create_app
from research_agent.storage import Database, Trace, trace_stats

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PDF = (ROOT / "examples" / "crypt-guide.pdf").read_bytes()


def tool(id_, name, input_):
    return NS(type="tool_use", id=id_, name=name, input=input_)


def text(t):
    return NS(type="text", text=t)


def resp(content, stop="tool_use", **usage):
    u = {"input_tokens": 100, "output_tokens": 20, **usage}
    return NS(content=content, stop_reason=stop, usage=NS(**u))


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


# ---------- Cost and caching ----------

def test_cost_with_prompt_caching():
    u = Usage(input_tokens=1000, output_tokens=100, cache_read_input_tokens=10_000, cache_creation_input_tokens=2000)
    # Haiku: 1000×0.10 + 2000×0.10×1.25 + 10000×0.10×0.1 + 100×0.50 = 100 + 250 + 100 + 50 = 500 → /1e6
    assert u.cost("claude-haiku-5-5") == pytest.approx(500 / 1e6)
    # Sonnet 5.5 reads the cache at 0.05x
    assert u.cost("claude-sonnet-5-5") == pytest.approx((1000 * 2 + 2000 * 2 * 1.25 + 10_000 * 2 * 0.05 + 100 * 10) / 1e6)
    assert u.cost("ollama/llama3.2") == 0.0
    assert u.cost("weird-model") is None


def test_agent_requests_caching_and_emits_metrics(monkeypatch):
    monkeypatch.setenv("PROMPT_CACHE", "1")
    client = FakeClient([resp([text("done")], stop="end_turn", cache_read_input_tokens=800)])
    events = []
    agent = ResearchAgent(client=client, tools={})
    result = agent.run("hi", on_event=lambda k, d: events.append((k, d)))
    assert client.calls[0]["cache_control"] == {"type": "ephemeral"}
    llm = next(d for k, d in events if k == "llm_call")
    assert llm["cache_read"] == 800 and llm["duration_ms"] >= 0 and llm["stop_reason"] == "end_turn"
    assert result.usage.cache_read_input_tokens == 800


def test_no_caching_for_local_models():
    client = FakeClient([resp([text("ok")], stop="end_turn")])
    ResearchAgent(client=client, model="ollama/llama3.2", tools={}).run("hi")
    assert "cache_control" not in client.calls[0]


# ---------- Ollama ----------

def test_translates_messages_to_openai_format():
    msgs = [
        {"role": "user", "content": "weather?"},
        {"role": "assistant", "content": [text("Searching."), tool("t1", "web_search", {"query": "weather"})]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "sunny"},
                                     {"type": "text", "text": "go on"}]},
    ]
    out = to_openai_messages("Be helpful", msgs)
    assert out[0] == {"role": "system", "content": "Be helpful"}
    assert out[2]["tool_calls"][0]["function"] == {"name": "web_search", "arguments": '{"query": "weather"}'}
    assert out[3] == {"role": "tool", "tool_call_id": "t1", "content": "sunny"}
    assert out[4] == {"role": "user", "content": "go on"}


def test_ollama_client_returns_claude_shaped_responses():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "tool_calls", "message": {"content": "", "tool_calls": [
                {"id": "c1", "function": {"name": "search", "arguments": '{"query": "orc"}'}}]}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 7}})

    client = OllamaClient(base_url="http://ollama", http=httpx.Client(transport=httpx.MockTransport(handler)))
    r = client.messages.create(model="ollama/qwen2.5", max_tokens=100, system="s",
                               messages=[{"role": "user", "content": "hi"}],
                               tools=[{"name": "search", "description": "d", "input_schema": {"type": "object"}}],
                               cache_control={"type": "ephemeral"})
    assert seen["body"]["model"] == "qwen2.5" and "cache_control" not in seen["body"]
    assert seen["body"]["tools"][0]["function"]["name"] == "search"
    assert r.stop_reason == "tool_use" and r.content[0].input == {"query": "orc"}
    assert (r.usage.input_tokens, r.usage.output_tokens) == (50, 7)


def test_local_models_are_enabled_by_environment(monkeypatch):
    monkeypatch.setenv("OLLAMA_MODELS", "llama3.2, qwen2.5")
    assert available_models()[-2:] == ["ollama/llama3.2", "ollama/qwen2.5"]


# ---------- Memory and collaboration ----------

class EchoAgent(ToolAgent):
    def system_prompt(self):
        return "Base."


def test_memory_in_the_prompt_and_new_memories():
    client = FakeClient([
        resp([tool("m1", "remember", {"fact": "Prints with resin"}), tool("m2", "remember", {"fact": "plays D&D"})]),
        resp([text("Noted.")], stop="end_turn"),
    ])
    events = []
    agent = EchoAgent(client=client, memory=["Lives in Mendoza", "plays D&D"])
    result = agent.run("I use resin", on_event=lambda k, d: events.append((k, d)))
    assert "Lives in Mendoza" in client.calls[0]["system"]
    assert any(t["name"] == "remember" for t in client.calls[0]["tools"])
    assert result.extra["new_memories"] == ["Prints with resin"]  # "plays D&D" was already there
    assert [d["item"] for k, d in events if k == "memory"] == ["Prints with resin"]


def test_without_memory_the_tool_is_not_offered():
    client = FakeClient([resp([text("ok")], stop="end_turn")])
    EchoAgent(client=client).run("hi")
    assert "remember" not in {t["name"] for t in client.calls[0].get("tools", [])}


def test_an_agent_asks_the_researcher_for_help():
    class SubResearch:
        def __init__(self, model, max_steps, max_words):
            self.model = model

        def run(self, q, on_event=None):
            on_event("tool_call", {"name": "web_search", "input": {"query": q}})
            return ResearchResult(q, "Resin costs about $30 per liter [1].", usage=Usage(500, 100), model=self.model)

    client = FakeClient([
        resp([tool("w", "ask_researcher", {"question": "resin price"})]),
        resp([text("About $30.")], stop="end_turn"),
    ])
    events = []
    agent = EchoAgent(client=client, research_factory=SubResearch)
    result = agent.run("how much does printing cost?", on_event=lambda k, d: events.append((k, d)))
    assert "$30 per liter" in client.calls[1]["messages"][-1]["content"][0]["content"]
    assert result.usage.input_tokens == 100 + 100 + 500  # includes the helper
    statuses = [d["status"] for k, d in events if k == "subagent"]
    assert statuses == ["start", "tool", "done"]


# ---------- Traces ----------

def test_trace_and_stats():
    db = Database(":memory:")
    trace = Trace("minis", "owner", "claude-haiku-5-5", "goblin")
    trace.record("llm_call", {"step": 1, "duration_ms": 900, "input_tokens": 100, "output_tokens": 20,
                              "cache_read": 300, "cache_write": 0, "stop_reason": "tool_use", "tools": ["search"]})
    trace.record("tool_result", {"step": 1, "name": "search", "duration_ms": 400, "error": False})
    trace.save(db, {"input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 300, "cost_usd": 0.0005})
    row = db.one("SELECT * FROM traces")
    assert (row["llm_calls"], row["tool_calls"], row["status"]) == (1, 1, "ok")
    stats = trace_stats(db)
    assert stats["runs"] == 1 and stats["cache_hit_rate"] == pytest.approx(0.75)
    assert stats["by_agent"][0]["agent"] == "minis"


# ---------- RAG ----------

class FakeEmbedder:
    """Toy embeddings: hashed bag of words, enough to test the search."""
    name = "fake/bow"

    def embed(self, texts, kind):
        out = np.zeros((len(texts), 64), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in t.lower().split():
                out[i, hash(w.strip(".,?")) % 64] += 1
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


def test_chunks_respect_size_and_pages():
    pages = [(1, "Sentence one. " * 120), (2, "Another page with text.")]
    chunks = chunk_pages(pages, size=300, overlap=50)
    assert all(len(c) <= 350 for _, c in chunks)
    assert chunks[-1] == (2, "Another page with text.")


def test_pdf_line_breaks_are_joined():
    chunks = chunk_pages([(1, "The golem is\nvulnerable to radiant damage.\n\nNew paragraph.")])
    assert "golem is vulnerable" in chunks[0][1]


def test_bm25_ranks_the_right_passage_first():
    docs = ["The golem is vulnerable to radiant damage.", "The tavern sells rations.", "The burgomaster pays gold."]
    scores = bm25_scores("what damage is the golem vulnerable to?", docs)
    assert scores.index(max(scores)) == 0


@pytest.mark.parametrize("embedder", [None, FakeEmbedder()])
def test_indexes_the_pdf_and_finds_answers(embedder):
    store = DocStore(Database(":memory:"), embedder)
    doc = store.add("ws1", "crypt-guide.pdf", SAMPLE_PDF)
    assert doc["pages"] == 4 and doc["chunks"] >= 4
    hits = store.search("ws1", "how many gold coins does the burgomaster offer", k=3)
    assert any("500 gold coins" in h.text for h in hits)
    assert store.search("other-space", "burgomaster") == []  # each space only sees its own
    assert store.delete("ws1", doc["id"]) and store.list("ws1") == []


def test_document_agent_cites_sources():
    store = DocStore(Database(":memory:"), None)
    store.add("ws", "crypt-guide.pdf", SAMPLE_PDF)
    client = FakeClient([
        resp([tool("s", "search_documents", {"query": "golem vulnerable"})]),
        resp([text("It is vulnerable to radiant damage [1].")], stop="end_turn"),
    ])
    result = RagAgent(store=store, workspace="ws", client=client).run("How do I beat the golem?")
    assert "crypt-guide.pdf" in client.calls[0]["system"]
    passage = client.calls[1]["messages"][-1]["content"][0]["content"]
    assert passage.startswith("[1] (crypt-guide.pdf, p.") and "radiant" in passage
    assert result.extra["sources"][0]["n"] == 1 and result.extra["sources"][0]["page"] == 3


# ---------- Scheduled tasks ----------

class FakeSearcher:
    def __init__(self):
        self.batches = [[MiniResult("printables", "Orc A", "https://p/1")],
                        [MiniResult("printables", "Orc A", "https://p/1"), MiniResult("printables", "Orc B", "https://p/2")]]

    def search(self, query, sites):
        return self.batches.pop(0), []


def test_watching_a_search_only_reports_new_models():
    db = Database(":memory:")
    sched = Scheduler(db, FakeSearcher(), research_factory=None)
    task = sched.create("owner", "minis_watch", "Orcs", {"query": "orc", "sites": ["printables"]}, 1)
    assert task["every_hours"] == 6  # minimum, to avoid hammering the sites
    assert sched.run_task(task["id"]) == "initial: 1 models"
    assert sched.run_task(task["id"]).startswith("1 new")
    items = sched.inbox("owner")
    assert items[0]["title"].startswith("🆕 1 new models") and items[0]["items"][0]["title"] == "Orc B"
    assert sched.unread("owner") == 2
    sched.mark_read("owner")
    assert sched.unread("owner") == 0


def test_scheduled_report_respects_the_quota():
    class R:
        def __init__(self, model, max_steps, max_words):
            self.model = model

        def run(self, q):
            return ResearchResult(q, "# News", usage=Usage(10, 5), model=self.model)

    db = Database(":memory:")
    budget = iter([True, False])
    sched = Scheduler(db, None, R, can_spend=lambda: next(budget))
    task = sched.create("owner", "research_digest", "Resin", {"question": "resin news"}, 24)
    assert sched.run_task(task["id"]) == "ok"
    assert sched.inbox("owner")[0]["body"].startswith("# News")
    assert sched.run_task(task["id"]) == "skipped: no daily quota left"


# ---------- Server ----------

AUTH = {"Authorization": "Bearer secret"}
DEMO = {"Authorization": "Bearer guest1", "X-Workspace": "device-1234abcd"}


def make_app(**kw):
    return TestClient(create_app(agent_factory=lambda **k: None, password="secret", demo_password="guest1",
                                 db=Database(":memory:"), embedder=None, start_scheduler=False, **kw))


def test_documents_per_space_and_saved_trace():
    class FakeRag:
        def __init__(self, store, workspace, model, memory, doc_ids):
            self.workspace = workspace

        def run(self, question, on_event):
            on_event("llm_call", {"step": 1, "duration_ms": 5, "input_tokens": 10, "output_tokens": 2,
                                  "cache_read": 0, "cache_write": 0, "stop_reason": "end_turn", "tools": []})
            r = ResearchResult(question, f"answer from {self.workspace}", usage=Usage(10, 2), model="claude-haiku-5-5")
            r.extra["sources"] = []
            return r

    c = make_app(rag_agent_factory=FakeRag)
    assert c.post("/api/docs/ask", headers=AUTH, json={"question": "hi"}).status_code == 400  # no documents
    doc = c.post("/api/docs/sample", headers=AUTH).json()
    assert doc["name"] == "crypt-guide.pdf"
    assert c.post("/api/docs/sample", headers=AUTH).json()["id"] == doc["id"]  # not duplicated
    assert c.get("/api/docs", headers=DEMO).json()["docs"] == []  # the demo user can't see your documents
    res = c.post("/api/docs/ask", headers=AUTH, json={"question": "who is the villain?"})
    report = [json.loads(x[6:]) for x in res.text.splitlines() if x.startswith("data: ")][-1]
    assert report["report"] == "answer from owner"
    traces = c.get("/api/traces", headers=AUTH).json()
    assert traces[0]["agent"] == "docs" and traces[0]["llm_calls"] == 1
    assert c.get(f"/api/traces/{traces[0]['id']}", headers=AUTH).json()["spans"][0]["type"] == "llm"
    assert c.get("/api/stats", headers=AUTH).json()["runs"] == 1


def test_dashboard_and_tasks_are_owner_only():
    c = make_app()
    for path in ("/api/stats", "/api/traces", "/api/tasks", "/api/inbox", "/api/evals"):
        assert c.get(path, headers=DEMO).status_code == 403
    assert c.get("/api/docs", headers={"Authorization": "Bearer guest1"}).status_code == 400  # no device id


def test_create_task_and_inbox():
    c = make_app()
    bad = c.post("/api/tasks", headers=AUTH, json={"kind": "minis_watch", "title": "Orcs", "every_hours": 6})
    assert bad.status_code == 400
    task = c.post("/api/tasks", headers=AUTH, json={
        "kind": "research_digest", "title": "News", "every_hours": 1, "question": "news"}).json()
    assert task["every_hours"] == 24 and task["params"]["model"] == "claude-haiku-5-5"
    assert c.patch(f"/api/tasks/{task['id']}?enabled=false", headers=AUTH).json()["enabled"] is False
    assert c.get("/api/inbox", headers=AUTH).json()["unread"] >= 0
    assert c.delete(f"/api/tasks/{task['id']}", headers=AUTH).json() == {"deleted": True}
