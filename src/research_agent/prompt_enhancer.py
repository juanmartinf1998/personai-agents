"""Prompt enhancer: rewrites the user's question into a clearer request before the agent starts.

Short questions like "dragon" or "how much did I spend" leave the agent guessing. One quick call with an
agent-specific template turns them into a precise request (period, format, scale, scope…) without changing
what the user asked for, and always in the language the answer must be in. Small local models benefit most.
"""

from __future__ import annotations

from typing import Any

from .llm import Usage

# What a good request looks like for each agent: the rewrite fills in what's missing, when it's reasonable.
TEMPLATES: dict[str, str] = {
    "research": (
        "a web research request. A good one states the exact topic, what to compare or explain, the scope "
        "(country, time period, audience) when it matters, and the expected output (short report, pros and cons, "
        "list of options with sources)."
    ),
    "finance": (
        "a question about the user's own bank transactions (already loaded in a database). A good one names the "
        "period (if none is given: the latest month with data), the metric (total spent, by category, by month, "
        "top merchants, average), whether expenses or income, and asks for a chart when it compares or shows a "
        "trend. Never invent amounts or merchants."
    ),
    "minis": (
        "a search for 3D-printable tabletop miniatures. A good one names the creature or character, the game "
        "system if known (D&D, Warhammer, Pathfinder…), the role (boss, minion, hero), size/scale (28-32 mm "
        "heroic scale by default), pose or style, and whether supported/presupported or free models are preferred."
    ),
    "docs": (
        "a question about the user's uploaded documents. A good one says exactly what to find (amount, date, "
        "clause, condition, steps), in which document if the user named one, and asks to quote the relevant part "
        "with its page."
    ),
}

SYSTEM = """You improve requests before they are sent to an AI agent. The request is {template}

Rewrite the user's message so the agent gets a better result:
- Keep the user's intent, every name, number, date and constraint. Don't add facts you don't know.
- Make it specific and unambiguous; add only reasonable defaults the user would expect.
- One to three sentences. No greetings, no explanations, no quotes around it.
- Write it in {language}.
- Don't answer the request. Output only the rewritten request."""

MIN_CHARS, MAX_CHARS = 3, 400


def should_enhance(question: str) -> bool:
    q = question.strip()
    return MIN_CHARS <= len(q) <= MAX_CHARS


def enhance(client: Any, model: str, kind: str, question: str, language: str) -> tuple[str, Usage]:
    """(improved question, usage). Returns the original question if anything goes wrong."""
    usage = Usage()
    template = TEMPLATES.get(kind)
    if not template or not should_enhance(question):
        return question, usage
    try:
        resp = client.messages.create(
            model=model, max_tokens=300,
            system=SYSTEM.format(template=template, language=language),
            messages=[{"role": "user", "content": question}],
        )
        usage.add(resp.usage)
        text = " ".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip().strip('"“”')
    except Exception:  # the original question still works
        return question, usage
    # Guard rails: an empty, runaway or answer-like rewrite is ignored.
    if not text or len(text) > 900 or len(text) < len(question.strip()) * 0.5:
        return question, usage
    return text, usage
