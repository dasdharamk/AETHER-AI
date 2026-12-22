"""Format replies for recognized intents."""

from datetime import datetime

REPLIES = {
    "en": {
        "greeting": "Hello! I am AETHER.",
        "time": "It is {now:%H:%M}.",
        "date": "Today is {now:%B} {now.day}, {now.year}.",
        "identity": "I am AETHER, your personal AI assistant.",
        "exit": "Goodbye!",
        "unknown": "Try saying hello, asking for the time, date, or my name, or saying stop.",
    },
    "ne": {
        "greeting": "नमस्ते! मलाई राम्रो छ, धन्यवाद। तपाईंलाई कस्तो छ?",
        "time": "अहिलेको स्थानीय समय {now:%H:%M} हो।",
        "date": "आजको मिति {now.year} साल {now.month} महिना {now.day} गते हो।",
        "identity": "म एथर हुँ, तपाईंको व्यक्तिगत एआई सहायक।",
        "exit": "फेरि भेटौँला!",
        "unknown": "नमस्ते भन्नुहोस्, समय, मिति वा मेरो नाम सोध्नुहोस्, वा बन्द गर्न भन्नुहोस्।",
    },
    "ja": {
        "greeting": "こんにちは。エーテルです。",
        "time": "現在の時刻は{now.hour}時{now.minute}分です。",
        "date": "今日は{now.year}年{now.month}月{now.day}日です。",
        "identity": "あなたのパーソナルAIアシスタント、エーテルです。",
        "exit": "さようなら。",
        "unknown": "あいさつ、時刻、日付、名前、終了のいずれかを試してください。",
    },
}

EXIT_CONFIRMATION = {
    "en": ("Exit AETHER? Type yes to confirm: ", "Exit cancelled."),
    "ne": ("एथर बन्द गर्ने हो? पुष्टि गर्न ‘हो’ लेख्नुहोस्: ", "बन्द गर्ने अनुरोध रद्द भयो।"),
    "ja": ("エーテルを終了しますか？確認するには「はい」と入力してください: ", "終了をキャンセルしました。"),
}

CHAT_STATUS = {
    "en": (
        "Conversation unavailable: {reason}. Built-in commands still work.",
        "Conversation history cleared.",
        "Send this message and recent cloud chat context to the configured provider? [y/N] ",
    ),
    "ne": (
        "कुराकानी उपलब्ध छैन: {reason}। अन्य आदेशहरू चल्छन्।",
        "कुराकानीको इतिहास हटाइयो।",
        "यो सन्देश र हालैको क्लाउड कुराकानी सेवा प्रदायकलाई पठाउने? [हो/होइन] ",
    ),
    "ja": (
        "会話を利用できません（{reason}）。組み込みコマンドは引き続き使えます。",
        "会話履歴を消去しました。",
        "このメッセージと最近のクラウド会話の履歴をプロバイダーに送信しますか？［はい／いいえ］ ",
    ),
}

CHAT_ERRORS = {
    "server_unavailable": ("local Ollama is not reachable", "स्थानीय Ollama मा जडान भएन", "ローカルのOllamaに接続できません"),
    "model_missing": ("the local model is missing", "स्थानीय मोडेल छैन", "ローカルモデルがありません"),
    "timeout": ("the provider timed out", "सेवा प्रदायकले समयमा जवाफ दिएन", "応答がタイムアウトしました"),
    "message_too_long": ("the message exceeds 600 characters", "सन्देश ६०० वर्णभन्दा लामो छ", "メッセージが600文字を超えています"),
    "cloud_disabled": ("no cloud AI provider is configured", "क्लाउड एआई सेवा सेट गरिएको छैन", "クラウドAIプロバイダーが未設定です"),
    "other": ("the provider could not deliver a reply", "सेवा प्रदायकले जवाफ दिन सकेन", "プロバイダーから応答を取得できませんでした"),
}


def chat_error(reason: str, language: str) -> str:
    translations = CHAT_ERRORS.get(reason, CHAT_ERRORS["other"])
    localized = translations[("en", "ne", "ja").index(language)]
    return CHAT_STATUS[language][0].format(reason=localized)


def reply_for(intent: str, language: str) -> str:
    if intent in {"time", "date"}:
        return REPLIES[language][intent].format(now=datetime.now().astimezone())
    return REPLIES[language][intent]
