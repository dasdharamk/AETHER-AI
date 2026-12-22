"""Small, local SQLite store for explicitly approved personal memories."""

import re
import sqlite3
import unicodedata
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

DATABASE = Path(__file__).resolve().parent / "data" / "memories.sqlite3"
CATEGORIES = ("fact", "preference", "goal", "project")
MAX_MEMORY_CHARS = 240
PAGE_SIZE = 20
_JAPANESE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]+")
_COMMON = {
    "a", "an", "the", "my", "i", "me", "is", "am", "are", "do", "you", "to", "in", "on",
    "for", "and", "what", "which", "did", "about", "tell", "of", "can", "please", "have",
    "म", "मेरो", "मलाई", "के", "छ", "हो", "र", "को", "बारे", "गर्न", "मा",
    "です", "ます", "は何", "何で", "すか", "して", "さい", "かを", "こと", "には", "とは",
}
_SENSITIVE = re.compile(
    r"\b(?:pass\s*word|passwd|passphrase|passcode|api[\s_-]*key|"
    r"(?:access|auth|refresh)[\s_-]*token|secret[\s_-]*key|private[\s_-]*key|"
    r"recovery[\s_-]*(?:code|phrase)|seed[\s_-]*phrase|credit[\s_-]*card|"
    r"card[\s_-]*number|cvv|ssn|pin|otp|bank[\s_-]*account|social[\s_-]*security)\b"
    r"|パスワード|暗証番号|認証コード|秘密鍵|クレジットカード|マイナンバー"
    r"|पासवर्ड|गोप्य\s*कुञ्जी|गोप्य\s*कोड|बैंक\s*खाता|नागरिकता\s*नम्बर"
    r"|\b(?:sk-[\w-]{12,}|ghp_[\w]{12,}|gho_[\w]{12,}|AIza[\w-]{20,}|AKIA[A-Z0-9]{16})\b"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Memory:
    id: int
    category: str
    text: str


def validate_memory(category: str, text: str) -> str:
    text = text.strip()
    if category not in CATEGORIES or not 1 <= len(text) <= MAX_MEMORY_CHARS:
        raise ValueError(f"Choose a supported category and enter 1–{MAX_MEMORY_CHARS} characters.")
    if _SENSITIVE.search(unicodedata.normalize("NFKC", text)):
        raise ValueError("This looks like sensitive information and was not saved.")
    return text


def _terms(text: str) -> set[str]:
    text = unicodedata.normalize("NFKC", text).casefold()
    japanese = {
        run[index:index + 2]
        for run in _JAPANESE.findall(text)
        for index in range(len(run) - 1)
    }
    words = "".join(
        char if unicodedata.category(char)[0] in "LMN" else " " for char in _JAPANESE.sub(" ", text)
    ).split()
    return ({word for word in words if len(word) > 1} | japanese) - _COMMON


class MemoryStore:
    def __init__(self, path: Path = DATABASE):
        self.path = path

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            yield db

    def remember(self, category: str, text: str) -> int:
        text = validate_memory(category, text)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS memories ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL, text TEXT NOT NULL)"
            )
            return db.execute(
                "INSERT INTO memories (category, text) VALUES (?, ?)", (category, text)
            ).lastrowid

    def get(self, memory_id: int) -> Memory | None:
        if not self.path.is_file():
            return None
        with self._connect() as db:
            row = db.execute(
                "SELECT id, category, text FROM memories WHERE id = ?", (memory_id,)
            ).fetchone()
        return Memory(*row) if row else None

    def list_page(self, page: int = 1) -> list[Memory]:
        if not self.path.is_file():
            return []
        with self._connect() as db:
            return [
                Memory(*row) for row in db.execute(
                    "SELECT id, category, text FROM memories ORDER BY id DESC LIMIT ? OFFSET ?",
                    (PAGE_SIZE, (page - 1) * PAGE_SIZE),
                )
            ]

    def search(self, query: str, limit: int = 10) -> list[Memory]:
        terms = _terms(query)
        if not terms or not self.path.is_file():
            return []
        with self._connect() as db:
            db.create_function(
                "overlap", 2, lambda category, text: len(terms & _terms(f"{category} {text}")),
                deterministic=True,
            )
            return [
                Memory(*row) for row in db.execute(
                    "SELECT id, category, text FROM memories "
                    "WHERE overlap(category, text) > 0 "
                    "ORDER BY overlap(category, text) DESC, id DESC LIMIT ?",
                    (limit,),
                )
            ]

    def forget(self, memory_id: int) -> bool:
        if not self.path.is_file():
            return False
        with self._connect() as db:
            db.execute("PRAGMA secure_delete = ON")
            return db.execute("DELETE FROM memories WHERE id = ?", (memory_id,)).rowcount == 1
