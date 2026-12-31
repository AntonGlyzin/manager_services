"""Инструменты агента: совместимый фасад + автоподключение.

Один инструмент — один файл рядом (``get_service_status.py`` и т.д.).
Пользователь может добавить свой класс-наследник ``AgentTool`` в
``ai/tools/`` (в исходниках) или во внешний каталог ``ai_tools/`` рядом с
exe/проектом — он подхватится при старте.
"""

from .base import AgentTool, ToolContext, dumps
from .get_recent_logs import GetRecentLogsTool
from .get_restart_history import GetRestartHistoryTool
from .get_service_status import GetServiceStatusTool
from .registry import (
    TOOL_CLASSES,
    build_tools,
    describe_tools,
    discover_tools,
    tool_classes,
)
from .restart_service import RestartServiceTool
from .search_similar_incidents import SearchSimilarIncidentsTool

__all__ = [
    "AgentTool",
    "GetRecentLogsTool",
    "GetRestartHistoryTool",
    "GetServiceStatusTool",
    "RestartServiceTool",
    "SearchSimilarIncidentsTool",
    "TOOL_CLASSES",
    "ToolContext",
    "build_tools",
    "describe_tools",
    "discover_tools",
    "dumps",
    "tool_classes",
]
