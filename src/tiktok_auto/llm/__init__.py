from .base import LLMProvider, LLMResponse


def make_provider_from_cfg(
    cfg: dict, model_override_key: str | None = None
) -> LLMProvider:
    """
    Build the configured LLM provider. If `model_override_key` is given and
    that key exists in the provider sub-config (e.g. 'translate_model'), use
    its value instead of the default 'model'. Lets us use a cheaper model
    for translation than for classification.
    """
    from ..config import ConfigError, get_api_key

    llm_cfg = cfg.get("llm") or {}
    provider = llm_cfg.get("provider")
    if not provider:
        raise ConfigError("runtime.yaml: llm.provider not set")
    sub = llm_cfg.get(provider) or {}
    api_key = get_api_key(cfg, provider)

    override = sub.get(model_override_key) if model_override_key else None

    if provider == "claude":
        from .claude_provider import ClaudeProvider

        return ClaudeProvider(
            api_key=api_key,
            model=override or sub.get("model") or "claude-haiku-4-5",
        )
    if provider == "deepseek":
        from .deepseek_provider import DeepSeekProvider

        return DeepSeekProvider(
            api_key=api_key,
            model=override or sub.get("model") or "deepseek-chat",
            base_url=sub.get("base_url") or "https://api.deepseek.com/v1",
        )
    raise ConfigError(f"Unknown llm.provider: {provider}")


__all__ = ["LLMProvider", "LLMResponse", "make_provider_from_cfg"]
