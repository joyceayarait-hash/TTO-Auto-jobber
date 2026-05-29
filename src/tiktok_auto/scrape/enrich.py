from __future__ import annotations

from collections.abc import Callable

from .. import paths
from .. import translate as t
from ..config import ConfigError
from ..llm import make_provider_from_cfg
from ..llm.classify import classify as classify_fn
from ..llm.classify import load_prompt_template

ProgressCb = Callable[[str], None]


def _noop(*_a, **_k) -> None:
    pass


def enrich_orders(
    orders: list[dict],
    cfg: dict,
    on_progress: ProgressCb = _noop,
) -> list[dict]:
    """
    In-place enrichment: add description_zh + ai_category/ai_reason/ai_confidence
    to each order. Silently skips classify if LLM provider not configured.
    """
    _enrich_translations(orders, cfg, on_progress)
    _enrich_classifications(orders, cfg, on_progress)
    return orders


def _enrich_translations(orders: list[dict], cfg: dict, on_progress: ProgressCb) -> None:
    cache_path = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("translate_cache") or "data/translate-cache.sqlite"
    )
    target = (cfg.get("translate") or {}).get("target_lang", "zh-CN")
    source = (cfg.get("translate") or {}).get("source_lang", "auto")
    llm_fallback_on = bool((cfg.get("translate") or {}).get("llm_fallback", True))

    primary = t._default_translator(source, target)
    llm_translator = _maybe_build_llm_translator(cfg, target) if llm_fallback_on else None

    total = len(orders)
    for i, order in enumerate(orders, 1):
        desc = ((order.get("_labels") or {}).get("项目描述") or "").strip()
        if not desc:
            order["description_zh"] = ""
            continue
        translation, status = t.chained_translate(
            desc, cache_path,
            translators=[primary, llm_translator],
            target_lang=target,
            source_lang=source,
        )
        order["description_zh"] = translation
        on_progress(f"[translate {i}/{total}] {status}")


def _maybe_build_llm_translator(cfg: dict, target: str):
    """Build an LLMTranslator using a (potentially cheaper) override model. None if no LLM."""
    try:
        provider = make_provider_from_cfg(cfg, model_override_key="translate_model")
    except ConfigError:
        return None
    cost_log = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("llm_cost_log") or "data/llm-cost.jsonl"
    )
    return t.LLMTranslator(provider, target_lang=target, cost_log=cost_log)


def _enrich_classifications(orders: list[dict], cfg: dict, on_progress: ProgressCb) -> None:
    try:
        provider = make_provider_from_cfg(cfg)
    except ConfigError as exc:
        on_progress(f"[classify] skipped: {exc}")
        for order in orders:
            order["ai_category"] = None
            order["ai_reason"] = "skipped: no llm provider configured"
            order["ai_confidence"] = 0.0
        return

    template_path = paths.config_path("prompts", "classify.txt")
    if not template_path.exists():
        on_progress(f"[classify] skipped: prompt template not found at {template_path}")
        return
    template = load_prompt_template(template_path)
    cost_log = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("llm_cost_log") or "data/llm-cost.jsonl"
    )

    total = len(orders)
    for i, order in enumerate(orders, 1):
        labels = order.get("_labels") or {}
        try:
            result = classify_fn(
                provider,
                template,
                project_name=str(order.get("project_name", "")),
                brand=str(order.get("brand", "")),
                description=str(labels.get("项目描述", "")),
                tiktok_category=str(labels.get("达人类别", "")),
                cost_log=cost_log,
            )
            order["ai_category"] = result.category
            order["ai_reason"] = result.reason
            order["ai_confidence"] = result.confidence
            on_progress(
                f"[classify {i}/{total}] {result.category} (conf {result.confidence:.2f})"
            )
        except Exception as exc:
            order["ai_category"] = None
            order["ai_reason"] = f"error: {exc}"
            order["ai_confidence"] = 0.0
            on_progress(f"[classify {i}/{total}] FAIL {exc}")
