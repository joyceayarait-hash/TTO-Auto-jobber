from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .base import LLMResponse

# USD per 1M tokens (input_rate, output_rate). Update as pricing changes.
PRICING: dict[tuple[str, str], tuple[float, float]] = {
    ("claude", "claude-haiku-4-5"): (1.00, 5.00),
    ("claude", "claude-sonnet-4-6"): (3.00, 15.00),
    ("claude", "claude-opus-4-7"): (15.00, 75.00),
    ("deepseek", "deepseek-chat"): (0.27, 1.10),
    ("deepseek", "deepseek-reasoner"): (0.55, 2.19),
}


def estimate_cost_usd(
    provider: str, model: str, input_tokens: int, output_tokens: int
) -> float | None:
    prices = PRICING.get((provider, model))
    if prices is None:
        return None
    in_per_m, out_per_m = prices
    return (input_tokens * in_per_m + output_tokens * out_per_m) / 1_000_000


def record(log_path: Path, response: LLMResponse, purpose: str = "") -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cost = estimate_cost_usd(
        response.provider, response.model, response.input_tokens, response.output_tokens
    )
    entry = {
        "ts": datetime.now().isoformat(),
        "provider": response.provider,
        "model": response.model,
        "input_tokens": response.input_tokens,
        "output_tokens": response.output_tokens,
        "cost_usd": cost,
        "purpose": purpose,
    }
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def total_today_usd(log_path: Path) -> float:
    if not log_path.exists():
        return 0.0
    today = datetime.now().date().isoformat()
    total = 0.0
    with log_path.open("r", encoding="utf-8") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("ts", "").startswith(today) and entry.get("cost_usd"):
                total += float(entry["cost_usd"])
    return total
