"""Доменные исключения приложения.

Прикладной слой бросает эти исключения, не зная про HTTP; веб-слой
преобразует их в HTTP-ответы (см. ``web/errors.py``).
"""

from __future__ import annotations

from typing import Any, Optional


class DomainError(Exception):
    """Базовая ошибка бизнес-операции."""

    def __init__(self, message: str, *, detail: Any = None) -> None:
        super().__init__(message)
        self.detail = detail


class ValidationError(DomainError):
    """Некорректные входные данные (HTTP 400)."""


class NotFoundError(DomainError):
    """Запрошенная сущность не найдена (HTTP 404)."""


class ConflictError(DomainError):
    """Конфликт состояния/уникальности (HTTP 409)."""

    def __init__(self, message: str, *, detail: Optional[Any] = None) -> None:
        super().__init__(message, detail=detail)
