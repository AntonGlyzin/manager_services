"""Общий контракт бэкенда процессов (Strategy/Adapter)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List


class ProcessBackend(ABC):
    """Источник процессов и операций над ними (managed или pm2)."""

    name: str = ""

    @abstractmethod
    def available(self) -> bool:
        """Доступен ли бэкенд в текущем окружении."""

    @abstractmethod
    def list_processes(self) -> List[dict]:
        """Нормализованный список процессов бэкенда."""
