"""Transaction categorization: keyword rules first (free), then Claude for the rest."""

from __future__ import annotations

import re
from typing import Any

from .parsing import normalize_text

CATEGORIES = [
    "Groceries",
    "Dining & delivery",
    "Transportation",
    "Utilities",
    "Housing",
    "Health",
    "Education",
    "Entertainment",
    "Subscriptions",
    "Shopping",
    "Travel",
    "Taxes & fees",
    "Transfers",
    "Income",
    "Other",
]

# Common merchants in the US and Argentina (the parser handles both kinds of statements).
RULES: list[tuple[str, str]] = [
    (r"payroll|salary|direct dep|paycheck|sueldo|haberes|honorarios|aguinaldo", "Income"),
    ((r"netflix|spotify|disney|hulu|hbo|max\.com|youtube premium|prime video|icloud|google one|chatgpt|"
      r"claude\.ai|paramount|apple\.com/bill"), "Subscriptions"),
    ((r"doordash|uber ?eats|grubhub|pedidos ?ya|rappi|mcdonald|burger|starbucks|chipotle|cafe|coffee|"
      r"restaurant|pizza|pizzeria|parrilla|heladeria|diner|\bbar\b|delivery"), "Dining & delivery"),
    ((r"walmart|costco|kroger|safeway|whole foods|trader joe|aldi|publix|grocery|supermarket|"
      r"coto|carrefour|jumbo|\bdia\b|\bvea\b|changomas|supermercado|verduleria|carniceria|almacen|fiambreria|dietetica"), "Groceries"),
    (r"\buber\b|lyft|cabify|shell|chevron|exxon|\bbp\b|ypf|axion|parking|toll|metro|transit|\bsube\b|gas station",
     "Transportation"),
    ((r"comcast|xfinity|verizon|at&t|t-mobile|spectrum|electric|power|water|pg&e|con ed|internet|"
      r"edenor|edesur|edemsa|metrogas|ecogas|naturgy|aysa|absa|telecom|claro|movistar|fibertel|telecentro"), "Utilities"),
    (r"\brent\b|mortgage|hoa|landlord|property mgmt|alquiler|expensas|inmobiliaria", "Housing"),
    (r"pharmacy|cvs|walgreens|rite aid|health|blue shield|clinic|hospital|dental|doctor|medical|farmacia|farmacity|osde|swiss medical|galeno|prepaga",
     "Health"),
    (r"university|college|school|tuition|course|udemy|coursera|bookstore|universidad|curso", "Education"),
    (r"cinema|movie|amc|regal|theater|steam|playstation|xbox|nintendo|ticketmaster|concert|cine",
     "Entertainment"),
    (r"amazon|target|ebay|etsy|best buy|ikea|home depot|lowe'?s|mercado ?libre|shop|store", "Shopping"),
    (r"airline|delta|united|american air|southwest|airbnb|hotel|booking\.com|expedia|aerolineas|despegar|flybondi", "Travel"),
    (r"\btax\b|irs|fee|interest charge|service charge|overdraft|maintenance fee|impuesto|comision|arca|afip|monotributo|ingresos brutos",
     "Taxes & fees"),
    (r"transfer|zelle|venmo|paypal|wire|transferencia|cvu|cbu", "Transfers"),
]
_COMPILED = [(re.compile(p), c) for p, c in RULES]


def categorize_by_rules(description: str, amount: float) -> str | None:
    text = normalize_text(description)
    for pattern, category in _COMPILED:
        if pattern.search(text):
            if category == "Income" and amount < 0:
                continue
            return category
    return None


CATEGORIZE_TOOL = {
    "name": "assign_categories",
    "description": "Assigns a category to each transaction.",
    "input_schema": {
        "type": "object",
        "properties": {
            "assignments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "category": {"type": "string", "enum": CATEGORIES},
                    },
                    "required": ["id", "category"],
                },
            }
        },
        "required": ["assignments"],
    },
}

BATCH_SIZE = 120


def categorize(
    transactions: list[dict[str, Any]], client: Any = None, model: str = "claude-haiku-5-5"
) -> dict[str, int]:
    """Fills `category` in each transaction (in place). Returns the tokens used."""
    usage = {"input_tokens": 0, "output_tokens": 0}
    pending: dict[tuple[str, bool], list[dict[str, Any]]] = {}
    for t in transactions:
        if t.get("category") in CATEGORIES:
            continue
        cat = categorize_by_rules(t["description"], t["amount"])
        if cat:
            t["category"] = cat
        else:
            pending.setdefault((t["description"], t["amount"] > 0), []).append(t)

    keys = list(pending)
    if client is not None:
        for start in range(0, len(keys), BATCH_SIZE):
            batch = keys[start:start + BATCH_SIZE]
            listing = "\n".join(
                f"{i}. {desc} ({'income' if positive else 'expense'})" for i, (desc, positive) in enumerate(batch)
            )
            try:
                response = client.messages.create(
                    model=model,
                    max_tokens=4000,
                    tools=[CATEGORIZE_TOOL],
                    tool_choice={"type": "tool", "name": "assign_categories"},
                    messages=[{
                        "role": "user",
                        "content": "Categorize these bank transactions. If unsure, use “Other”.\n\n" + listing,
                    }],
                )
            except Exception:  # without AI categories we fall back to “Other”
                break
            usage["input_tokens"] += response.usage.input_tokens
            usage["output_tokens"] += response.usage.output_tokens
            block = next((b for b in response.content if b.type == "tool_use"), None)
            for item in (block.input.get("assignments", []) if block else []):
                idx, cat = item.get("id"), item.get("category")
                if isinstance(idx, int) and 0 <= idx < len(batch) and cat in CATEGORIES:
                    for t in pending[batch[idx]]:
                        t["category"] = cat

    for t in transactions:
        if t.get("category") not in CATEGORIES:
            t["category"] = "Income" if t["amount"] > 0 else "Other"
    return usage
