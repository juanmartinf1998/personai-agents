"""Guesses the language of the user's message, so every agent can be told explicitly which one to answer in.

Big models follow "reply in the user's language" on their own; small local models (Ollama) often answer in
English when the prompt and tool results are English. Naming the language fixes that.
"""

from __future__ import annotations

import re


def _words(text: str) -> set[str]:
    return set(text.split())


# Very common words per language (short, distinctive ones). Accents and ¿ ¡ ñ count extra for Spanish.
WORDS: dict[str, set[str]] = {
    "Spanish": _words("que de el la los las en y por para con una un es mi mis me cuanto cuánto cuanta como cómo "
                   "qué cual cuál donde dónde gasté gaste gasto pago tengo hay del al lo se si pero mes año "
                   "quiero dame decime hacé hace sobre este esta esto más mas también tambien busco necesito "
                   "puedo podés cuando cuándo porque gracias hola"),
    "Portuguese": _words("que de o a os as em e por para com uma um é meu minha quanto como qual onde gastei "
                      "tenho não nao mais também obrigado olá você voce"),
    "English": _words("the a an of to in and for with is are my me how what which where when did do does i you "
                   "spend spent much many last month this that please find show give can could"),
    "French": _words("le la les de des du et pour avec une un est mon ma mes combien comment quel où je vous "
                  "dépensé mois merci"),
    "Italian": _words("il lo la gli le di e per con una un è mio mia quanto come quale dove ho speso mese "
                   "grazie"),
    "German": _words("der die das und für mit ein eine ist mein wie viel was welche wo ich habe ausgegeben monat "
                  "danke"),
}


def detect_language(text: str) -> str | None:
    """'Spanish', 'English', … or None when the text is too short or unclear."""
    if not text:
        return None
    lower = text.lower()
    tokens = re.findall(r"[a-záéíóúüñçàèìòùâêîôûãõäöß]+", lower)
    if not tokens:
        return None
    scores = {lang: sum(1 for t in tokens if t in words) for lang, words in WORDS.items()}
    if re.search(r"[¿¡ñ]", lower):
        scores["Spanish"] += 3
    if re.search(r"[ãõ]", lower):
        scores["Portuguese"] += 3
    if re.search(r"[äöß]", lower):
        scores["German"] += 3
    best = max(scores, key=lambda k: scores[k])
    runner_up = max(v for k, v in scores.items() if k != best)
    if scores[best] == 0 or scores[best] == runner_up:
        return None
    return best


def user_part(question: str) -> str:
    """The user's own words: the app may prepend earlier turns as "Question:/Answer:/Current question:"."""
    marker = "Current question:"
    return question.rsplit(marker, 1)[-1] if marker in question else question


SUPPORTED = ["English", "Spanish", "Portuguese", "French", "Italian", "German"]


def instruction_for(lang: str | None) -> str:
    if lang is None:
        return "Reply in the same language as the user's message (English by default)."
    return (f"The user writes in {lang}. Write your entire answer in {lang}, including headings, lists and the "
            f"text of your final recommendation or report, even though these instructions and the data are in "
            f"English. Search queries and SQL can stay in whatever language works best for the tool.")


def language_instruction(question: str) -> str:
    return instruction_for(detect_language(user_part(question)))
