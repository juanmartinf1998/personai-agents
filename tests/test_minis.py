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


# ---------- Pictures ----------

def test_page_image_reads_og_image():
    from research_agent.minis.sources import page_image

    html = ('<html><head><title>x</title><meta content="https://img.example.com/dragon.jpg?w=600&amp;h=400" '
            'property="og:image"></head><body>' + "x" * 1000 + "</body></html>")
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=html)))
    assert page_image(client, "https://cults3d.com/en/3d-model/game/dragon") == "https://img.example.com/dragon.jpg?w=600&h=400"
    blocked = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, text=html)))
    assert page_image(blocked, "https://cults3d.com/x") is None


def test_results_without_picture_get_one_and_it_is_cached():
    from research_agent.minis.sources import MiniResult

    looked = []

    def finder(client, url):
        looked.append(url)
        return f"https://img.example.com/{url.rsplit('/', 1)[-1]}.jpg"

    def fake_web(site, query, limit):
        return [MiniResult(site=site.key, title="Dragon", url=f"https://{site.domain}/m/dragon", source="web")]

    searcher = MiniSearcher(client=mock_client({"printables": PRINTABLES_JSON}), web_search=fake_web,
                            image_finder=finder)
    results, _ = searcher.search("dragon", ["cults3d"])
    assert results[0].image == "https://img.example.com/dragon.jpg"
    searcher._cache.clear()
    searcher.search("dragon", ["cults3d"])
    assert len(looked) == 1  # the page's picture is remembered


def test_web_search_attaches_thumbnails_from_image_search(monkeypatch):
    import ddgs

    from research_agent.minis import sources

    class FakeDDGS:
        def text(self, q, max_results):
            return [{"href": "https://cults3d.com/en/3d-model/game/red-dragon", "title": "Red dragon | Cults3D"},
                    {"href": "https://cults3d.com/en/3d-model/game/owlbear", "title": "Owlbear - Cults3D"}]

        def images(self, q, max_results):
            return [{"url": "https://www.cults3d.com/en/3d-model/game/red-dragon/?ref=x",
                     "thumbnail": "https://tse1.mm.bing.net/th?id=abc", "image": "https://files.cults3d.com/a.jpg"}]

    monkeypatch.setattr(ddgs, "DDGS", FakeDDGS)
    out = sources.search_web(sources.SITES["cults3d"], "dragon", 5)
    assert [r.title for r in out] == ["Red dragon", "Owlbear"]
    assert out[0].image == "https://tse1.mm.bing.net/th?id=abc" and out[1].image is None


# ---------- Image proxy ----------

def test_image_proxy_signs_rewrites_and_refuses_unsigned(monkeypatch):
    from fastapi.testclient import TestClient

    from research_agent.minis.imageproxy import ImageProxy
    from research_agent.server import create_app

    png = b"\x89PNG\r\n\x1a\nfake"

    def handler(request):
        if request.url.host == "media.printables.com":
            return httpx.Response(200, content=png, headers={"content-type": "image/png"})
        return httpx.Response(200, text="<html>", headers={"content-type": "text/html"})

    proxy = ImageProxy(b"k", client=httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(ImageProxy, "public_host", staticmethod(lambda url: True))
    out = proxy.rewrite({"best": {"item": {"image": "https://media.printables.com/a.png", "url": "https://x"}},
                         "ranking": [{"item": {"image": None}}]})
    link = out["best"]["item"]["image"]
    assert link.startswith("/api/img?u=https%3A%2F%2Fmedia.printables.com") and out["best"]["item"]["url"] == "https://x"

    c = TestClient(create_app(password="secret", image_proxy=proxy, web_dir=None))
    res = c.get(link)
    assert res.status_code == 200 and res.content == png and res.headers["content-type"] == "image/png"
    assert c.get("/api/img?u=https%3A%2F%2Fevil.example%2Fa.png&s=0000").status_code == 403
    html_link = proxy.link("https://example.com/page")
    assert c.get(html_link).status_code == 404  # not an image


def test_image_proxy_refuses_private_addresses():
    from research_agent.minis.imageproxy import ImageProxy

    assert ImageProxy.public_host("http://127.0.0.1/x.png") is False
    assert ImageProxy.public_host("http://localhost:8765/api/me") is False
    assert ImageProxy.public_host("file:///etc/passwd") is False


def test_printables_image_paths():
    from research_agent.minis.sources import printables_image

    assert printables_image("media/prints/1/a.png") == "https://media.printables.com/media/prints/1/a.png"
    assert printables_image("/media/prints/1/a.png") == "https://media.printables.com/media/prints/1/a.png"
    assert printables_image("https://media.printables.com/x.png") == "https://media.printables.com/x.png"
    assert printables_image(None) is None
