from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .base import LLMResponse

# Per 1M tokens: (input_rate, output_rate, currency).
# DeepSeek prices in CNY (元). Anthropic Claude in USD.
#
# DeepSeek rates use the cache-MISS pricing as a conservative upper bound;
# real cost is lower when DeepSeek's prompt cache kicks in (~1/10 input rate).
#
# IMPORTANT: deepseek-v4-pro is on a 2.5x discount until 2026-05-31 23:59
# (Beijing). After that, full rate is (12.00, 24.00). Update this table then.
PRICING: dict[tuple[str, str], tuple[float, float, str]] = {
    # Anthropic Claude (USD per 1M tokens)
    ("claude", "claude-haiku-4-5"): (1.00, 5.00, "USD"),
    ("claude", "claude-sonnet-4-6"): (3.00, 15.00, "USD"),
    ("claude", "claude-opus-4-7"): (15.00, 75.00, "USD"),
    # DeepSeek V4 (CNY per 1M tokens, cache-miss rate)
    ("deepseek", "deepseek-v4-flash"): (1.00, 2.00, "CNY"),
    ("deepseek", "deepseek-v4-pro"): (3.00, 6.00, "CNY"),  # 2.5x discount until 2026-05-31
    # Legacy aliases (DeepSeek deprecating these names but API still accepts them)
    ("deepseek", "deepseek-chat"): (1.00, 2.00, "CNY"),  # = v4-flash non-thinking
    ("deepseek", "deepseek-reasoner"): (3.00, 6.00, "CNY"),  # = v4-pro thinking
}


def estimate_cost(
    provider: str, model: str, input_tokens: int, output_tokens: int
) -> tuple[float, str] | None:
    entry = PRICING.get((provider, model))
    if entry is None:
        return None
    in_per_m, out_per_m, currency = entry
    amount = (input_tokens * in_per_m + output_tokens * out_per_m) / 1_000_000
    return amount, currency


def record(log_path: Path, response: LLMResponse, purpose: str = "") -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    est = estimate_cost(
        response.provider, response.model, response.input_tokens, response.output_tokens
    )
    amount: float | None = None
    currency: str | None = None
    if est is not None:
        amount, currency = est
    entry = {
        "ts": datetime.now().isoformat(),
        "provider": response.provider,
        "model": response.model,
        "input_tokens": response.input_tokens,
        "output_tokens": response.output_tokens,
        "cost_amount": amount,
        "currency": currency,
        "purpose": purpose,
    }
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def total_today(log_path: Path) -> dict[str, float]:
    """Returns {currency: total_amount} for entries timestamped today."""
    if not log_path.exists():
        return {}
    today = datetime.now().date().isoformat()
    totals: dict[str, float] = {}
    with log_path.open("r", encoding="utf-8") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not entry.get("ts", "").startswith(today):
                continue
            amount = entry.get("cost_amount")
            currency = entry.get("currency")
            if amount is None or currency is None:
                continue
            totals[currency] = totals.get(currency, 0.0) + float(amount)
    return totals
