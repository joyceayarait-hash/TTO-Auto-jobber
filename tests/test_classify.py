from __future__ import annotations

import pytest

from tiktok_auto.llm.base import LLMResponse
from tiktok_auto.llm.classify import (
    Classification,
    _strip_markdown_fence,
    classify,
    parse_response,
)


def test_parse_response_plain_json():
    txt = '{"category": "游戏", "reason": "RPG card game", "confidence": 0.9}'
    out = parse_response(txt)
    assert out == Classification("游戏", "RPG card game", 0.9)


def test_parse_response_strips_markdown_fence():
    txt = '```json\n{"category": "生活/工具", "reason": "fitness app", "confidence": 0.7}\n```'
    out = parse_response(txt)
    assert out.category == "生活/工具"
    assert out.confidence == 0.7


def test_parse_response_strips_plain_fence():
    txt = '```\n{"category": "带货", "reason": "ecommerce", "confidence": 0.5}\n```'
    out = parse_response(txt)
    assert out.category == "带货"


def test_parse_response_missing_fields_defaults_safely():
    txt = '{"category": "其他"}'
    out = parse_response(txt)
    assert out.category == "其他"
    assert out.reason == ""
    assert out.confidence == 0.0


def test_parse_response_invalid_json_raises():
    with pytest.raises(ValueError, match="did not return valid JSON"):
        parse_response("not json at all")


def test_strip_markdown_fence_no_fence_passthrough():
    assert _strip_markdown_fence("hello") == "hello"


class FakeProvider:
    name = "fake"

    def __init__(self, response_text: str, input_tokens: int = 100, output_tokens: int = 30):
        self.response_text = response_text
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.last_system: str | None = None
        self.last_user: str | None = None

    def complete(self, system: str, user: str, max_tokens: int = 256) -> LLMResponse:
        self.last_system = system
        self.last_user = user
        return LLMResponse(
            text=self.response_text,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            model="fake-model",
            provider=self.name,
        )


def test_classify_fills_template_and_records_cost(tmp_path):
    template = (
        "Project: {project_name}\nBrand: {brand}\nDesc: {description}\nTT: {tiktok_category}"
    )
    provider = FakeProvider(
        '{"category": "游戏", "reason": "mobile RPG", "confidence": 0.85}'
    )
    cost_log = tmp_path / "cost.jsonl"
    result = classify(
        provider,
        template,
        project_name="Clash X",
        brand="Lilith",
        description="A super fun mobile game.",
        tiktok_category="游戏",
        cost_log=cost_log,
    )
    assert result == Classification("游戏", "mobile RPG", 0.85)
    assert "Clash X" in provider.last_user
    assert "Lilith" in provider.last_user
    assert cost_log.exists()
    assert "classify" in cost_log.read_text(encoding="utf-8")


def test_classify_no_cost_log_does_not_record():
    provider = FakeProvider(
        '{"category": "其他", "reason": "n/a", "confidence": 0.1}'
    )
    template = "Project: {project_name} / {brand} / {description} / {tiktok_category}"
    result = classify(provider, template, "p", "b", "d", "t", cost_log=None)
    assert result.category == "其他"


class SequenceProvider:
    """Returns each reply in `replies` on successive complete() calls."""
    name = "seq"

    def __init__(self, replies: list[str], input_tokens: int = 10, output_tokens: int = 5):
        self.replies = replies
        self.calls = 0
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens

    def complete(self, system: str, user: str, max_tokens: int = 256) -> LLMResponse:
        idx = min(self.calls, len(self.replies) - 1)
        self.calls += 1
        return LLMResponse(
            text=self.replies[idx],
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            model="seq",
            provider=self.name,
        )


def test_classify_retries_once_on_empty_response():
    """DeepSeek sometimes returns '' on a transient — retry should recover."""
    provider = SequenceProvider([
        "",  # first attempt: empty
        '{"category": "游戏", "reason": "ok", "confidence": 0.8}',  # second: good
    ])
    template = "P:{project_name} B:{brand} D:{description} T:{tiktok_category}"
    result = classify(provider, template, "X", "Y", "Z", "W")
    assert result.category == "游戏"
    assert provider.calls == 2


def test_classify_retries_once_on_truncated_json():
    """Truncated mid-stream JSON (max_tokens cap) — retry recovers."""
    provider = SequenceProvider([
        '{"category": "带货", "reason": "演示',  # broken mid-string
        '{"category": "带货", "reason": "ok", "confidence": 0.9}',
    ])
    template = "P:{project_name}/{brand}/{description}/{tiktok_category}"
    result = classify(provider, template, "X", "Y", "Z", "W")
    assert result.category == "带货"
    assert provider.calls == 2


def test_classify_raises_after_max_attempts_all_empty():
    provider = SequenceProvider(["", "", ""])
    template = "P:{project_name}/{brand}/{description}/{tiktok_category}"
    with pytest.raises(ValueError, match="empty text"):
        classify(provider, template, "X", "Y", "Z", "W", max_attempts=2)
    assert provider.calls == 2  # exactly 2, not more


def test_classify_raises_after_max_attempts_all_invalid_json():
    provider = SequenceProvider(["not json", "still not json"])
    template = "P:{project_name}/{brand}/{description}/{tiktok_category}"
    with pytest.raises(ValueError, match="did not return valid JSON"):
        classify(provider, template, "X", "Y", "Z", "W", max_attempts=2)
    assert provider.calls == 2


def test_classify_first_attempt_success_does_not_retry():
    provider = SequenceProvider([
        '{"category": "游戏", "reason": "fine", "confidence": 0.99}',
        "should never be returned",
    ])
    template = "P:{project_name}/{brand}/{description}/{tiktok_category}"
    classify(provider, template, "X", "Y", "Z", "W")
    assert provider.calls == 1
