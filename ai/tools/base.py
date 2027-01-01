"""Базовые классы инструментов агента (tool calling, один инструмент — один файл)."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from db.repositories import ServiceRepository


@dataclass
class ToolContext:
    """Что доступно инструментам: сессия БД, каталог логов, RAG, флаг рестарта."""

    session: AsyncSession
    logs_dir: Path
    rag: Any = None
    allow_restart: bool = False
    incident_id: Optional[int] = None


def dumps(obj: Any) -> str:
    """JSON-ответ инструмента (кириллица как есть, даты через str)."""
    return json.dumps(obj, ensure_ascii=False, default=str)


# Историческое имя (используется встроенными инструментами).
_dumps = dumps


async def get_service(session: AsyncSession, name: str):
    """Сервис по имени через репозиторий (без SQL в инструментах)."""
    return await ServiceRepository(session).get_by_name(name)


_get_service = get_service


class AgentTool(ABC):
    """Базовый класс инструмента агента (экземпляр привязан к ``ToolContext``)."""

    name: str = ""
    category: str = "diagnostics"
    description: str = ""
    parameters: dict = {"type": "object", "properties": {}, "required": []}
    # Где выполнять run(): inprocess (как встроенные, в AI Worker) или process
    # (отдельный процесс с жёстким таймаутом; по умолчанию для внешних ai_tools).
    isolation: str = "inprocess"

    def __init__(self, ctx: ToolContext):
        self.ctx = ctx

    @abstractmethod
    async def run(self, **kwargs) -> str:
        """Выполнить инструмент и вернуть строку (обычно JSON)."""

    def schema(self) -> dict:
        """Схема в формате OpenAI tools (её видит модель)."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    @classmethod
    def enabled(cls, ctx: Optional[ToolContext] = None) -> bool:
        """Включён ли инструмент в текущем контексте."""
        return True

    @classmethod
    def metadata(cls, ctx: Optional[ToolContext] = None) -> dict:
        """Описание инструмента для веб-интерфейса (каталог инструментов)."""
        return {
            "name": cls.name,
            "category": cls.category,
            "description": cls.description,
            "parameters": cls.parameters,
            "enabled": cls.enabled(ctx),
        }
