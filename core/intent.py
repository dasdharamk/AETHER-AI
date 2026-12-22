"""Match supported command variants locally, with no network or model calls."""

import re
import unicodedata

PATTERNS = {
    "en": {
        "greeting": r"hello|hi|hey|good (?:morning|afternoon|evening)",
        "time": (
            r"(?:(?:tell me )?what(?: s| is)? (?:the )?(?:(?:current|local) )?time"
            r"(?: is it| it is| is)?|(?:the )?(?:(?:current|local) )?time"
            r"|(?:tell|give|show) me (?:the )?(?:(?:current|local) )?time"
            r"|do you (?:know|have) (?:the )?time)(?: right now| now)?"
        ),
        "date": (
            r"(?:what(?: s| is)? (?:the |today s )?(?:current )?date(?: is it| it is)?"
            r"|(?:tell|give|show) me (?:the |today s )?(?:current )?date"
            r"|(?:the |today s )?(?:current )?date)(?: today)?"
            r"|what (?:day|date) (?:is )?(?:it )?today|what is today s date"
        ),
        "identity": r"who (?:are )?you|who you are|what(?: s| is)? your name|your name|tell me your name|identify yourself",
        "exit": r"stop|exit|quit|goodbye|bye|(?:stop|exit|quit|close) (?:aether|the app|the assistant)|shut down aether",
    },
    "ne": {
        "greeting": (
            r"(?:नमस्ते|नमस्कार|शुभ प्रभात|शुभ सन्ध्या)(?: तपाई[ंँ]लाई कस्तो छ)?"
            r"|तपाई[ंँ]लाई कस्तो छ"
        ),
        "time": (
            r"समय|(?:अहिले )?(?:समय )?कति (?:बज्यो|बजेको छ|भयो)"
            r"|(?:अहिलेको )?समय (?:के हो|बताऊ|बताउनुस्|बताउनुहोस्|भन|भन्नुहोस्)"
            r"|(?:अहिले )?कति बज्यो (?:बताऊ|बताउनुहोस्|भन|भन्नुहोस्)"
        ),
        "date": (
            r"मिति|(?:आज|आजको) (?:मिति (?:के (?:हो|छ)|भन|भन्नुहोस्|बताउनुहोस्)|कति गते (?:हो|भयो))"
            r"|आज के गते हो|मिति (?:बताऊ|बताउनुहोस्|के हो)"
        ),
        "identity": r"(?:तिमी|तपाईं|तपाईँ) को (?:हौ|हो|हुनुहुन्छ)|(?:तिम्रो|तपाईंको|तपाईँको) नाम (?:के (?:हो|छ)|भन|भन्नुहोस्)",
        "exit": r"(?:एथर |एदर )?(?:बन्द(?: गर| गर्नुहोस्)?|रोक|रोक्नुहोस्)|बिदा|फेरि भेटौँला",
    },
    "ja": {
        "greeting": r"こんにちは|こんばんは|おはよう(?:ございます)?",
        "time": (
            r"時間|現在(?:の時刻|時刻)|(?:今(?:は)?|現在(?:は)?|今日は)?何時(?:です(?:か)?)?"
            r"|(?:今の時間|現在の時刻|時刻|時間)(?:を)?教えて|今(?:は)?何時か教えて(?:くれる)?"
        ),
        "date": (
            r"(?:今日の)?日付(?:は)?(?:何ですか)?"
            r"|(?:(?:今日(?:は)?|今(?:は)?)(?:何月)?何日|何月何日)(?:です(?:か)?)?"
            r"|(?:今日の)?日付(?:を)?教えて"
        ),
        "identity": r"あなたは誰(?:です(?:か)?)?|誰ですか|(?:あなたの)?(?:お)?名前(?:は何(?:ですか)?|は|を教えて)?",
        "exit": r"(?:エーテル(?:を)?)?(?:停止|終了)(?:して)?|止めて|さようなら|アプリ(?:を)?閉じて",
    },
}
LANGUAGES = frozenset(PATTERNS)
AFFIRMATIVE = {
    "en": {"y", "yes"},
    "ne": {"y", "yes", "हो", "हुन्छ"},
    "ja": {"y", "yes", "はい"},
}


def typed_language(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    if re.search(r"[\u0900-\u097f]", text):
        return "ne"
    if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", text):
        return "ja"
    return "en"


def _normalize(text: str, language: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = "".join(" " if unicodedata.category(char).startswith("P") else char for char in text)
    return ("" if language == "ja" else " ").join(text.split())


def _match_command(command: str, language: str) -> str:
    if language == "en":
        command = re.sub(r"^(?:(?:hey |hi |hello )?aether |please |(?:could|can|would) you )+", "", command)
        command = re.sub(r"(?: please| aether)+$", "", command)
    elif language == "ne":
        command = re.sub(r"^(?:(?:कृपया|एथर|एदर) )+", "", command)
        command = re.sub(r"(?: कृपया| एथर| एदर)+$", "", command)
    elif language == "ja":
        command = re.sub(r"^(?:エーテル|お願いします)+", "", command)
        command = re.sub(r"(?:ください|お願いします|エーテル)+$", "", command)

    for intent, pattern in PATTERNS.get(language, {}).items():
        if re.fullmatch(pattern, command):
            return intent
    return "unknown"


def recognize_intent(text: str, language: str) -> str:
    """Recognize one command, allowing repetitions of the same intent."""
    text = unicodedata.normalize("NFKC", text)
    clauses = [
        command
        for clause in re.split(r"[.!?。！？।॥…;；\n]+", text)
        if (command := _normalize(clause, language))
    ]
    intents = set()
    for command in clauses:
        intent = _match_command(command, language)
        if intent == "unknown":
            # Whisper sometimes runs identical phrases together without a boundary.
            repeat = r"(.+?)(?:\1)+" if language == "ja" else r"(.+?)(?: \1)+"
            match = re.fullmatch(repeat, command)
            if match:
                intent = _match_command(match[1], language)
        intents.add(intent)
    return intents.pop() if len(intents) == 1 else "unknown"


def confirms_exit(text: str, language: str) -> bool:
    return _normalize(text, language) in AFFIRMATIVE[language]
