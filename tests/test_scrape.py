from __future__ import annotations

import json

import pytest

from tiktok_auto.scrape import (
    FIELD_KEYS,
    ScrapeConfigError,
    _detail_selectors,
    _require_str,
    scrape_orders,
    write_orders_json,
)


def test_write_orders_json_atomic_and_roundtrip(tmp_path):
    orders = [
        {"project_id": "P1", "project_name": "项目甲", "value": 1},
        {"project_id": "P2", "project_name": "项目乙", "value": 2},
    ]
    out = write_orders_json(orders, tmp_path / "orders", run_id="2026-01-01-120000")
    assert out.name == "2026-01-01-120000-orders.json"
    assert not (tmp_path / "orders" / "2026-01-01-120000-orders.json.tmp").exists()
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded == orders


def test_require_str_missing_path_raises():
    with pytest.raises(ScrapeConfigError, match="scrape.start_url"):
        _require_str({"scrape": {}}, "scrape", "start_url")


def test_require_str_empty_value_raises():
    with pytest.raises(ScrapeConfigError, match="is empty"):
        _require_str({"scrape": {"start_url": "   "}}, "scrape", "start_url")


def test_detail_selectors_reports_missing_keys():
    cfg = {"scrape": {"detail_selectors": {"project_name": "div.x"}}}
    with pytest.raises(ScrapeConfigError) as exc:
        _detail_selectors(cfg)
    msg = str(exc.value)
    for key in FIELD_KEYS:
        if key == "project_name":
            assert key not in msg
        else:
            assert key in msg


def test_detail_selectors_returns_full_map_when_filled():
    cfg = {"scrape": {"detail_selectors": {k: f".cls-{k}" for k in FIELD_KEYS}}}
    out = _detail_selectors(cfg)
    assert set(out.keys()) == set(FIELD_KEYS)


def test_scrape_orders_fails_fast_without_start_url():
    with pytest.raises(ScrapeConfigError, match="scrape.start_url"):
        scrape_orders({"scrape": {"user_data_dir": "x"}})
