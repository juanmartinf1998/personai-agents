"""Miniature finder tests: connectors with faked HTTP, cache, agent and server."""

import json
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi.testclient import TestClient

from research_agent.minis import MiniAgent, MiniResult, MiniSearcher
from research_agent.minis.sources import SITES, search_myminifactory, search_printables, search_thingiverse
from research_agent.server import create_app

PRINTABLES_JSON = {"data": {"result": {"items": [
    {"id": "123", "name": "Goblin Archer", "slug": "goblin-archer", "likesCount": 850, "downloadCount": 9100,
     "user": {"publicUsername": "MiniMaker"}, "image": {"filePath": "media/prints/123/goblin.webp"}},
    {"id": "456", "name": "Goblin Warband", "slug": "goblin-warband", "likesCount": 120, "downloadCount": 900,
     "user": {"handle": "otro"}, "image": None},
]}}}

MMF_JSON = {"items": [{
    "id": 9, "name": "Owlbear 32mm presupported", "url": "https://www.myminifactory.com/object/owlbear-9",
    "designer": {"username": "Loot"}, "likes": 300, "tags": ["owlbear", "dnd"],
    "price": {"value": 4.5, "currency": "USD"},
    "images": [{"is_primary": True, "thumbnail": {"url": "https://cdn.mmf/owl-thumb.jpg"}}],
}]}

THINGI_JSON = {"hits": [{"id": 77, "name": "Skeleton Warrior", "public_url": "https://www.thingiverse.com/thing:77",
                         "thumbnail": "https://cdn.thingiverse/skel.jpg", "like_count": 42,
                         "creator": {"name": "bones"}}]}


def mock_client(routes):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        for host, payload in routes.items():
            if host in request.url.host:
                return httpx.Response(200, json=payload)
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    client.calls = calls
    return client


# ---------- Connectors ----------

def test_printables_parses_results():
    client = mock_client({"printables": PRINTABLES_JSON})
    results = search_printables(client, "goblin archer", 8)
    first = results[0]
    assert first.url == "https://www.printables.com/model/123-goblin-archer"
    assert first.image == "https://media.printables.com/media/prints/123/goblin.webp"
    assert (first.likes, first.downloads, first.author) == (850, 9100, "MiniMaker")
    assert first.price is None  # we don't claim it's free
    assert results[1].image is None and results[1].author == "otro"
    body = json.loads(client.calls[0].content)
    assert body["variables"] == {"query": "goblin archer", "limit": 8}
    assert client.calls[0].headers["origin"] == "https://www.printables.com"


def test_printables_graphql_error():
    client = mock_client({"printables": {"errors": [{"message": "boom"}]}})
    with pytest.raises(RuntimeError, match="boom"):
        search_printables(client, "x", 8)


def test_myminifactory_parses_price_and_image(monkeypatch):
    monkeypatch.setenv("MMF_API_KEY", "key")
    client = mock_client({"myminifactory": MMF_JSON})
    r = search_myminifactory(client, "owlbear", 8)[0]
    assert (r.price, r.currency, r.image, r.free) == (4.5, "USD", "https://cdn.mmf/owl-thumb.jpg", False)
    assert client.calls[0].url.params["key"] == "key"


def test_thingiverse_uses_token(monkeypatch):
    monkeypatch.setenv("THINGIVERSE_TOKEN", "tok")
    client = mock_client({"thingiverse": THINGI_JSON})
    r = search_thingiverse(client, "skeleton warrior", 8)[0]
    assert r.free is True and r.likes == 42
    assert client.calls[0].headers["authorization"] == "Bearer tok"
    assert "skeleton%20warrior" in str(client.calls[0].url)


def test_sites_without_key_use_web_search(monkeypatch):
    monkeypatch.delenv("MMF_API_KEY", raising=False)
    assert SITES["myminifactory"].mode == "web"
    assert SITES["printables"].mode == "api"
    monkeypatch.setenv("MMF_API_KEY", "x")
    assert SITES["myminifactory"].mode == "api"


# ---------- Searcher ----------

def fake_web(site, query, limit):
    return [MiniResult(site=site.key, title=f"{query} on {site.name}", url=f"https://{site.domain}/{query}",
                       source="web", snippet="presupported 32mm")]


def test_searches_in_parallel_with_cache_and_tolerates_errors(monkeypatch):
    monkeypatch.delenv("MMF_API_KEY", raising=False)
    calls = []

    def flaky_web(site, query, limit):
        calls.append(site.key)
        if site.key == "thangs":
            raise TimeoutError
        return fake_web(site, query, limit)

    searcher = MiniSearcher(client=mock_client({"printables": PRINTABLES_JSON}), web_search=flaky_web)
    results, errors = searcher.search("goblin", ["printables", "cults3d", "thangs"])
    assert {r.site for r in results} == {"printables", "cults3d"}
    assert errors == ["Thangs: TimeoutError"]
    searcher.search("Goblin ", ["cults3d"])  # same query: served from the cache
    assert calls.count("cults3d") == 1


# ---------- Agent ----------

def tool(id_, name, input_):
    return NS(type="tool_use", id=id_, name=name, input=input_)


def resp(content, stop="tool_use"):
    return NS(content=content, stop_reason=stop, usage=NS(input_tokens=100, output_tokens=40))


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def make_agent(responses, **kw):
    searcher = MiniSearcher(client=mock_client({"printables": PRINTABLES_JSON}), web_search=fake_web)
    client = FakeClient(responses)
    agent = MiniAgent(sites=["printables", "cults3d"], prefs={"printer": "Resin", "budget": "Free only"},
                      searcher=searcher, client=client, **kw)
    return agent, client


def test_searches_and_recommends_in_two_rounds():
    agent, client = make_agent([
        resp([tool("a", "search", {"query": "goblin archer miniature"})]),
        resp([tool("b", "recommend", {
            "summary": "There are good free options.",
            "best": {"id": "r1", "why": "Very popular and presupported."},
            "best_score": 9,
            "ranking": [{"id": "r3", "score": 7, "why": "Alternative"}, {"id": "r1", "score": 9, "why": "dup"},
                        {"id": "r99", "score": 5, "why": "doesn't exist"}],
            "tips": ["Print at 0.05 mm"],
        })]),
    ])
    events = []
    result = agent.run("a goblin archer", on_event=lambda k, d: events.append(k))
    rec = result.extra["recommendation"]
    assert rec["best"]["item"]["title"] == "Goblin Archer" and rec["best"]["score"] == 9
    assert [r["id"] for r in rec["ranking"]] == ["r3"]  # no duplicates or made-up ids
    assert len(client.calls) == 2  # recommend ends the agent without another round
    assert "results" in events and events[-1] == "done"
    prompt = client.calls[0]["system"]
    assert "Resin" in prompt and "Printables, Cults3D" in prompt
    listing = client.calls[1]["messages"][-1]["content"][0]["content"]
    assert "r1 [Printables] Goblin Archer" in listing and "likes: 850" in listing and "· web" in listing


def test_made_up_id_returns_an_error_and_the_model_fixes_it():
    agent, client = make_agent([
        resp([tool("a", "search", {"query": "goblin"})]),
        resp([tool("b", "recommend", {"summary": "x", "best": {"id": "r50", "why": "?"}, "ranking": []})]),
        resp([tool("c", "recommend", {"summary": "x", "best": {"id": "r2", "why": "ok"}, "ranking": []})]),
    ])
    result = agent.run("goblin")
    assert client.calls[2]["messages"][-1]["content"][0]["is_error"] is True
    assert result.extra["recommendation"]["best"]["id"] == "r2"


def test_search_limit_and_popularity_fallback():
    responses = [resp([tool(f"t{i}", "search", {"query": f"goblin {i}"})]) for i in range(4)]
    responses.append(resp([NS(type="text", text="I couldn't decide.")], stop="end_turn"))
    agent, client = make_agent(responses, max_steps=5)
    result = agent.run("goblin")
    errors = [m["content"][0] for m in client.calls[-1]["messages"] if m["role"] == "user" and isinstance(
        m["content"], list) and m["content"] and m["content"][0].get("is_error")]
    assert errors and "3 searches" in errors[0]["content"]
    rec = result.extra["recommendation"]
    assert rec["best"] is None and rec["ranking"][0]["item"]["likes"] == 850


# ---------- Server ----------

AUTH = {"Authorization": "Bearer secret"}


def test_minis_endpoints():
    class FakeMini:
        def __init__(self, sites, prefs, searcher, model):
            self.sites, self.prefs = sites, prefs

        def run(self, question, on_event):
            from research_agent.agent import ResearchResult, Usage
            on_event("tool_call", {"step": 1, "name": "search", "input": {"query": "goblin"}})
            r = ResearchResult(question, "", usage=Usage(10, 5), model="claude-haiku-5-5")
            r.extra["recommendation"] = {"summary": f"{self.sites}|{self.prefs['printer']}"}
            return r

    c = TestClient(create_app(agent_factory=lambda **k: None, minis_agent_factory=FakeMini, password="secret"))
    sites = c.get("/api/minis/sites", headers=AUTH).json()
    assert {s["key"] for s in sites} >= {"printables", "cults3d"} and sites[0]["mode"] == "api"
    res = c.post("/api/minis/search", headers=AUTH, json={
        "question": "goblin", "sites": ["cults3d", "made-up"], "prefs": {"printer": "FDM"}})
    events = [json.loads(line[6:]) for line in res.text.splitlines() if line.startswith("data: ")]
    assert events[-1]["type"] == "report"
    assert events[-1]["recommendation"]["summary"] == "['cults3d']|FDM"
    assert c.get("/api/minis/sites").status_code == 401
