"""Типы LLM-слоя: исключения, результат шага, протокол модели."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol


class LlmUnavailable(RuntimeError):
    """LLM недоступна: сеть, таймаут, 5xx/429 или открытый circuit breaker."""


class LlmClientError(RuntimeError):
    """Неисправимый ответ API (400/401/403 и т.п.) — ретраи не помогут."""


@dataclass
class ChatResult:
    """Ответ модели на один шаг диалога."""

    content: str
    tool_calls: list[dict]
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ChatModel(Protocol):
    """Абстракция LLM для агента (позволяет подменять клиент в тестах)."""

    async def chat(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        *,
        meta: Optional[dict] = None,
    ) -> ChatResult:
        ...
