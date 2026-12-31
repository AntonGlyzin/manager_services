"""Прикладной сервис каталога инструментов агента (для API и страницы /tools)."""

from __future__ import annotations

from typing import List, Optional

from ai.tools import describe_tools
from app_config import get_settings_store
from settings.store import SettingsStore


class ToolCatalog:
    """Каталог инструментов с учётом текущих разрешений (restart_service)."""

    def __init__(self, settings_store: Optional[SettingsStore] = None) -> None:
        self.store = settings_store if settings_store is not None else get_settings_store()

    def allow_restart(self) -> bool:
        return self.store.flag("ALLOW_RESTART", "0")

    def list_tools(self) -> List[dict]:
        allow_restart = self.allow_restart()
        items = describe_tools(None)
        for item in items:
            if item["name"] == "restart_service":
                item["enabled"] = allow_restart
        return items

    def page_context(self) -> dict:
        """Контекст для страницы /tools."""
        return {"tools": self.list_tools(), "allow_restart": self.allow_restart()}
