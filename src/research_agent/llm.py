"""Model layer: Claude through the API or local models with Ollama, behind one interface.

Agents always call `client.messages.create(...)` in Claude's format. For local models,
`OllamaClient` translates that format to Ollama's (OpenAI-compatible) API and returns the response
shaped like Claude's, so the agent loop doesn't change.

Local models are named "ollama/<model>" (e.g. "ollama/llama3.2") and are enabled with
OLLAMA_MODELS=llama3.2,qwen2.5 and, if needed, OLLAMA_URL=http://localhost:11434.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

# USD prices per million tokens (input, output). Check them at
# https://platform.claude.com/docs/en/about-claude/pricing
PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
# Prompt caching: cache writes cost 1.25x input; reads 0.1x (0.05x on Sonnet and Opus 5.5).
CACHE_WRITE_MULT = 1.25
CACHE_READ_MULT: dict[str, float] = {"claude-sonnet-5-5": 0.05, "claude-opus-5-5": 0.05}
LOCAL_PREFIX = "ollama/"


def is_local(model: str) -> bool:
    return model.startswith(LOCAL_PREFIX)


def ollama_url() -> str:
    return os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")


_tags_cache: tuple[float, list[str] | None] = (0.0, None)


def ollama_installed_models(max_age: float = 10.0) -> list[str] | None:
    """Models installed in the local Ollama (asks its API, cached a few seconds). None = Ollama not running."""
    global _tags_cache
    now = time.time()
    if now - _tags_cache[0] < max_age:
        return _tags_cache[1]
    try:
        resp = httpx.get(f"{ollama_url()}/api/tags", timeout=1.5)
        resp.raise_for_status()
        names: list[str] | None = sorted(m["name"] for m in resp.json().get("models", []))
    except (httpx.HTTPError, ValueError, KeyError):
        names = None
    _tags_cache = (now, names)
    return names


def forget_ollama_models() -> None:
    global _tags_cache
    _tags_cache = (0.0, None)


def local_models() -> list[str]:
    """Ollama models: the ones in OLLAMA_MODELS, plus the installed ones when OLLAMA_AUTODETECT=1 (desktop)."""
    names = [m.strip() for m in os.environ.get("OLLAMA_MODELS", "").split(",") if m.strip()]
    if os.environ.get("OLLAMA_AUTODETECT", "").lower() in {"1", "true", "yes"}:
        names += [n for n in (ollama_installed_models() or []) if n not in names]
    return [f"{LOCAL_PREFIX}{n}" for n in names]


def available_models() -> list[str]:
    return list(PRICES) + local_models()


def caching_enabled() -> bool:
    return os.environ.get("PROMPT_CACHE", "1") not in {"0", "false", "no"}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0

    def add(self, other: Any) -> None:
        for name in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            setattr(self, name, getattr(self, name) + int(getattr(other, name, 0) or 0))

    @property
    def total_input(self) -> int:
        return self.input_tokens + self.cache_read_input_tokens + self.cache_creation_input_tokens

    def cost(self, model: str) -> float | None:
        if is_local(model):
            return 0.0
        if model not in PRICES:
            return None
        pin, pout = PRICES[model]
        read_mult = CACHE_READ_MULT.get(model, 0.1)
        total = (
            self.input_tokens * pin
            + self.cache_creation_input_tokens * pin * CACHE_WRITE_MULT
            + self.cache_read_input_tokens * pin * read_mult
            + self.output_tokens * pout
        )
        return total / 1_000_000

    def as_dict(self) -> dict[str, int]:
        return dict(self.__dict__)


# ---------- Clients ----------

_anthropic_client = None
_lock = threading.Lock()


def reset_client() -> None:
    """Forgets the cached Claude client (after the API key changes)."""
    global _anthropic_client
    with _lock:
        _anthropic_client = None


def make_client(model: str = "") -> Any:
    """Returns the client for the model (Claude or Ollama)."""
    if is_local(model):
        return OllamaClient()
    global _anthropic_client
    with _lock:
        if _anthropic_client is None:
            import anthropic

            _anthropic_client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
        return _anthropic_client


@dataclass
class Block:
    type: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: dict[str, Any] = field(default_factory=dict)


@dataclass
class Response:
    content: list[Block]
    stop_reason: str
    usage: Usage


def _get(obj: Any, key: str, default: Any = None) -> Any:
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def to_openai_messages(system: Any, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if system:
        text = system if isinstance(system, str) else "\n".join(_get(b, "text", "") for b in system)
        out.append({"role": "system", "content": text})
    for msg in messages:
        role, content = msg["role"], msg["content"]
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        texts, tool_calls, tool_results = [], [], []
        for block in content:
            kind = _get(block, "type")
            if kind == "text":
                texts.append(_get(block, "text", ""))
            elif kind == "tool_use":
                tool_calls.append({
                    "id": _get(block, "id"), "type": "function",
                    "function": {"name": _get(block, "name"), "arguments": json.dumps(_get(block, "input", {}))},
                })
            elif kind == "tool_result":
                result = _get(block, "content", "")
                if not isinstance(result, str):
                    result = "\n".join(_get(b, "text", "") for b in result)
                tool_results.append({"role": "tool", "tool_call_id": _get(block, "tool_use_id"), "content": result})
        if role == "assistant":
            entry: dict[str, Any] = {"role": "assistant", "content": "\n".join(texts) or None}
            if tool_calls:
                entry["tool_calls"] = tool_calls
            out.append(entry)
        else:
            out.extend(tool_results)
            if texts:
                out.append({"role": "user", "content": "\n".join(texts)})
    return out


class OllamaClient:
    """Client with Claude's interface (`.messages.create`) that talks to Ollama."""

    def __init__(self, base_url: str | None = None, http: httpx.Client | None = None) -> None:
        self.base_url = (base_url or ollama_url()).rstrip("/")
        self.http = http or httpx.Client(timeout=300)  # local models on a modest PC can be slow
        self.messages = self

    def create(self, *, model: str, messages: list[dict[str, Any]], max_tokens: int = 2048,
               system: Any = None, tools: list[dict[str, Any]] | None = None,
               tool_choice: dict[str, Any] | None = None, **_: Any) -> Response:
        body: dict[str, Any] = {
            "model": model.removeprefix(LOCAL_PREFIX),
            "messages": to_openai_messages(system, messages),
            "max_tokens": max_tokens,
        }
        if tools:
            body["tools"] = [
                {"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                  "parameters": t["input_schema"]}}
                for t in tools
            ]
            if tool_choice and tool_choice.get("type") == "tool":
                body["tool_choice"] = {"type": "function", "function": {"name": tool_choice["name"]}}
        resp = self.http.post(f"{self.base_url}/v1/chat/completions", json=body)
        resp.raise_for_status()
        data = resp.json()
        choice = data["choices"][0]
        message = choice.get("message") or {}
        blocks: list[Block] = []
        if message.get("content"):
            blocks.append(Block(type="text", text=message["content"]))
        for i, call in enumerate(message.get("tool_calls") or []):
            fn = call.get("function") or {}
            args = fn.get("arguments") or "{}"
            try:
                parsed = json.loads(args) if isinstance(args, str) else dict(args)
            except json.JSONDecodeError:
                parsed = {}
            blocks.append(Block(type="tool_use", id=call.get("id") or f"call_{i}", name=fn.get("name", ""),
                                input=parsed))
        has_tools = any(b.type == "tool_use" for b in blocks)
        usage = data.get("usage") or {}
        return Response(
            content=blocks,
            stop_reason="tool_use" if has_tools else ("max_tokens" if choice.get("finish_reason") == "length"
                                                      else "end_turn"),
            usage=Usage(input_tokens=int(usage.get("prompt_tokens", 0)),
                        output_tokens=int(usage.get("completion_tokens", 0))),
        )
