from __future__ import annotations

import os
from typing import Any

import yaml

from . import paths


class ConfigError(Exception):
    pass


def load_runtime_config() -> dict[str, Any]:
    runtime = paths.config_path("runtime.yaml")
    if not runtime.exists():
        raise ConfigError(f"runtime.yaml not found at {runtime}")
    with runtime.open("r", encoding="utf-8") as f:
        cfg: dict[str, Any] = yaml.safe_load(f) or {}

    secrets = paths.config_path("secrets.yaml")
    if secrets.exists():
        with secrets.open("r", encoding="utf-8") as f:
            sec = yaml.safe_load(f) or {}
        _deep_merge(cfg, sec)

    return cfg


def get_api_key(cfg: dict, provider: str) -> str:
    llm_cfg = (cfg.get("llm") or {}).get(provider) or {}
    direct = llm_cfg.get("api_key")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    env_var = llm_cfg.get("api_key_env")
    if isinstance(env_var, str) and env_var.strip():
        val = os.environ.get(env_var.strip())
        if val:
            return val
    raise ConfigError(
        f"No API key for provider '{provider}'. "
        f"Set llm.{provider}.api_key in config/secrets.yaml "
        f"or export {env_var or 'the configured env var'}."
    )


def require_str(cfg: dict, *path: str) -> str:
    """Look up a nested string config value or raise ConfigError with a clear path."""
    cur: object = cfg
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            raise ConfigError(f"runtime.yaml missing required setting: {'.'.join(path)}")
        cur = cur[key]
    if not isinstance(cur, str) or not cur.strip():
        raise ConfigError(
            f"runtime.yaml setting {'.'.join(path)} is empty — fill it before running."
        )
    return cur


def _deep_merge(base: dict, override: dict) -> None:
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
