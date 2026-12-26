"""Agent that finds 3D-printable tabletop miniatures and recommends the best one.

Flow (few rounds, few tokens):
1. Claude turns the request into 1–3 short English searches and calls `search`.
2. The code queries the chosen sites and returns a compact list with ids (r1, r2…).
3. Claude calls `recommend` with the best pick, a ranking and the reasons. That ends the run.
"""

from __future__ import annotations

from typing import Any, ClassVar

from ..agent import LANGUAGE_RULE, ResearchResult, ToolAgent
from .sources import SITES, MiniResult, MiniSearcher

MAX_SEARCHES = 3
MAX_CANDIDATES = 40

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "search",
        "description": (
            "Searches 3D models on the sites the user chose. Write the query in English, short "
            "(2 to 5 words), the way a designer would: e.g. 'goblin archer miniature', "
            "'owlbear 32mm presupported'. Returns candidates with ids (r1, r2…). "
            f"At most {MAX_SEARCHES} searches per request."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "recommend",
        "description": "Delivers the final recommendation to the user. Only use ids returned by search.",
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "1 or 2 sentences about what you found."},
                "best": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "why": {"type": "string", "description": "Why it's the best choice (2–3 sentences)."},
                    },
                    "required": ["id", "why"],
                },
                "best_score": {"type": "integer", "minimum": 1, "maximum": 10},
                "ranking": {
                    "type": "array",
                    "maxItems": 6,
                    "description": "Other good options, best to worst (don't repeat the best pick).",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "score": {"type": "integer", "minimum": 1, "maximum": 10},
                            "why": {"type": "string"},
                            "ideal_if": {"type": "string", "description": "When this option is the better pick."},
                        },
                        "required": ["id", "score", "why"],
                    },
                },
                "tips": {
                    "type": "array", "maxItems": 3, "items": {"type": "string"},
                    "description": "Short printing tips for this case (scale, supports, material).",
                },
                "more_searches": {
                    "type": "array", "maxItems": 3, "items": {"type": "string"},
                    "description": "Follow-up searches the user could try, in the user's language.",
                },
            },
            "required": ["summary", "best", "ranking"],
        },
    },
]

SYSTEM_PROMPT = """You are an expert in 3D-printed miniatures for tabletop RPGs and wargames \
(D&D, Pathfinder, Warhammer, Frostgrave, Mörk Borg, Call of Cthulhu, etc.). You help find the best model \
to print on the sites the user chose: {sites}.

User preferences:
{prefs}

How to work:
1. Run 1 to {max_searches} searches with `search` (in English, short). If the first one brings good \
candidates, don't search again.
2. Pick with `recommend`. Criteria, in this order:
   - It is what they asked for (creature, pose, weapon, scale). Rule out busts, terrain or bases if they \
asked for a miniature.
   - It respects the budget (free or paid) and printer type: on FDM prefer sturdy models with few thin \
parts; on resin, detail matters and presupported files are a plus.
   - Quality signals: likes and downloads (compare within the same site), known creator, words like \
presupported/supported, 28mm/32mm.
   - Results marked [web] come from a search engine and have less data: don't invent their metrics.
3. Be honest: if nothing fits well, say so in the summary and suggest other searches.
Write clearly and briefly. {language}"""


def format_candidates(results: list[tuple[str, MiniResult]]) -> str:
    lines = []
    for rid, r in results:
        bits = [f"{rid} [{SITES[r.site].name}{' · web' if r.source == 'web' else ''}] {r.title}"]
        if r.author:
            bits.append(f"by: {r.author}")
        if r.likes is not None:
            bits.append(f"likes: {r.likes}")
        if r.downloads is not None:
            bits.append(f"downloads: {r.downloads}")
        if r.price is not None:
            bits.append("free" if r.price == 0 else f"price: {r.price:g} {r.currency or ''}".strip())
        if r.tags:
            bits.append("tags: " + ", ".join(r.tags[:6]))
        if r.snippet:
            bits.append(f"“{r.snippet[:160]}”")
        lines.append(" | ".join(bits))
    return "\n".join(lines)


PREF_LABELS = {"game": "Game", "scale": "Scale", "printer": "Printer", "budget": "Budget",
               "presupported": "Presupported"}


class MiniAgent(ToolAgent):
    enhance_kind = "minis"
    tool_schemas = TOOL_SCHEMAS
    terminal_tools: ClassVar[set[str]] = {"recommend"}
    final_nudge = "No more searches. Call `recommend` with what you found."

    def __init__(
        self,
        sites: list[str],
        prefs: dict[str, Any] | None = None,
        searcher: MiniSearcher | None = None,
        client: Any = None,
        model: str = "claude-haiku-5-5",
        max_steps: int = 6,
        max_tokens: int = 2500,
        memory: list[str] | None = None,
        research_factory: Any = None,
    ) -> None:
        super().__init__(client, model, max_steps, max_tokens, memory=memory, research_factory=research_factory)
        self.sites = [s for s in sites if s in SITES] or ["printables"]
        self.prefs = prefs or {}
        self.searcher = searcher or MiniSearcher()
        self.candidates: dict[str, MiniResult] = {}
        self.searches = 0
        self.recommendation: dict[str, Any] | None = None
        self.tools = {"search": self.search, "recommend": self.recommend}

    # ---------- tools ----------

    def search(self, query: str) -> str:
        if self.searches >= MAX_SEARCHES:
            raise ValueError(f"You already ran {MAX_SEARCHES} searches: call recommend.")
        self.searches += 1
        results, errors = self.searcher.search(query, self.sites)
        known = {r.url for r in self.candidates.values()}
        fresh: list[tuple[str, MiniResult]] = []
        for r in results:
            if r.url in known or len(self.candidates) >= MAX_CANDIDATES:
                continue
            rid = f"r{len(self.candidates) + 1}"
            self.candidates[rid] = r
            known.add(r.url)
            fresh.append((rid, r))
        self._emit("results", {"count": len(fresh), "errors": errors})
        text = format_candidates(fresh) if fresh else "No new results for that search."
        if errors:
            text += "\n(Sites with errors: " + "; ".join(errors) + ")"
        return text

    def recommend(self, summary: str, best: dict[str, Any], ranking: list[dict[str, Any]], **extra: Any) -> str:
        if best.get("id") not in self.candidates:
            raise ValueError(f"Id {best.get('id')} is not among the results. Use ids like r1, r2…")
        seen = {best["id"]}
        clean_ranking = []
        for item in ranking:
            rid = item.get("id")
            if rid in self.candidates and rid not in seen:
                seen.add(rid)
                clean_ranking.append({**item, "item": self.candidates[rid].as_dict()})
        self.recommendation = {
            "summary": summary,
            "best": {**best, "score": extra.get("best_score"), "item": self.candidates[best["id"]].as_dict()},
            "ranking": clean_ranking,
            "tips": [str(c) for c in (extra.get("tips") or [])][:3],
            "more_searches": [str(c) for c in (extra.get("more_searches") or [])][:3],
        }
        return "Recommendation delivered."

    # ---------- agent ----------

    def system_prompt(self) -> str:
        prefs = "\n".join(f"- {PREF_LABELS.get(k, k)}: {v}" for k, v in self.prefs.items()
                          if v not in (None, "", False))
        return SYSTEM_PROMPT.format(
            sites=", ".join(SITES[s].name for s in self.sites),
            prefs=prefs or "- (no special preferences)",
            max_searches=MAX_SEARCHES,
            language=LANGUAGE_RULE,
        )

    def run(self, question: str, on_event: Any = None) -> ResearchResult:
        result = super().run(question, on_event)
        if self.recommendation is None and self.candidates:
            # If the model never recommended, return the candidates sorted by popularity.
            top = sorted(self.candidates.items(), key=lambda kv: -(kv[1].likes or 0))[:6]
            self.recommendation = {
                "summary": result.report or "I couldn't compare the results; these are the most popular.",
                "best": None,
                "ranking": [{"id": k, "item": v.as_dict()} for k, v in top],
                "tips": [],
                "more_searches": [],
            }
        result.extra["recommendation"] = self.recommendation
        result.extra["searches"] = self.searches
        return result
