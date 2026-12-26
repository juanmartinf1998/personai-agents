"""Which currency a statement is in.

Looks for explicit signals first (ISO codes, symbols like US$ or €, "pesos argentinos"), then for local hints
in the descriptions (Argentine or US merchants and services). Returns None when it can't tell, so the app
asks the user / keeps their choice instead of guessing.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# code -> (name, symbol, locale used to format amounts)
CURRENCIES: dict[str, tuple[str, str, str]] = {
    "ARS": ("Argentine peso", "$", "es-AR"),
    "USD": ("US dollar", "$", "en-US"),
    "EUR": ("Euro", "€", "es-ES"),
    "BRL": ("Brazilian real", "R$", "pt-BR"),
    "MXN": ("Mexican peso", "$", "es-MX"),
    "CLP": ("Chilean peso", "$", "es-CL"),
    "COP": ("Colombian peso", "$", "es-CO"),
    "UYU": ("Uruguayan peso", "$", "es-UY"),
    "PEN": ("Peruvian sol", "S/", "es-PE"),
    "GBP": ("British pound", "£", "en-GB"),
}

EXPLICIT: list[tuple[str, str]] = [
    (r"\bARS\b|pesos? argentinos?|\$\s?arg\b", "ARS"),
    (r"\bUSD\b|\bUS\$|\bU\$S\b|d[oó]lar(es)? estadounidenses?|\bdollars?\b", "USD"),
    (r"\bEUR\b|€|\beuros?\b", "EUR"),
    (r"\bBRL\b|\bR\$|\breais\b", "BRL"),
    (r"\bMXN\b|pesos? mexicanos?", "MXN"),
    (r"\bCLP\b|pesos? chilenos?", "CLP"),
    (r"\bCOP\b|pesos? colombianos?", "COP"),
    (r"\bUYU\b|pesos? uruguayos?", "UYU"),
    (r"\bPEN\b|\bS/\s?\d|soles\b", "PEN"),
    (r"\bGBP\b|£", "GBP"),
]

# Local hints in descriptions: services, taxes and big chains that only exist in one country.
HINTS: dict[str, str] = {
    "ARS": (r"\bcbu\b|\bcvu\b|\bafip\b|\barca\b|monotributo|ingresos brutos|ley 25413|mercado ?pago|\bsube\b|edenor|"
            r"edesur|metrogas|aysa|\bypf\b|\bcoto\b|changomas|farmacity|pedidos ?ya|rapipago|pago ?facil|\bcaba\b|"
            r"expensas|aguinaldo|haberes"),
    "USD": (r"zelle|venmo|walmart|costco|doordash|grubhub|trader joe|whole foods|walgreens|\bcvs\b|comcast|"
            r"xfinity|verizon|t-mobile|payroll|direct dep|\birs\b|chase|wells fargo|bank of america"),
    "MXN": r"\boxxo\b|\bspei\b|\bsat\b.*mex|telmex|\bcfe\b|liverpool",
    "BRL": r"\bpix\b|boleto|nubank|ita[uú]",
    "EUR": r"\bsepa\b|\biban\b",
}


def detect_currency(texts: Iterable[str]) -> tuple[str | None, str]:
    """(code, reason). `texts`: file name, title rows, column names and descriptions."""
    blob = "\n".join(t for t in texts if t)[:200_000]
    counts: dict[str, int] = {}
    for pattern, code in EXPLICIT:
        n = len(re.findall(pattern, blob, flags=re.IGNORECASE))
        if n:
            counts[code] = counts.get(code, 0) + n
    if counts:
        code = max(counts, key=lambda c: counts[c])
        return code, f"the file mentions {code}"
    lower = blob.lower()
    scores = {code: len(re.findall(p, lower)) for code, p in HINTS.items()}
    code = max(scores, key=lambda c: scores[c])
    if scores[code] >= 2 and scores[code] >= 2 * max([s for c, s in scores.items() if c != code] or [0]):
        return code, f"{CURRENCIES[code][0]} merchants and services in the descriptions"
    return None, "couldn't tell from the file"


def describe(code: str) -> str:
    """E.g. "ARS (Argentine peso, symbol $; write amounts like $ 65.000,50)"."""
    name, symbol, locale = CURRENCIES.get(code, (code, code, "en-US"))
    sample = _format(65000.5, symbol, locale)
    return f"{code} ({name}, symbol {symbol}; write amounts like {sample})"


def _format(value: float, symbol: str, locale: str) -> str:
    text = f"{value:,.2f}"
    if not locale.startswith("en"):
        text = text.replace(",", "X").replace(".", ",").replace("X", ".")
        return f"{symbol} {text}"
    return f"{symbol}{text}"
