"""Пример пользовательского инструмента агента (не загружается из-за «_»).

Чтобы включить: скопируйте файл под именем без ведущего подчёркивания
(например, ``my_tool.py``) и перезапустите менеджер/AI Worker. Подробнее —
README.md в этой же папке.
"""

from __future__ import annotations

from sqlalchemy import func, select

from ai.tools.base import AgentTool, _dumps
from db.models import Service


class ExampleServiceCountTool(AgentTool):
    """Пример безопасного read-only инструмента: считает сервисы в менеджере."""

    name = "example_service_count"
    category = "diagnostics"
    description = (
        "Возвращает количество сервисов, зарегистрированных в менеджере. "
        "Пример пользовательского инструмента; параметров не требует."
    )
    description_en = (
        "Returns the number of services registered in the manager. "
        "An example custom tool; takes no parameters."
    )
    parameters = {
        "type": "object",
        "properties": {},
        "required": [],
    }

    async def run(self) -> str:
        count = await self.ctx.session.scalar(select(func.count(Service.id))) or 0
        return _dumps({"services_total": int(count)})
