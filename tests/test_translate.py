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
