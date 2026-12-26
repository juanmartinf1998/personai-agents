"""Tools the research agent can use: search the web and read pages."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

MAX_PAGE_CHARS = 12_000  # per-page cap to keep token usage under control

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "web_search",
        "description": (
            "Searches the web and returns results with title, URL and snippet. "
            "Use it to find sources, then read the most promising ones with fetch_page."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Short, specific search query."},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
            },
            "required": ["query"],
        },
    },
    {
        "name": "fetch_page",
        "description": (
            "Downloads a web page and returns its main text (no menus or ads). "
            "Long pages are truncated."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string", "description": "Full URL (http or https)."}},
            "required": ["url"],
        },
    },
]


def web_search(query: str, max_results: int = 5) -> str:
    """Searches DuckDuckGo (free, no API key)."""
    from ddgs import DDGS

    results = DDGS().text(query, max_results=max(1, min(int(max_results), 10)))
    if not results:
        return "No results."
    lines = []
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. {r.get('title', '')}\n   URL: {r.get('href', '')}\n   {r.get('body', '')}")
    return "\n".join(lines)


def fetch_page(url: str) -> str:
    """Downloads a page and extracts the readable text."""
    import trafilatura

    if not url.startswith(("http://", "https://")):
        raise ValueError("The URL must start with http:// or https://")
    resp = httpx.get(
        url,
        follow_redirects=True,
        timeout=20,
        headers={"User-Agent": "Mozilla/5.0 (research-agent; personal study project)"},
    )
    resp.raise_for_status()
    text = trafilatura.extract(resp.text, include_links=False, include_comments=False) or ""
    if not text.strip():
        return "Could not extract readable text from this page."
    if len(text) > MAX_PAGE_CHARS:
        text = text[:MAX_PAGE_CHARS] + "\n\n[... text truncated ...]"
    return text


TOOL_FUNCTIONS: dict[str, Callable[..., str]] = {
    "web_search": web_search,
    "fetch_page": fetch_page,
}
