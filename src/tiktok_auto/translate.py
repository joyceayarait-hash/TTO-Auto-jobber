from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Protocol

_SCHEMA = """
CREATE TABLE IF NOT EXISTS translations (
    text_hash    TEXT PRIMARY KEY,
    source_lang  TEXT NOT NULL,
    target_lang  TEXT NOT NULL,
    text         TEXT NOT NULL,
    translation  TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
"""


class Translator(Protocol):
    def translate(self, text: str) -> str: ...


def _hash_key(text: str, source_lang: str, target_lang: str) -> str:
    payload = f"{source_lang}:{target_lang}:{text}".encode()
    return hashlib.sha256(payload).hexdigest()


@contextmanager
def _connect(cache_path: Path):
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cache_path))
    try:
        conn.executescript(_SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def lookup(
    cache_path: Path, text: str, source_lang: str, target_lang: str
) -> str | None:
    key = _hash_key(text, source_lang, target_lang)
    with _connect(cache_path) as conn:
        row = conn.execute(
            "SELECT translation FROM translations WHERE text_hash = ?", (key,)
        ).fetchone()
    return row[0] if row else None


def store(
    cache_path: Path,
    text: str,
    source_lang: str,
    target_lang: str,
    translation: str,
) -> None:
    key = _hash_key(text, source_lang, target_lang)
    with _connect(cache_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO translations VALUES (?, ?, ?, ?, ?, ?)",
            (
                key,
                source_lang,
                target_lang,
                text,
                translation,
                datetime.now().isoformat(),
            ),
        )


def _default_translator(source_lang: str, target_lang: str) -> Translator:
    from deep_translator import GoogleTranslator

    return GoogleTranslator(source=source_lang, target=target_lang)


def translate(
    text: str,
    cache_path: Path,
    target_lang: str = "zh-CN",
    source_lang: str = "auto",
    translator: Translator | None = None,
) -> str:
    if not text or not text.strip():
        return ""
    cached = lookup(cache_path, text, source_lang, target_lang)
    if cached is not None:
        return cached
    if translator is None:
        translator = _default_translator(source_lang, target_lang)
    result = translator.translate(text)
    store(cache_path, text, source_lang, target_lang, result)
    return result
