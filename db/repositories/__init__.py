"""Репозитории: SQL-запросы и транзакции, скрытые от прикладного слоя."""

from .incidents import IncidentRepository
from .services import ServiceRepository

__all__ = ["IncidentRepository", "ServiceRepository"]
