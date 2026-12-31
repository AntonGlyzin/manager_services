"""Доменный слой: правила и исключения без зависимости от FastAPI/БД."""

from .errors import (
    ConflictError,
    DomainError,
    NotFoundError,
    ValidationError,
)

__all__ = [
    "ConflictError",
    "DomainError",
    "NotFoundError",
    "ValidationError",
]
