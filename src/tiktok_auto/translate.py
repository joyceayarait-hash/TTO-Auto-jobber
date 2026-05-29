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


class TranslateError(Exception):
    """Raised when a translator backend fails or returns empty."""


class Translator(Protocol):
    def translate(self, text: str) -> str: ...


_TARGET_LANG_NAMES = {
    "zh-CN": "Simplified Chinese (中文)",
    "zh-TW": "Traditional Chinese (繁体中文)",
    "en": "English",
    "ja": "Japanese",
}


class LLMTranslator:
    """
    Translator that uses an LLM provider. Auto-detects source language
    (the LLM reads any input language and translates). Useful as a fallback
    when the primary HTTP translator is blocked (e.g. Google in mainland CN).
    """

    def __init__(self, provider, target_lang: str, cost_log: Path | None = None):
        self._provider = provider
        self._target_lang = target_lang
        self._cost_log = cost_log

    def translate(self, text: str) -> str:
        if not text or not text.strip():
            return ""
        target_name = _TARGET_LANG_NAMES.get(self._target_lang, self._target_lang)
        system = (
            "You are a precise translator. You detect the source language "
            "automatically. Output the translation only — no quotes, no preface, "
            "no explanations, no language tag."
        )
        user = f"Translate the text below to {target_name}.\n\n{text}"
        response = self._provider.complete(system=system, user=user, max_tokens=1024)
        if self._cost_log is not None:
            from .llm.cost import record
            record(self._cost_log, response, purpose="translate")
        out = (response.text or "").strip()
        # Strip wrapping quotes the LLM may add despite instructions.
        if len(out) >= 2 and out[0] in ('"', "'", "「", "《") and out[-1] in ('"', "'", "」", "》"):
            out = out[1:-1].strip()
        if not out:
            raise TranslateError("LLM returned empty translation")
        return out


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
    """
    Translate `text` using a single backend; raise TranslateError if the
    backend fails or returns empty. Caller should chain multiple translators
    via `chained_translate` for fallback behavior.
    """
    if not text or not text.strip():
        return ""
    cached = lookup(cache_path, text, source_lang, target_lang)
    if cached is not None:
        return cached
    if translator is None:
        translator = _default_translator(source_lang, target_lang)
    try:
        result = translator.translate(text)
    except Exception as e:
        raise TranslateError(f"backend raised: {e}") from e
    if result is None or not str(result).strip():
        raise TranslateError("backend returned empty result")
    store(cache_path, text, source_lang, target_lang, str(result))
    return str(result)


def chained_translate(
    text: str,
    cache_path: Path,
    translators: list[Translator],
    target_lang: str = "zh-CN",
    source_lang: str = "auto",
) -> tuple[str, str]:
    """
    Try each translator in order. Return (translation, status) where status is:
      'cache'  → returned from SQLite cache (no backend touched)
      'ok:<n>' → translator at index n succeeded
      'fallback:original' → all translators failed; original text returned (NOT cached)
    Empty input returns ("", "empty").
    """
    if not text or not text.strip():
        return "", "empty"
    cached = lookup(cache_path, text, source_lang, target_lang)
    if cached is not None:
        return cached, "cache"
    last_err: Exception | None = None
    for idx, tr in enumerate(translators):
        if tr is None:
            continue
        try:
            result = translate(text, cache_path, target_lang, source_lang, tr)
            return result, f"ok:{idx}"
        except TranslateError as e:
            last_err = e
            continue
    _ = last_err  # silenced — callers learn via status string
    return text, "fallback:original"
