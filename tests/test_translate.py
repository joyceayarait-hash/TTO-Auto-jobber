from __future__ import annotations

from tiktok_auto import translate


class CountingTranslator:
    def __init__(self, mapping: dict[str, str]):
        self._m = mapping
        self.calls: list[str] = []

    def translate(self, text: str) -> str:
        self.calls.append(text)
        return self._m.get(text, "FAKE:" + text)


def test_translate_caches_and_avoids_second_backend_call(tmp_path):
    cache = tmp_path / "tcache.sqlite"
    t = CountingTranslator({"hello": "你好"})
    a = translate.translate("hello", cache, translator=t)
    b = translate.translate("hello", cache, translator=t)
    assert a == "你好"
    assert b == "你好"
    assert t.calls == ["hello"], "second call should hit cache"


def test_translate_empty_returns_empty(tmp_path):
    cache = tmp_path / "tcache.sqlite"
    assert translate.translate("", cache) == ""
    assert translate.translate("   ", cache) == ""


def test_lookup_and_store_roundtrip(tmp_path):
    cache = tmp_path / "tcache.sqlite"
    assert translate.lookup(cache, "x", "auto", "zh-CN") is None
    translate.store(cache, "x", "auto", "zh-CN", "X译")
    assert translate.lookup(cache, "x", "auto", "zh-CN") == "X译"


def test_lookup_key_includes_lang_pair(tmp_path):
    cache = tmp_path / "tcache.sqlite"
    translate.store(cache, "hi", "en", "zh-CN", "你好")
    assert translate.lookup(cache, "hi", "en", "zh-CN") == "你好"
    assert translate.lookup(cache, "hi", "auto", "zh-CN") is None


class NoneTranslator:
    def translate(self, text: str):
        return None


class RaisingTranslator:
    def translate(self, text: str):
        raise RuntimeError("backend unreachable")


def test_translate_raises_when_backend_returns_none(tmp_path):
    """Single-backend translate() now raises; chained_translate handles fallback."""
    cache = tmp_path / "tcache.sqlite"
    import pytest
    with pytest.raises(translate.TranslateError):
        translate.translate("hello", cache, translator=NoneTranslator())


def test_translate_raises_when_backend_raises(tmp_path):
    cache = tmp_path / "tcache.sqlite"
    import pytest
    with pytest.raises(translate.TranslateError):
        translate.translate("hello", cache, translator=RaisingTranslator())


# ---------- chained_translate ----------

def test_chained_translate_uses_first_success(tmp_path):
    cache = tmp_path / "tcache.sqlite"
    t1 = CountingTranslator({"hello": "你好"})
    t2 = CountingTranslator({"hello": "你好(LLM)"})
    out, status = translate.chained_translate("hello", cache, [t1, t2])
    assert out == "你好"
    assert status == "ok:0"
    assert t1.calls == ["hello"]
    assert t2.calls == [], "second translator should not be called when first succeeds"


def test_chained_translate_falls_through_to_second(tmp_path):
    cache = tmp_path / "tcache.sqlite"
    t1 = NoneTranslator()
    t2 = CountingTranslator({"hello": "你好(LLM)"})
    out, status = translate.chained_translate("hello", cache, [t1, t2])
    assert out == "你好(LLM)"
    assert status == "ok:1"


def test_chained_translate_returns_original_when_all_fail(tmp_path):
    cache = tmp_path / "tcache.sqlite"
    out, status = translate.chained_translate(
        "hello", cache, [NoneTranslator(), RaisingTranslator()],
    )
    assert out == "hello"
    assert status == "fallback:original"
    # Fallback must NOT be cached
    assert translate.lookup(cache, "hello", "auto", "zh-CN") is None


def test_chained_translate_uses_cache_first(tmp_path):
    cache = tmp_path / "tcache.sqlite"
    translate.store(cache, "hello", "auto", "zh-CN", "已缓存")
    t1 = CountingTranslator({"hello": "活的"})
    out, status = translate.chained_translate("hello", cache, [t1])
    assert out == "已缓存"
    assert status == "cache"
    assert t1.calls == []


def test_chained_translate_empty_text(tmp_path):
    cache = tmp_path / "tcache.sqlite"
    out, status = translate.chained_translate("", cache, [CountingTranslator({})])
    assert (out, status) == ("", "empty")


def test_chained_translate_skips_none_translator(tmp_path):
    """A None entry in the chain (e.g. LLM not configured) must be skipped, not crash."""
    cache = tmp_path / "tcache.sqlite"
    t = CountingTranslator({"hi": "嗨"})
    out, status = translate.chained_translate("hi", cache, [None, t])
    assert out == "嗨"
    assert status == "ok:1"


# ---------- LLMTranslator ----------

class FakeLLMResponse:
    def __init__(self, text):
        self.text = text
        self.input_tokens = 10
        self.output_tokens = 5
        self.model = "fake"
        self.provider = "fake"


class FakeLLMProvider:
    def __init__(self, reply):
        self.reply = reply
        self.last_system = None
        self.last_user = None

    def complete(self, system, user, max_tokens=256):
        self.last_system = system
        self.last_user = user
        return FakeLLMResponse(self.reply)


def test_llm_translator_returns_stripped_text():
    p = FakeLLMProvider("  你好，世界  ")
    tr = translate.LLMTranslator(p, target_lang="zh-CN")
    assert tr.translate("Hello world") == "你好，世界"
    assert "Hello world" in p.last_user
    assert "Simplified Chinese" in p.last_user


def test_llm_translator_strips_wrapping_quotes():
    """LLM sometimes wraps the translation in quotes despite instructions."""
    p = FakeLLMProvider('"你好"')
    assert translate.LLMTranslator(p, target_lang="zh-CN").translate("Hello") == "你好"


def test_llm_translator_raises_on_empty():
    p = FakeLLMProvider("   ")
    import pytest
    with pytest.raises(translate.TranslateError):
        translate.LLMTranslator(p, target_lang="zh-CN").translate("Hello")


def test_llm_translator_passes_empty_input_through():
    """Empty input should not call the LLM at all."""
    p = FakeLLMProvider("should never be returned")
    tr = translate.LLMTranslator(p, target_lang="zh-CN")
    assert tr.translate("") == ""
    assert tr.translate("   ") == ""
    assert p.last_user is None
