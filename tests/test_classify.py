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
    txt = '{"category": "game", "reason": "RPG card game", "confidence": 0.9}'
    out = parse_response(txt)
    assert out == Classification("game", "RPG card game", 0.9)


def test_parse_response_strips_markdown_fence():
    txt = '```json\n{"category": "lifestyle_app", "reason": "fitness app", "confidence": 0.7}\n```'
    out = parse_response(txt)
    assert out.category == "lifestyle_app"
    assert out.confidence == 0.7


def test_parse_response_strips_plain_fence():
    txt = '```\n{"category": "带货", "reason": "ecommerce", "confidence": 0.5}\n```'
    out = parse_response(txt)
    assert out.category == "带货"


def test_parse_response_missing_fields_defaults_safely():
    txt = '{"category": "other"}'
    out = parse_response(txt)
    assert out.category == "other"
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
        '{"category": "game", "reason": "mobile RPG", "confidence": 0.85}'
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
    assert result == Classification("game", "mobile RPG", 0.85)
    assert "Clash X" in provider.last_user
    assert "Lilith" in provider.last_user
    assert cost_log.exists()
    assert "classify" in cost_log.read_text(encoding="utf-8")


def test_classify_no_cost_log_does_not_record():
    provider = FakeProvider(
        '{"category": "other", "reason": "n/a", "confidence": 0.1}'
    )
    template = "Project: {project_name} / {brand} / {description} / {tiktok_category}"
    result = classify(provider, template, "p", "b", "d", "t", cost_log=None)
    assert result.category == "other"
