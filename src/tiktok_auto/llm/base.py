from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    model: str
    provider: str


class LLMProvider(Protocol):
    name: str

    def complete(self, system: str, user: str, max_tokens: int = 256) -> LLMResponse: ...
