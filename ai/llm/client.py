"""Асинхронный клиент LLM (OpenAI-совместимый API) с ретраями и breaker."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

from ..config import AiConfig
from .breaker import CircuitBreaker
from .journal import LlmRequestJournal
from .probe import build_headers
from .types import ChatResult, LlmClientError, LlmUnavailable

_RETRYABLE_STATUSES = {408, 409, 425, 429, 500, 502, 503, 504}


def _classify_error(exc: BaseException) -> str:
    """Вернуть 'retryable' или 'client' (неисправимая ошибка запроса)."""
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        if status in _RETRYABLE_STATUSES or status >= 500:
            return "retryable"
        if 400 <= status < 500:
            return "client"
    name = type(exc).__name__
    if any(
        marker in name
        for marker in ("Timeout", "Connection", "RateLimit", "InternalServer", "RemoteProtocol")
    ):
        return "retryable"
    return "retryable"


class LlmClient:
    """Асинхронная обёртка над ``openai.AsyncOpenAI`` с ретраями и breaker."""

    def __init__(
        self,
        config: AiConfig,
        breaker: Optional[CircuitBreaker] = None,
        journal: Optional[LlmRequestJournal] = None,
    ):
        from openai import AsyncOpenAI, Timeout

        self.config = config
        headers = build_headers(config)
        timeout = Timeout(config.llm_timeout, connect=config.llm_connect_timeout)
        self._client = AsyncOpenAI(
            base_url=config.llm_base_url,
            # новые версии openai требуют непустой api_key уже в конструкторе;
            # при отсутствии ключа запросы всё равно получат 401 (LlmClientError)
            api_key=config.llm_api_key or "sk-not-configured",
            timeout=timeout,
            max_retries=0,
            default_headers=headers or None,
        )
        self._breaker = breaker or CircuitBreaker(
            config.circuit_threshold, config.circuit_cooldown
        )
        self._journal = journal or LlmRequestJournal(config)

    @property
    def breaker(self) -> CircuitBreaker:
        return self._breaker

    async def chat(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        *,
        meta: Optional[dict] = None,
    ) -> ChatResult:
        """Один шаг диалога с ретраями только для временных ошибок."""
        self._breaker.check()
        started = time.monotonic()
        max_retries = max(0, int(self.config.llm_max_retries))
        last_exc: Optional[BaseException] = None

        for attempt in range(max_retries + 1):
            try:
                kwargs: dict[str, Any] = {
                    "model": self.config.llm_model,
                    "messages": messages,
                    "temperature": self.config.llm_temperature,
                    "max_tokens": self.config.llm_max_output_tokens,
                }
                if tools:
                    kwargs["tools"] = tools
                    kwargs["tool_choice"] = "auto"
                resp = await self._client.chat.completions.create(**kwargs)
                break
            except Exception as exc:  # noqa: BLE001 — классифицируем ниже
                last_exc = exc
                kind = _classify_error(exc)
                if kind == "client":
                    # 400/401/403: ключ/модель/запрос неисправимы ретраем и
                    # не должны открывать breaker для остальных вызовов.
                    await asyncio.to_thread(
                        self._log, messages, None, started, meta, error=str(exc)
                    )
                    raise LlmClientError(f"LLM request rejected: {exc}") from exc
                if attempt < max_retries:
                    await asyncio.sleep(min(2 ** attempt, 8))
                    continue
                self._breaker.failure()
                await asyncio.to_thread(
                    self._log, messages, None, started, meta, error=str(exc)
                )
                raise LlmUnavailable(f"LLM request failed: {exc}") from exc
        else:  # pragma: no cover — цикл всегда завершается break/raise
            raise LlmUnavailable(f"LLM request failed: {last_exc}")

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
        await asyncio.to_thread(
            self._log, messages, result, started, meta, error=None
        )
        return result

    def _log(
        self,
        messages: list[dict],
        result: Optional[ChatResult],
        started: float,
        meta: Optional[dict],
        error: Optional[str],
    ) -> None:
        """Делегировать запись в журнал (совместимость приватного метода)."""
        self._journal.write(messages, result, started, meta, error)
