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
    # Локализация для интерфейса и LLM: если description_en не задан,
    # используется description (обратная совместимость с внешними инструментами).
    description_en: str = ""
    # Полная EN-схема параметров (опционально) или точечный перевод описаний.
    parameters_en: Optional[dict] = None
    param_descriptions_en: dict = {}
    parameters: dict = {"type": "object", "properties": {}, "required": []}
    # Где выполнять run(): inprocess (как встроенные, в AI Worker) или process
    # (отдельный процесс с жёстким таймаутом; по умолчанию для внешних ai_tools).
    isolation: str = "inprocess"
    # Нужен ли инструменту RAG-конвейер в ToolContext.rag (для ручного запуска
    # из веб-консоли, где RAG грузится лениво только под такие инструменты).
    requires_rag: bool = False

    def __init__(self, ctx: ToolContext):
        self.ctx = ctx

    @abstractmethod
    async def run(self, **kwargs) -> str:
        """Выполнить инструмент и вернуть строку (обычно JSON)."""

    @classmethod
    def _is_en(cls, lang: Optional[str]) -> bool:
        return str(lang or "ru").strip().lower().startswith("en")

    @classmethod
    def localized_description(cls, lang: Optional[str] = "ru") -> str:
        """Описание инструмента на выбранном языке (fallback на RU)."""
        if cls._is_en(lang) and cls.description_en:
            return cls.description_en
        return cls.description

    @classmethod
    def localized_parameters(cls, lang: Optional[str] = "ru") -> dict:
        """JSON-схема параметров с локализованными описаниями."""
        if not cls._is_en(lang):
            return cls.parameters
        if cls.parameters_en:
            return cls.parameters_en
        overrides = cls.param_descriptions_en or {}
        if not overrides:
            return cls.parameters
        params = dict(cls.parameters)
        properties = {}
        for pname, prop in (cls.parameters.get("properties") or {}).items():
            item = dict(prop)
            if pname in overrides:
                item["description"] = overrides[pname]
            properties[pname] = item
        params["properties"] = properties
        return params

    def schema(self, lang: Optional[str] = "ru") -> dict:
        """Схема в формате OpenAI tools (её видит модель)."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": type(self).localized_description(lang),
                "parameters": type(self).localized_parameters(lang),
            },
        }

    @classmethod
    def enabled(cls, ctx: Optional[ToolContext] = None) -> bool:
        """Включён ли инструмент в текущем контексте."""
        return True

    @classmethod
    def metadata(cls, ctx: Optional[ToolContext] = None, lang: Optional[str] = "ru") -> dict:
        """Описание инструмента для веб-интерфейса (каталог инструментов)."""
        return {
            "name": cls.name,
            "category": cls.category,
            "description": cls.localized_description(lang),
            "parameters": cls.localized_parameters(lang),
            "enabled": cls.enabled(ctx),
        }
