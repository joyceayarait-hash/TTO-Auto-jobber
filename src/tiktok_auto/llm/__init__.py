from .base import LLMProvider, LLMResponse


def make_provider_from_cfg(cfg: dict) -> LLMProvider:
    from ..config import ConfigError, get_api_key

    llm_cfg = cfg.get("llm") or {}
    provider = llm_cfg.get("provider")
    if not provider:
        raise ConfigError("runtime.yaml: llm.provider not set")
    sub = llm_cfg.get(provider) or {}
    api_key = get_api_key(cfg, provider)

    if provider == "claude":
        from .claude_provider import ClaudeProvider

        return ClaudeProvider(
            api_key=api_key,
            model=sub.get("model") or "claude-haiku-4-5",
        )
    if provider == "deepseek":
        from .deepseek_provider import DeepSeekProvider

        return DeepSeekProvider(
            api_key=api_key,
            model=sub.get("model") or "deepseek-chat",
            base_url=sub.get("base_url") or "https://api.deepseek.com/v1",
        )
    raise ConfigError(f"Unknown llm.provider: {provider}")


__all__ = ["LLMProvider", "LLMResponse", "make_provider_from_cfg"]
