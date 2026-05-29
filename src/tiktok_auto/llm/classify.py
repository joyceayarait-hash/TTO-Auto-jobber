from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .base import LLMProvider
from .cost import record


@dataclass
class Classification:
    category: str
    reason: str
    confidence: float


def load_prompt_template(template_path: Path) -> str:
    return template_path.read_text(encoding="utf-8")


def classify(
    provider: LLMProvider,
    template: str,
    project_name: str,
    brand: str,
    description: str,
    tiktok_category: str,
    cost_log: Path | None = None,
    max_tokens: int = 256,
    max_attempts: int = 2,
) -> Classification:
    """
    Classify a project. Retries up to `max_attempts` times when the LLM
    returns empty text or invalid JSON (e.g. DeepSeek sometimes returns
    '' on transient errors, or truncates mid-JSON when max_tokens is tight).
    """
    user = _render_template(
        template,
        project_name=project_name or "",
        brand=brand or "",
        description=description or "",
        tiktok_category=tiktok_category or "",
    )
    last_raw = ""
    last_err: Exception | None = None
    for _ in range(max(1, max_attempts)):
        response = provider.complete(
            system="You output strict JSON only. No prose, no markdown.",
            user=user,
            max_tokens=max_tokens,
        )
        if cost_log is not None:
            record(cost_log, response, purpose="classify")
        last_raw = response.text or ""
        if last_raw.strip():
            try:
                return parse_response(last_raw)
            except ValueError as e:
                last_err = e
                continue
    if last_err is not None:
        raise last_err
    raise ValueError(
        f"LLM returned empty text on all {max_attempts} attempts. "
        f"Last raw: {last_raw!r}"
    )


def parse_response(text: str) -> Classification:
    cleaned = _strip_markdown_fence(text.strip())
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError(f"LLM did not return valid JSON. Raw text: {text[:200]!r}") from e
    return Classification(
        category=str(data.get("category", "other")),
        reason=str(data.get("reason", "")),
        confidence=float(data.get("confidence", 0.0)),
    )


def _render_template(template: str, **fields: str) -> str:
    """
    Replace {fieldname} placeholders in template with values, without using
    str.format() so that other braces in the template (like JSON examples) or
    in user-supplied text are preserved literally.
    """
    out = template
    for k, v in fields.items():
        out = out.replace("{" + k + "}", str(v))
    return out


def _strip_markdown_fence(text: str) -> str:
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()
