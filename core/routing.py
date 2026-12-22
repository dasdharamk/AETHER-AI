"""Route only known intents to commands and keep conversation text-only."""

import re

from core.intent import recognize_intent

COMMAND_LIKE = {
    "en": r"(?i)(?:^|[.!?;]\s*)(?:please\s+)?(?:stop|exit|quit|close|shut down|delete|restart|run|open)\b",
    "ne": r"(?:बन्द|रोक|मेटा|खोल)(?:\s|।|$)",
    "ja": r"(?:終了|停止|削除|再起動|閉じて|開いて)",
}


def route(text: str, language: str) -> str:
    intent = recognize_intent(text, language)
    if intent != "unknown":
        return intent
    if text.startswith("/") or re.search(COMMAND_LIKE[language], text):
        return "unknown"
    clauses = [clause.strip() for clause in re.split(r"[.!?。！？।॥…;；\n]+", text) if clause.strip()]
    if len(clauses) > 1 and any(
        recognize_intent(clause, language) in {"time", "date", "exit"} for clause in clauses
    ):
        return "unknown"
    return "chat"
