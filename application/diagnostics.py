"""Запрос дополнительной диагностики (снимка логов) у push-клиента.

Менеджер не может сам подключиться к push-сервису, поэтому запрос передаётся
через ответ на уже существующие запросы клиента (POST /api/heartbeat и
POST /api/services/<name>/logs). Клиент видит ``diagnostics: {id, lines}``,
отправляет последние строки из локального кольцевого буфера на
``POST /api/services/<name>/diagnostics``; менеджер сохраняет снимок в
``logs/<name>.snapshot.log`` для AI-инструмента ``get_recent_logs``.
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Dict, Optional

DEFAULT_SNAPSHOT_LINES = 200
REQUEST_TTL_SECONDS = 120.0


class DiagnosticsBroker:
    """Потокобезопасный реестр ожидающих запросов диагностики по сервисам."""

    def __init__(self, ttl_seconds: float = REQUEST_TTL_SECONDS) -> None:
        self._ttl = max(1.0, float(ttl_seconds))
        self._lock = threading.Lock()
        self._requests: Dict[str, dict] = {}

    def _cleanup_locked(self, now: float) -> None:
        expired = [
            name
            for name, req in self._requests.items()
            if now - float(req.get("created_at", 0)) > self._ttl
        ]
        for name in expired:
            self._requests.pop(name, None)

    def request(
        self, service_name: str, lines: int = DEFAULT_SNAPSHOT_LINES
    ) -> dict:
        """Создать (или обновить) запрос снимка и вернуть его описание."""
        lines = max(1, min(int(lines), 1000))
        now = time.monotonic()
        with self._lock:
            self._cleanup_locked(now)
            req = self._requests.get(service_name)
            if req is None:
                req = {
                    "id": uuid.uuid4().hex[:12],
                    "lines": lines,
                    "created_at": now,
                }
                self._requests[service_name] = req
            else:
                req["lines"] = max(int(req.get("lines", 0)), lines)
            return {"id": req["id"], "lines": int(req["lines"])}

    def peek(self, service_name: str) -> Optional[dict]:
        """Вернуть актуальный запрос для передачи клиенту (без снятия)."""
        now = time.monotonic()
        with self._lock:
            self._cleanup_locked(now)
            req = self._requests.get(service_name)
            if req is None:
                return None
            return {"id": req["id"], "lines": int(req["lines"])}

    def complete(self, service_name: str, request_id: Optional[str] = None) -> bool:
        """Закрыть запрос после получения снимка (проверяет id, если задан)."""
        with self._lock:
            req = self._requests.get(service_name)
            if req is None:
                return False
            if request_id and str(req.get("id")) != str(request_id):
                return False
            self._requests.pop(service_name, None)
            return True

    def clear(self) -> None:
        """Сбросить все запросы (используется в тестах/при остановке)."""
        with self._lock:
            self._requests.clear()


diagnostics_broker = DiagnosticsBroker()
