"""Клиент локальной LLM (OpenAI-совместимый API ``llama-server``).

Помимо самого вызова:
- **таймаут** — задаётся в клиенте ``openai``;
- **circuit breaker** — после N подряд ошибок перестаём дёргать сервер на
  ``cooldown`` секунд (защита от зависания LLM, п.3/п.8 решения);
- **журнал** каждого запроса в JSONL (``data/ai_requests.jsonl``): запрос,
  ответ, токены — аудит и основа будущего датасета (п.3).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from .config import AiConfig


class LlmUnavailable(RuntimeError):
    """LLM недоступна: сеть, таймаут или открытый circuit breaker."""


@dataclass
class ChatResult:
    """Ответ модели на один шаг диалога."""

    content: str
    tool_calls: list[dict]
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class _CircuitBreaker:
    """Простейший предохранитель: N ошибок подряд → пауза на cooldown."""

    def __init__(self, threshold: int, cooldown: float):
        self.threshold = threshold
        self.cooldown = cooldown
        self.failures = 0
        self.opened_until = 0.0

    def check(self) -> None:
        if self.opened_until and time.monotonic() < self.opened_until:
            raise LlmUnavailable("circuit breaker is open")

    def success(self) -> None:
        self.failures = 0
        self.opened_until = 0.0

    def failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_until = time.monotonic() + self.cooldown


class LlmClient:
    """Обёртка над ``openai.OpenAI`` для чата с локальной моделью."""

    def __init__(self, config: AiConfig):
        from openai import OpenAI

        self.config = config
        self._client = OpenAI(
            base_url=config.llm_base_url,
            api_key=config.llm_api_key,
            timeout=config.llm_timeout,
        )
        self._breaker = _CircuitBreaker(
            config.circuit_threshold, config.circuit_cooldown
        )

    def chat(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        *,
        meta: Optional[dict] = None,
    ) -> ChatResult:
        """Один шаг диалога: отправить сообщения (+схемы инструментов), получить ответ."""
        self._breaker.check()
        started = time.monotonic()
        try:
            kwargs: dict[str, Any] = {
                "model": self.config.llm_model,
                "messages": messages,
                "temperature": self.config.llm_temperature,
            }
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = "auto"
            resp = self._client.chat.completions.create(**kwargs)
        except Exception as exc:  # сеть, таймаут, 5xx
            self._breaker.failure()
            self._log(messages, None, started, meta, error=str(exc))
            raise LlmUnavailable(f"LLM request failed: {exc}") from exc

        self._breaker.success()
        msg = resp.choices[0].message
        tool_calls = [
            {
                "id": tc.id,
                "name": tc.function.name,
                "arguments": tc.function.arguments,
            }
            for tc in (msg.tool_calls or [])
        ]
        usage = resp.usage
        result = ChatResult(
            content=msg.content or "",
            tool_calls=tool_calls,
            prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
            total_tokens=getattr(usage, "total_tokens", 0) or 0,
        )
        self._log(messages, result, started, meta, error=None)
        return result

    def _log(
        self,
        messages: list[dict],
        result: Optional[ChatResult],
        started: float,
        meta: Optional[dict],
        error: Optional[str],
    ) -> None:
        """Записать запрос и ответ в JSONL-журнал."""
        rec: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "model": self.config.llm_model,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "meta": meta or {},
            "messages": messages,
            "error": error,
            "response": None,
        }
        if result is not None:
            rec["response"] = {
                "content": result.content,
                "tool_calls": result.tool_calls,
            }
            rec["tokens"] = {
                "prompt": result.prompt_tokens,
                "completion": result.completion_tokens,
                "total": result.total_tokens,
            }
        path = self.config.requests_log
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
