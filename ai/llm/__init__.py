"""Совместимый фасад LLM-слоя (клиент, breaker, probe, журнал, типы).

Реализация разделена по ответственностям:

- ``types.py`` — ``ChatResult``, ``ChatModel``, исключения;
- ``breaker.py`` — ``CircuitBreaker``;
- ``probe.py`` — заголовки и проверка доступности LLM (TTL-кэш);
- ``journal.py`` — JSONL-журнал запросов с ротацией и редакцией ключа;
- ``client.py`` — ``LlmClient`` (AsyncOpenAI + ретраи + breaker).
"""

from .breaker import CircuitBreaker, _CircuitBreaker
from .client import LlmClient, _classify_error
from .journal import LlmRequestJournal
from .probe import (
    OPENCODE_USER_AGENT,
    build_headers,
    cached_llm_status,
    probe_llm,
)
from .types import ChatModel, ChatResult, LlmClientError, LlmUnavailable

__all__ = [
    "ChatModel",
    "ChatResult",
    "CircuitBreaker",
    "LlmClient",
    "LlmClientError",
    "LlmRequestJournal",
    "LlmUnavailable",
    "OPENCODE_USER_AGENT",
    "_CircuitBreaker",
    "_classify_error",
    "build_headers",
    "cached_llm_status",
    "probe_llm",
]
