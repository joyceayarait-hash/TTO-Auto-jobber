from __future__ import annotations

import json

import pytest

from tiktok_auto.config import ConfigError
from tiktok_auto.scrape.recon import _require_str, scrape_pending, write_orders_json


def test_write_orders_json_atomic_and_roundtrip(tmp_path):
    orders = [
        {"project_name": "项目甲", "value": 1},
        {"project_name": "项目乙", "value": 2},
    ]
    out = write_orders_json(orders, tmp_path / "orders", run_id="2026-01-01-120000")
    assert out.name == "2026-01-01-120000-pending.json"
    assert not (tmp_path / "orders" / "2026-01-01-120000-pending.json.tmp").exists()
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded == orders


def test_require_str_missing_path_raises():
    with pytest.raises(ConfigError, match="scrape.start_url"):
        _require_str({"scrape": {}}, "scrape", "start_url")


def test_require_str_empty_value_raises():
    with pytest.raises(ConfigError, match="is empty"):
        _require_str({"scrape": {"start_url": "   "}}, "scrape", "start_url")


def test_scrape_pending_fails_fast_without_start_url():
    with pytest.raises(ConfigError, match="scrape.start_url"):
        scrape_pending({"scrape": {"user_data_dir": "x"}})


def test_scrape_pending_fails_fast_without_user_data_dir():
    with pytest.raises(ConfigError, match="scrape.user_data_dir"):
        scrape_pending({"scrape": {"start_url": "https://x"}})
