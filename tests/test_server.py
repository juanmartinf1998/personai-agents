"""Server tests with a fake agent (no network or API key)."""

import json

import pytest
from fastapi.testclient import TestClient

from research_agent.agent import ResearchResult, Usage
from research_agent.server import create_app


class FakeAgent:
    def __init__(self, model, max_steps):
        self.model = model

    def run(self, question, on_event=None):
        on_event("tool_call", {"step": 1, "name": "web_search", "input": {"query": question}})
        on_event("tool_result", {"step": 1, "name": "web_search", "error": False, "preview": "ok"})
        on_event("done", {"step": 2, "usage": Usage(10, 5)})
        return ResearchResult(question=question, report="# Report", steps=[{}], usage=Usage(10, 5), model=self.model)


class FailingAgent(FakeAgent):
    def run(self, question, on_event=None):
        raise RuntimeError("out of credit")


def make_client(agent=FakeAgent, limit=5, tmp_path=None):
    return TestClient(create_app(agent_factory=agent, password="secret", daily_limit=limit, web_dir=tmp_path))


AUTH = {"Authorization": "Bearer secret"}


def events(res):
    return [json.loads(line[6:]) for line in res.text.splitlines() if line.startswith("data: ")]


def test_rejects_without_password():
    c = make_client()
    assert c.get("/api/me").status_code == 401
    assert c.get("/api/me", headers={"Authorization": "Bearer other"}).status_code == 401
    assert c.get("/api/health").status_code == 200


def test_me_returns_models_and_quota():
    data = make_client().get("/api/me", headers=AUTH).json()
    assert data["remaining_today"] == 5 and "claude-haiku-5-5" in data["models"]


def test_research_streams_events_and_report():
    c = make_client()
    res = c.post("/api/research", headers=AUTH, json={"question": "Rust or Go?"})
    assert res.status_code == 200
    evs = events(res)
    types = [e["type"] for e in evs]
    assert types[0] == "tool_call" and types[-1] == "report"
    assert evs[-1]["report"] == "# Report" and evs[-1]["input_tokens"] == 10
    done = next(e for e in evs if e["type"] == "done")
    assert {k: done["usage"][k] for k in ("input_tokens", "output_tokens")} == {"input_tokens": 10, "output_tokens": 5}
    assert c.get("/api/me", headers=AUTH).json()["remaining_today"] == 4


def test_daily_limit():
    c = make_client(limit=1)
    assert c.post("/api/research", headers=AUTH, json={"question": "one"}).status_code == 200
    res = c.post("/api/research", headers=AUTH, json={"question": "two"})
    assert res.status_code == 429 and "daily request limit" in res.json()["detail"]


def test_model_not_allowed():
    res = make_client().post("/api/research", headers=AUTH, json={"question": "hello", "model": "gpt-9"})
    assert res.status_code == 400


def test_agent_error_arrives_as_an_event():
    res = make_client(agent=FailingAgent).post("/api/research", headers=AUTH, json={"question": "hello"})
    evs = events(res)
    assert evs[-1]["type"] == "error" and "out of credit" in evs[-1]["message"]


def test_serves_the_web_app(tmp_path):
    (tmp_path / "index.html").write_text("<h1>app</h1>")
    c = make_client(tmp_path=tmp_path)
    assert "app" in c.get("/").text


def test_requires_a_configured_password(monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    with pytest.raises(RuntimeError):
        create_app(agent_factory=FakeAgent, password="")


# ---------- Demo user ----------

DEMO = {"Authorization": "Bearer try123"}


def make_demo_client(public=False, demo_limit=2):
    return TestClient(create_app(
        agent_factory=FakeAgent, password="secret", daily_limit=5,
        demo_password="try123", demo_daily_limit=demo_limit, demo_public=public,
    ))


def test_demo_has_its_own_role_quota_and_model():
    c = make_demo_client()
    me = c.get("/api/me", headers=DEMO).json()
    assert me["role"] == "demo" and me["models"] == ["claude-haiku-5-5"] and me["remaining_today"] == 2
    assert c.get("/api/me", headers=AUTH).json()["role"] == "owner"


def test_demo_cannot_use_expensive_models():
    res = make_demo_client().post("/api/research", headers=DEMO,
                                  json={"question": "hello", "model": "claude-sonnet-5-5"})
    assert res.status_code == 400


def test_demo_has_a_separate_limit():
    c = make_demo_client(demo_limit=1)
    assert c.post("/api/research", headers=DEMO, json={"question": "one"}).status_code == 200
    res = c.post("/api/research", headers=DEMO, json={"question": "two"})
    assert res.status_code == 429 and "demo" in res.json()["detail"]
    # the owner's quota is untouched
    assert c.get("/api/me", headers=AUTH).json()["remaining_today"] == 5


def test_public_config_only_when_enabled():
    assert make_demo_client(public=False).get("/api/config").json() == {"demo_enabled": True, "demo_password": None, "local": False, "build": ""}
    assert make_demo_client(public=True).get("/api/config").json()["demo_password"] == "try123"
    assert make_client().get("/api/config").json()["demo_enabled"] is False


def test_demo_with_the_same_password_fails():
    with pytest.raises(RuntimeError):
        create_app(agent_factory=FakeAgent, password="same", demo_password="same")
