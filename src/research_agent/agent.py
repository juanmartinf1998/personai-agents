"""Agent loop: reason -> call tools -> observe -> repeat -> answer."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, ClassVar

from .language import detect_language, instruction_for, user_part
from .llm import PRICES, Usage, caching_enabled, is_local, make_client
from .prompt_enhancer import enhance
from .tools import TOOL_FUNCTIONS, TOOL_SCHEMAS

__all__ = ["PRICES", "ResearchAgent", "ResearchResult", "ToolAgent", "Usage", "make_client"]

LANGUAGE_RULE = "Always reply in the same language as the user's message (English by default)."

MEMORY_LIMIT = 30
MEMORY_TOOL = {
    "name": "remember",
    "description": (
        "Saves a stable fact about the user for future conversations (preferences, gear, context). "
        "E.g. 'prints with resin', 'plays D&D 5e', 'lives in Mendoza'. Never save sensitive data "
        "(health, passwords, account numbers) or one-off details."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"fact": {"type": "string", "maxLength": 160}},
        "required": ["fact"],
    },
}
RESEARCH_TOOL = {
    "name": "ask_researcher",
    "description": (
        "Asks the research agent to search the web and return a short summary with sources. "
        "Use it only when you need outside facts (current prices, specs, news)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"question": {"type": "string"}},
        "required": ["question"],
    },
}

SYSTEM_PROMPT = """You are a research agent. Today's date is {today}.

Your job:
1. Briefly plan what you need to find out.
2. Use web_search to find sources and fetch_page to read the best ones (at least 2 or 3).
3. Cross-check the sources; if they disagree, say so.
4. When you have enough information, write the final report in Markdown:
   - A title with #
   - A 2–3 line summary
   - Sections with ## covering the findings, citing with [1], [2], ...
   - A final "## Sources" section with the numbered list of URLs you cited.

Rules: never invent facts or URLs; only cite pages you read or saw in the results.
{language} Be concise: no more than {max_words} words."""


@dataclass
class ResearchResult:
    question: str
    report: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    charts: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)  # agent-specific data

    @property
    def cost_usd(self) -> float | None:
        return self.usage.cost(self.model)


EventCallback = Callable[[str, dict[str, Any]], None]


class ToolAgent:
    """Generic agent: the model calls tools until it answers without asking for more.

    Subclasses define `tool_schemas`, the tool functions and `system_prompt()`.
    """

    tool_schemas: ClassVar[list[dict[str, Any]]] = []
    # Tools that finish the job: once the model calls one, the agent stops without another round.
    terminal_tools: ClassVar[set[str]] = set()
    final_nudge = "You are out of steps. Answer now with the information you have."
    # Which template the prompt enhancer uses (see prompt_enhancer.py); "" = no enhancing.
    enhance_kind: ClassVar[str] = ""
    # Set by the server per request: forced reply language ("Spanish"…) and whether to improve the question.
    reply_language: str | None = None
    enhance: bool = False

    def __init__(
        self,
        client: Any = None,
        model: str = "claude-haiku-5-5",
        max_steps: int = 12,
        max_tokens: int = 4096,
        tools: dict[str, Callable[..., str]] | None = None,
        memory: list[str] | None = None,
        research_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.client = client if client is not None else make_client(model)
        self.model = model
        self.max_steps = max_steps
        self.max_tokens = max_tokens
        self.tools = tools or {}
        self._emit: EventCallback = lambda kind, data: None
        self._result: ResearchResult | None = None
        self.extra_schemas: list[dict[str, Any]] = []
        # Memory: facts about the user that live on their device and travel with each request.
        self.memory = [str(m)[:200] for m in memory[:MEMORY_LIMIT]] if memory is not None else None
        self.new_memories: list[str] = []
        # Collaboration: this agent can ask the researcher for help.
        self.research_factory = research_factory
        if research_factory is not None:
            self.extra_schemas.append(RESEARCH_TOOL)

    @property
    def all_tools(self) -> dict[str, Callable[..., str]]:
        extra: dict[str, Callable[..., str]] = {}
        if self.memory is not None:
            extra["remember"] = self.remember
        if self.research_factory is not None:
            extra["ask_researcher"] = self.ask_researcher
        return {**self.tools, **extra}

    @property
    def all_schemas(self) -> list[dict[str, Any]]:
        schemas = list(self.tool_schemas) + self.extra_schemas
        if self.memory is not None:
            schemas.append(MEMORY_TOOL)
        return schemas

    def remember(self, fact: str) -> str:
        fact = " ".join(str(fact).split())[:160]
        if not fact:
            raise ValueError("The fact is empty.")
        if len(self.new_memories) >= 3:
            raise ValueError("You already saved 3 facts in this conversation.")
        if fact.lower() in {m.lower() for m in (self.memory or []) + self.new_memories}:
            return "That fact was already saved."
        self.new_memories.append(fact)
        self._emit("memory", {"item": fact})
        return "Saved to the user's memory."

    def ask_researcher(self, question: str) -> str:
        assert self.research_factory is not None
        self._emit("subagent", {"agent": "research", "status": "start", "question": question})

        def forward(kind: str, data: dict[str, Any]) -> None:
            if kind == "tool_call":
                self._emit("subagent", {"agent": "research", "status": "tool", "name": data["name"],
                                        "input": data["input"]})

        sub = self.research_factory(model=self.model, max_steps=6, max_words=250)
        result = sub.run(question, on_event=forward)
        if self._result is not None:
            self._result.usage.add(result.usage)  # the helper's cost is added to this agent's
        self._emit("subagent", {"agent": "research", "status": "done"})
        return result.report or "The researcher found nothing."

    def system_prompt(self) -> str:
        raise NotImplementedError

    def _system(self) -> str:
        system = self.system_prompt()
        if self.memory is not None:
            known = "\n".join(f"- {m}" for m in self.memory) or "- (nothing yet)"
            system += (
                "\n\nWhat you know about the user (memory stored on their device):\n" + known +
                "\nUse these facts when relevant. If the user mentions a new stable preference, "
                "save it with `remember`."
            )
        return system

    def _run_tool(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        fn = self.all_tools.get(name)
        if fn is None:
            return f"Unknown tool: {name}", True
        try:
            return fn(**args), False
        except Exception as exc:  # the error goes back to the model so it can try something else
            return f"Error running {name}: {type(exc).__name__}: {exc}", True

    def run(self, question: str, on_event: EventCallback | None = None) -> ResearchResult:
        emit = self._emit = on_event or (lambda kind, data: None)
        result = self._result = ResearchResult(question=question, report="", model=self.model)
        own_words = user_part(question)
        lang = self.reply_language or detect_language(own_words)
        if self.enhance and self.enhance_kind:
            improved, usage = enhance(self.client, self.model, self.enhance_kind, own_words.strip(),
                                      lang or "the same language as the user's message")
            result.usage.add(usage)
            if improved != own_words.strip():
                emit("enhanced", {"original": own_words.strip(), "text": improved})
                question = question[: len(question) - len(own_words)] + (" " if own_words.startswith(" ") else "") + improved
        language = instruction_for(lang)
        system = self._system() + "\n\nLanguage: " + language
        # Small local models follow the language best when it's also right next to the question.
        content = f"{question}\n\n({language})" if is_local(self.model) else question
        messages: list[dict[str, Any]] = [{"role": "user", "content": content}]
        schemas = self.all_schemas

        def finish(step: int, text: str) -> ResearchResult:
            result.report = text.strip()
            result.extra.setdefault("new_memories", list(self.new_memories))
            emit("done", {"step": step, "usage": result.usage})
            return result

        for step in range(1, self.max_steps + 1):
            # On the last step no tools are offered: the model has to answer.
            last_step = step == self.max_steps
            if last_step and step > 1:
                # Appended to the last user turn (the tool results).
                messages[-1]["content"].append({"type": "text", "text": f"{self.final_nudge} {language}"})
            kwargs: dict[str, Any] = {
                "model": self.model,
                "max_tokens": self.max_tokens,
                "system": system,
                "messages": list(messages),
            }
            if not last_step:
                kwargs["tools"] = schemas
            if caching_enabled() and not is_local(self.model):
                # Automatic caching: reuses tools + system + earlier messages between rounds.
                kwargs["cache_control"] = {"type": "ephemeral"}

            started = time.perf_counter()
            response = self.client.messages.create(**kwargs)
            elapsed = int((time.perf_counter() - started) * 1000)
            result.usage.add(response.usage)

            text_parts = [b.text for b in response.content if b.type == "text"]
            tool_calls = [b for b in response.content if b.type == "tool_use"]
            emit("llm_call", {
                "step": step, "duration_ms": elapsed, "stop_reason": response.stop_reason,
                "input_tokens": int(getattr(response.usage, "input_tokens", 0) or 0),
                "output_tokens": int(getattr(response.usage, "output_tokens", 0) or 0),
                "cache_read": int(getattr(response.usage, "cache_read_input_tokens", 0) or 0),
                "cache_write": int(getattr(response.usage, "cache_creation_input_tokens", 0) or 0),
                "tools": [c.name for c in tool_calls],
            })

            if text_parts and tool_calls:
                emit("thinking", {"step": step, "text": "\n".join(text_parts)})

            if response.stop_reason != "tool_use" or not tool_calls:
                return finish(step, "\n".join(text_parts))

            messages.append({"role": "assistant", "content": response.content})
            tool_results = []
            for call in tool_calls:
                emit("tool_call", {"step": step, "name": call.name, "input": call.input})
                t0 = time.perf_counter()
                output, is_error = self._run_tool(call.name, call.input)
                tool_ms = int((time.perf_counter() - t0) * 1000)
                result.steps.append(
                    {"step": step, "tool": call.name, "input": call.input, "error": is_error,
                     "preview": output[:300], "duration_ms": tool_ms}
                )
                emit("tool_result", {"step": step, "name": call.name, "error": is_error,
                                     "preview": output[:300], "duration_ms": tool_ms})
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": call.id, "content": output,
                     "is_error": is_error}
                )
            messages.append({"role": "user", "content": tool_results})
            if any(c.name in self.terminal_tools for c in tool_calls) and not any(
                r["is_error"] for r, c in zip(tool_results, tool_calls, strict=True) if c.name in self.terminal_tools
            ):
                return finish(step, "\n".join(text_parts))

        return result  # unreachable: the last step offers no tools


class ResearchAgent(ToolAgent):
    """Researches the web and writes a cited report."""

    tool_schemas = TOOL_SCHEMAS
    enhance_kind = "research"
    final_nudge = "You are out of steps. Write the final report now."

    def __init__(
        self,
        client: Any = None,
        model: str = "claude-haiku-5-5",
        max_steps: int = 12,
        max_tokens: int = 4096,
        max_words: int = 800,
        tools: dict[str, Callable[..., str]] | None = None,
        memory: list[str] | None = None,
    ) -> None:
        super().__init__(client, model, max_steps, max_tokens, tools or TOOL_FUNCTIONS, memory=memory)
        self.max_words = max_words

    def system_prompt(self) -> str:
        today = date.today().isoformat()  # user's local date
        return SYSTEM_PROMPT.format(today=today, max_words=self.max_words, language=LANGUAGE_RULE)
