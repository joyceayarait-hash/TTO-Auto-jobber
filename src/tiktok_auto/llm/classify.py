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
) -> Classification:
    user = _render_template(
        template,
        project_name=project_name or "",
        brand=brand or "",
        description=description or "",
        tiktok_category=tiktok_category or "",
    )
    response = provider.complete(
        system="You output strict JSON only. No prose, no markdown.",
        user=user,
        max_tokens=max_tokens,
    )
    if cost_log is not None:
        record(cost_log, response, purpose="classify")
    return parse_response(response.text)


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
