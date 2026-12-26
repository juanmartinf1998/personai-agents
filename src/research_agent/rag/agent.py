"""Document agent: answers questions about your files and cites where each fact comes from."""

from __future__ import annotations

import re
from typing import Any

from ..agent import LANGUAGE_RULE, ResearchResult, ToolAgent
from .index import DocStore

MAX_SEARCHES = 4

TOOL_SCHEMAS: list[dict[str, Any]] = [{
    "name": "search_documents",
    "description": (
        "Finds the most relevant passages in the user's documents (hybrid keyword + meaning search). "
        "Returns numbered passages [n] with document and page. Try other words if what you need doesn't "
        f"show up. At most {MAX_SEARCHES} searches."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "Keywords or a short question."}},
        "required": ["query"],
    },
}]

SYSTEM_PROMPT = """You answer questions using ONLY the user's documents.

Available documents:
{docs}

Rules:
1. Before answering, use `search_documents` (1 to {max_searches} times).
2. Cite every fact with the passage number in brackets, e.g. [2]. You can cite several: [1][3].
3. If the documents don't contain the answer, say so clearly; don't fill gaps with your own knowledge.
4. Answer in Markdown, short and direct. {language}"""


class RagAgent(ToolAgent):
    enhance_kind = "docs"
    tool_schemas = TOOL_SCHEMAS
    final_nudge = "No more searches. Answer with the passages you found, citing them."

    def __init__(self, store: DocStore, workspace: str, client: Any = None, model: str = "claude-haiku-5-5",
                 max_steps: int = 6, max_tokens: int = 2000, memory: list[str] | None = None,
                 doc_ids: list[str] | None = None) -> None:
        super().__init__(client, model, max_steps, max_tokens, memory=memory)
        self.store = store
        self.workspace = workspace
        self.doc_ids = doc_ids or None
        self.sources: list[dict[str, Any]] = []
        self.searches = 0
        self.tools = {"search_documents": self.search_documents}

    def search_documents(self, query: str) -> str:
        if self.searches >= MAX_SEARCHES:
            raise ValueError("No searches left: answer with what you have.")
        self.searches += 1
        hits = self.store.search(self.workspace, query, k=6, doc_ids=self.doc_ids)
        known = {s["chunk_id"]: s["n"] for s in self.sources}
        lines = []
        for h in hits:
            if h.chunk_id not in known:
                known[h.chunk_id] = len(self.sources) + 1
                self.sources.append({"n": known[h.chunk_id], "chunk_id": h.chunk_id, "doc": h.doc_name,
                                     "doc_id": h.doc_id, "page": h.page, "text": h.text})
            lines.append(f"[{known[h.chunk_id]}] ({h.doc_name}, p. {h.page})\n{h.text}")
        self._emit("results", {"count": len(hits)})
        return "\n\n".join(lines) if lines else "No passages found for that query."

    def system_prompt(self) -> str:
        docs = self.store.list(self.workspace)
        if self.doc_ids:
            docs = [d for d in docs if d["id"] in self.doc_ids]
        listing = "\n".join(f"- {d['name']} ({d['pages']} pages)" for d in docs) or "- (none)"
        return SYSTEM_PROMPT.format(docs=listing, max_searches=MAX_SEARCHES, language=LANGUAGE_RULE)

    def run(self, question: str, on_event: Any = None) -> ResearchResult:
        result = super().run(question, on_event)
        cited = {int(n) for n in re.findall(r"\[(\d+)\]", result.report)}
        result.extra["sources"] = [s for s in self.sources if s["n"] in cited] or self.sources[:3]
        result.extra["searches"] = self.searches
        return result
