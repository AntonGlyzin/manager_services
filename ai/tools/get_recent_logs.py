"""Инструмент: последние записи логов сервиса (JSONL) с фильтром по уровню."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from pathlib import Path

from app_validation import is_valid_service_name, safe_log_path

from .base import AgentTool, _dumps, _get_service

_LEVEL_RANK = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
_MAX_LOG_LINE_CHARS = 500


def _read_logs(logs_dir: Path, service_name: str, limit: int, min_level: str) -> list[dict]:
    """Прочитать последние JSONL-записи логов сервиса с фильтром по уровню.

    Имя сервиса валидируется, путь нормализуется и не выходит за ``logs_dir``;
    файл читается только хвостом (``deque(maxlen=2000)``), длина сообщений
    ограничена, чтобы не раздувать контекст LLM.
    """
    if not is_valid_service_name(service_name):
        return []
    threshold = _LEVEL_RANK.get(min_level.upper(), 0)
    records: list[dict] = []
    seen: set[tuple] = set()
    # out/err — присланные логи, snapshot — последние логи с клиента по
    # запросу при инциденте (включая INFO/WARNING до фильтрации).
    for stream in ("out", "err", "snapshot"):
        try:
            path = safe_log_path(logs_dir, service_name, stream)
        except ValueError:
            continue
        if not path.exists():
            continue
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                lines = deque(fh, maxlen=2000)
        except OSError:
            continue
        for line in lines:
            try:
                rec = json.loads(line.replace("\x00", ""))
            except json.JSONDecodeError:
                continue
            lvl = str(rec.get("level", "INFO")).upper()
            if _LEVEL_RANK.get(lvl, 0) < threshold:
                continue
            msg = str(rec.get("msg", ""))
            if len(msg) > _MAX_LOG_LINE_CHARS:
                msg = msg[:_MAX_LOG_LINE_CHARS] + "…"
            key = (rec.get("ts"), lvl, msg)
            if key in seen:
                continue
            seen.add(key)
            records.append(
                {"ts": rec.get("ts"), "level": rec.get("level"), "msg": msg}
            )
    records.sort(key=lambda item: str(item.get("ts") or ""))
    return records[-limit:]


class GetRecentLogsTool(AgentTool):
    """Последние записи логов сервиса (JSONL) с фильтром по уровню."""

    name = "get_recent_logs"
    category = "logs"
    description = (
        "Возвращает последние записи логов сервиса (JSONL) с фильтром по "
        "минимальному уровню (DEBUG/INFO/WARNING/ERROR). Включает снимок "
        "последних логов, запрошенный у push-клиента при инциденте, чтобы "
        "увидеть ошибку и контекст, что ей предшествовал."
    )
    description_en = (
        "Returns recent service log records (JSONL) filtered by minimum level "
        "(DEBUG/INFO/WARNING/ERROR). Includes the latest log snapshot requested "
        "from a push client on incident to see the error and preceding context."
    )
    param_descriptions_en = {
        "service_name": "Service name, e.g. svc_payments",
        "limit": "How many recent records to return (1-50)",
        "min_level": "Minimum level",
    }
    parameters = {
        "type": "object",
        "properties": {
            "service_name": {
                "type": "string",
                "description": "Имя сервиса, например svc_payments",
            },
            "limit": {
                "type": "integer",
                "description": "Сколько последних записей вернуть (1-50)",
                "default": 20,
            },
            "min_level": {
                "type": "string",
                "enum": ["DEBUG", "INFO", "WARNING", "ERROR"],
                "description": "Минимальный уровень",
                "default": "INFO",
            },
        },
        "required": ["service_name"],
    }

    async def run(
        self, service_name: str, limit: int = 20, min_level: str = "INFO"
    ) -> str:
        # Сервис должен быть зарегистрирован в БД — это заодно исключает
        # подстановку произвольных имён/путей из tool call модели.
        svc = await _get_service(self.ctx.session, service_name)
        if svc is None:
            return _dumps({"error": f"service '{service_name}' not found"})
        logs = await asyncio.to_thread(
            _read_logs,
            self.ctx.logs_dir,
            service_name,
            max(1, min(int(limit), 50)),
            min_level,
        )
        return _dumps(
            {
                "service": service_name,
                "min_level": min_level,
                "count": len(logs),
                "logs": logs,
            }
        )
