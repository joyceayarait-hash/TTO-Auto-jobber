from __future__ import annotations

import json

import pytest

from tiktok_auto.llm.base import LLMResponse
from tiktok_auto.llm.cost import estimate_cost_usd, record, total_today_usd


def test_estimate_known_pricing_claude_haiku():
    cost = estimate_cost_usd("claude", "claude-haiku-4-5", 1_000_000, 1_000_000)
    assert cost == pytest.approx(1.00 + 5.00)


def test_estimate_unknown_returns_none():
    assert estimate_cost_usd("nope", "x", 1, 1) is None


def test_record_writes_jsonl_entry(tmp_path):
    log = tmp_path / "cost.jsonl"
    resp = LLMResponse(text="ok", input_tokens=1000, output_tokens=500,
                       model="claude-haiku-4-5", provider="claude")
    record(log, resp, purpose="classify")
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["provider"] == "claude"
    assert entry["model"] == "claude-haiku-4-5"
    assert entry["input_tokens"] == 1000
    assert entry["output_tokens"] == 500
    assert entry["purpose"] == "classify"
    assert entry["cost_usd"] == pytest.approx((1000 * 1.0 + 500 * 5.0) / 1_000_000)


def test_total_today_sums_today_only(tmp_path):
    log = tmp_path / "cost.jsonl"
    record(log, LLMResponse("ok", 1000, 500, "claude-haiku-4-5", "claude"), "p1")
    record(log, LLMResponse("ok", 200, 100, "claude-haiku-4-5", "claude"), "p2")
    expected = (1000 * 1.0 + 500 * 5.0 + 200 * 1.0 + 100 * 5.0) / 1_000_000
    assert total_today_usd(log) == pytest.approx(expected)


def test_total_today_empty_when_log_missing(tmp_path):
    assert total_today_usd(tmp_path / "no.jsonl") == 0.0
