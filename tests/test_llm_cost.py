from __future__ import annotations

import json

import pytest

from tiktok_auto.llm.base import LLMResponse
from tiktok_auto.llm.cost import estimate_cost, record, total_today


def test_estimate_known_claude_haiku_returns_usd():
    result = estimate_cost("claude", "claude-haiku-4-5", 1_000_000, 1_000_000)
    assert result == (1.00 + 5.00, "USD")


def test_estimate_known_deepseek_v4_flash_returns_cny():
    result = estimate_cost("deepseek", "deepseek-v4-flash", 1_000_000, 1_000_000)
    assert result == (1.00 + 2.00, "CNY")


def test_estimate_known_deepseek_v4_pro_uses_discounted_rate():
    result = estimate_cost("deepseek", "deepseek-v4-pro", 1_000_000, 1_000_000)
    assert result == (3.00 + 6.00, "CNY")


def test_estimate_unknown_returns_none():
    assert estimate_cost("nope", "x", 1, 1) is None


def test_record_writes_jsonl_with_amount_and_currency(tmp_path):
    log = tmp_path / "cost.jsonl"
    resp = LLMResponse(text="ok", input_tokens=1000, output_tokens=500,
                       model="deepseek-v4-flash", provider="deepseek")
    record(log, resp, purpose="classify")
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["provider"] == "deepseek"
    assert entry["model"] == "deepseek-v4-flash"
    assert entry["input_tokens"] == 1000
    assert entry["output_tokens"] == 500
    assert entry["purpose"] == "classify"
    assert entry["currency"] == "CNY"
    assert entry["cost_amount"] == pytest.approx((1000 * 1.0 + 500 * 2.0) / 1_000_000)


def test_record_unknown_model_leaves_amount_null(tmp_path):
    log = tmp_path / "cost.jsonl"
    resp = LLMResponse(text="ok", input_tokens=100, output_tokens=50,
                       model="unknown-model", provider="deepseek")
    record(log, resp)
    entry = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert entry["cost_amount"] is None
    assert entry["currency"] is None


def test_total_today_groups_by_currency(tmp_path):
    log = tmp_path / "cost.jsonl"
    record(log, LLMResponse("ok", 1000, 500, "deepseek-v4-flash", "deepseek"))
    record(log, LLMResponse("ok", 200, 100, "deepseek-v4-flash", "deepseek"))
    record(log, LLMResponse("ok", 1000, 500, "claude-haiku-4-5", "claude"))
    totals = total_today(log)
    cny_expected = (1000 * 1.0 + 500 * 2.0 + 200 * 1.0 + 100 * 2.0) / 1_000_000
    usd_expected = (1000 * 1.0 + 500 * 5.0) / 1_000_000
    assert totals == {"CNY": pytest.approx(cny_expected), "USD": pytest.approx(usd_expected)}


def test_total_today_empty_when_log_missing(tmp_path):
    assert total_today(tmp_path / "no.jsonl") == {}
