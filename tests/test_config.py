from __future__ import annotations

import pytest

from tiktok_auto.config import ConfigError, _deep_merge, get_api_key, load_runtime_config


def test_load_runtime_config_has_expected_sections():
    cfg = load_runtime_config()
    for section in ("paths", "scrape", "translate", "llm", "accept", "dedup"):
        assert section in cfg, f"runtime.yaml missing section: {section}"


def test_deep_merge_overrides_leaf_and_recurses():
    base = {"a": 1, "nested": {"x": 1, "y": 2}}
    override = {"a": 99, "nested": {"y": 22, "z": 33}}
    _deep_merge(base, override)
    assert base == {"a": 99, "nested": {"x": 1, "y": 22, "z": 33}}


def test_get_api_key_from_direct_value():
    cfg = {"llm": {"claude": {"api_key": "sk-direct"}}}
    assert get_api_key(cfg, "claude") == "sk-direct"


def test_get_api_key_from_env(monkeypatch):
    monkeypatch.setenv("MY_TEST_KEY", "sk-env")
    cfg = {"llm": {"claude": {"api_key_env": "MY_TEST_KEY"}}}
    assert get_api_key(cfg, "claude") == "sk-env"


def test_get_api_key_missing_raises():
    cfg = {"llm": {"claude": {}}}
    with pytest.raises(ConfigError, match="No API key"):
        get_api_key(cfg, "claude")
