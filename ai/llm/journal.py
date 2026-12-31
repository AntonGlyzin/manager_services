"""JSONL-журнал запросов и ответов LLM (ротация + редакция секретов)."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

from ..config import AiConfig
from .types import ChatResult

_default_lock = threading.Lock()


class LlmRequestJournal:
    """Пишет запрос/ответ модели в JSONL, редактирует API-ключ и ротирует файл."""

    def __init__(self, config: AiConfig, *, lock: Optional[threading.Lock] = None) -> None:
        self.config = config
        self._lock = lock if lock is not None else _default_lock

    def write(
        self,
        messages: list[dict],
        result: Optional[ChatResult],
        started: float,
        meta: Optional[dict],
        error: Optional[str],
    ) -> None:
        """Записать запрос и ответ в JSONL-журнал (с ротацией и редакцией ключа)."""
        rec: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "provider": self.config.llm_provider,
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
        line = json.dumps(rec, ensure_ascii=False, default=str)
        api_key = self.config.llm_api_key or ""
        if len(api_key) >= 8:
            line = line.replace(api_key, "***")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                max_bytes = int(self.config.requests_log_max_bytes or 0)
                if max_bytes > 0 and path.exists():
                    try:
                        if path.stat().st_size >= max_bytes:
                            rotated = path.with_suffix(path.suffix + ".1")
                            os.replace(path, rotated)
                    except OSError:
                        pass
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        except OSError:
            pass
