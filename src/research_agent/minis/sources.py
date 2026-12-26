"""3D miniature sources: each preselected site has a connector.

- Printables: public GraphQL API (no key). Not officially documented, so it may change.
- MyMiniFactory: official v2 API (needs MMF_API_KEY). Without a key, DuckDuckGo search on the site.
- Thingiverse: official API (needs THINGIVERSE_TOKEN). Without a token, DuckDuckGo search on the site.
- Cults3D, MakerWorld and Thangs: DuckDuckGo search restricted to the site (site:...).

Searches don't use AI: they return structured data that the agent then compares.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

PER_SITE = 8
CACHE_TTL_S = 6 * 3600
USER_AGENT = "Mozilla/5.0 (ai-agents; personal study project)"


@dataclass
class MiniResult:
    site: str
    title: str
    url: str
    image: str | None = None
    author: str | None = None
    likes: int | None = None
    downloads: int | None = None
    price: float | None = None  # None = unknown; 0 = free
    currency: str | None = None
    tags: list[str] = field(default_factory=list)
    snippet: str | None = None
    source: str = "api"  # "api" or "web" (search-engine result, less data)

    @property
    def free(self) -> bool | None:
        return None if self.price is None else self.price == 0

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["free"] = self.free
        return d


@dataclass
class Site:
    key: str
    name: str
    domain: str
    api: Callable[[httpx.Client, str, int], list[MiniResult]] | None = None
    needs: str | None = None  # environment variable that enables the API

    @property
    def api_enabled(self) -> bool:
        return self.api is not None and (self.needs is None or bool(os.environ.get(self.needs)))

    @property
    def mode(self) -> str:
        return "api" if self.api_enabled else "web"


def _int(v: Any) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


# ---------- Printables (public GraphQL) ----------

PRINTABLES_QUERY = """
query SearchModels($query: String!, $limit: Int) {
  result: searchPrints2(query: $query, printType: print, limit: $limit) {
    items {
      id
      name
      slug
      likesCount
      downloadCount
      user { publicUsername handle }
      image { filePath }
    }
  }
}
"""


def search_printables(client: httpx.Client, query: str, limit: int) -> list[MiniResult]:
    resp = client.post(
        "https://api.printables.com/graphql/",
        json={"operationName": "SearchModels", "query": PRINTABLES_QUERY,
              "variables": {"query": query, "limit": limit}},
        headers={"origin": "https://www.printables.com", "graphql-client-version": "v1.0.96",
                 "content-type": "application/json"},
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("errors"):
        raise RuntimeError(payload["errors"][0].get("message", "GraphQL error"))
    items = ((payload.get("data") or {}).get("result") or {}).get("items") or []
    out = []
    for it in items:
        image = (it.get("image") or {}).get("filePath")
        user = it.get("user") or {}
        out.append(MiniResult(
            site="printables",
            title=it.get("name") or "(untitled)",
            url=f"https://www.printables.com/model/{it.get('id')}-{it.get('slug') or ''}".rstrip("-"),
            image=f"https://media.printables.com/{image}" if image else None,
            author=user.get("publicUsername") or user.get("handle"),
            likes=_int(it.get("likesCount")),
            downloads=_int(it.get("downloadCount")),
            # Most are free, but Printables also sells paid models: we don't claim either way.
        ))
    return out


# ---------- MyMiniFactory (official v2 API) ----------

def search_myminifactory(client: httpx.Client, query: str, limit: int) -> list[MiniResult]:
    resp = client.get(
        "https://www.myminifactory.com/api/v2/search",
        params={"q": query, "per_page": limit, "page": 1, "key": os.environ.get("MMF_API_KEY", "")},
        headers={"Accept": "application/json"},
    )
    resp.raise_for_status()
    out = []
    for it in (resp.json().get("items") or [])[:limit]:
        images = it.get("images") or []
        primary = next((i for i in images if i.get("is_primary")), images[0] if images else None)
        image = None
        if primary:
            image = ((primary.get("thumbnail") or {}).get("url") or (primary.get("large") or {}).get("url"))
        price, currency = _mmf_price(it)
        out.append(MiniResult(
            site="myminifactory",
            title=it.get("name") or "(untitled)",
            url=it.get("url") or "",
            image=image,
            author=(it.get("designer") or {}).get("username"),
            likes=_int(it.get("likes")),
            downloads=_int(it.get("downloads")),
            price=price,
            currency=currency,
            tags=[str(t) for t in (it.get("tags") or [])][:8],
        ))
    return out


def _mmf_price(it: dict[str, Any]) -> tuple[float | None, str | None]:
    raw = it.get("price")
    if isinstance(raw, dict):
        value = raw.get("value", raw.get("amount"))
        try:
            return float(value or 0), raw.get("currency") or raw.get("symbol")
        except (TypeError, ValueError):
            return None, None
    if isinstance(raw, (int, float)):
        return float(raw), None
    if it.get("free") is True or it.get("is_free") is True:
        return 0.0, None
    return None, None


# ---------- Thingiverse (official API with token) ----------

def search_thingiverse(client: httpx.Client, query: str, limit: int) -> list[MiniResult]:
    resp = client.get(
        f"https://api.thingiverse.com/search/{quote(query, safe='')}",
        params={"type": "things", "per_page": limit, "page": 1},
        headers={"Authorization": f"Bearer {os.environ.get('THINGIVERSE_TOKEN', '')}"},
    )
    resp.raise_for_status()
    data = resp.json()
    hits = data.get("hits") if isinstance(data, dict) else data
    out = []
    for it in (hits or [])[:limit]:
        out.append(MiniResult(
            site="thingiverse",
            title=it.get("name") or "(untitled)",
            url=it.get("public_url") or f"https://www.thingiverse.com/thing:{it.get('id')}",
            image=it.get("preview_image") or it.get("thumbnail"),
            author=(it.get("creator") or {}).get("name"),
            likes=_int(it.get("like_count")),
            downloads=_int(it.get("download_count")),
            price=0.0,  # Thingiverse files are free
        ))
    return out


# ---------- Site-restricted search (no API) ----------

def search_web(site: Site, query: str, limit: int) -> list[MiniResult]:
    from ddgs import DDGS

    hits = DDGS().text(f"site:{site.domain} {query}", max_results=limit) or []
    out = []
    for h in hits:
        url = h.get("href") or ""
        if site.domain not in url:
            continue  # the search engine sometimes mixes in other domains
        suffix = rf"\s*[|\-–]\s*{re.escape(site.name)}.*$"  # strips " | Cults3D" from the title
        title = re.sub(suffix, "", h.get("title") or "", flags=re.IGNORECASE).strip()
        out.append(MiniResult(site=site.key, title=title or url, url=url, snippet=(h.get("body") or "")[:240],
                              source="web"))
    return out


SITES: dict[str, Site] = {
    s.key: s
    for s in [
        Site("printables", "Printables", "printables.com", search_printables),
        Site("myminifactory", "MyMiniFactory", "myminifactory.com", search_myminifactory, "MMF_API_KEY"),
        Site("thingiverse", "Thingiverse", "thingiverse.com", search_thingiverse, "THINGIVERSE_TOKEN"),
        Site("cults3d", "Cults3D", "cults3d.com"),
        Site("makerworld", "MakerWorld", "makerworld.com"),
        Site("thangs", "Thangs", "thangs.com"),
    ]
}
DEFAULT_SITES = ["printables", "myminifactory", "thingiverse", "cults3d"]


class MiniSearcher:
    """Searches the chosen sites in parallel, with a cache to avoid repeating queries."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        web_search: Callable[[Site, str, int], list[MiniResult]] = search_web,
        sites: dict[str, Site] | None = None,
    ) -> None:
        self.client = client or httpx.Client(timeout=15, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
        self.web_search = web_search
        self.sites = sites or SITES
        self._cache: dict[tuple[str, str], tuple[float, list[MiniResult]]] = {}
        self._lock = threading.Lock()

    def _one(self, site: Site, query: str) -> tuple[list[MiniResult], str | None]:
        key = (site.key, query.lower().strip())
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
                return hit[1], None
        try:
            if site.api_enabled:
                results = site.api(self.client, query, PER_SITE)  # type: ignore[misc]
            else:
                results = self.web_search(site, query, PER_SITE)
        except Exception as exc:  # noqa: BLE001 — one site being down doesn't stop the others
            return [], f"{site.name}: {type(exc).__name__}"
        with self._lock:
            self._cache[key] = (time.monotonic(), results)
        return results, None

    def search(self, query: str, site_keys: list[str]) -> tuple[list[MiniResult], list[str]]:
        sites = [self.sites[k] for k in site_keys if k in self.sites]
        if not sites:
            return [], ["No sites selected."]
        with ThreadPoolExecutor(max_workers=len(sites)) as pool:
            outcomes = list(pool.map(lambda s: self._one(s, query), sites))
        results: list[MiniResult] = []
        errors: list[str] = []
        for res, err in outcomes:
            results.extend(res)
            if err:
                errors.append(err)
        return results, errors


def describe_sites() -> list[dict[str, Any]]:
    return [
        {"key": s.key, "name": s.name, "mode": s.mode, "default": s.key in DEFAULT_SITES,
         "needs": s.needs if not s.api_enabled else None}
        for s in SITES.values()
    ]
