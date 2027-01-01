"""Прикладной сервис инцидентов: создание, чтение, подсказки."""

from __future__ import annotations

import asyncio
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Incident, Service
from db.repositories import IncidentRepository
from domain.errors import ConflictError, NotFoundError

from .diagnostics import diagnostics_broker
from .knowledge import incident_suggestions


class IncidentService:
    """Варианты использования вокруг очереди инцидентов (без ИИ)."""

    def __init__(self, session: AsyncSession, notifier=None) -> None:
        self.repo = IncidentRepository(session)
        self._notifier = notifier

    async def list(
        self, *, status: Optional[str] = None, limit: int = 50
    ) -> list[Incident]:
        return await self.repo.list(status=status, limit=limit)

    async def get(self, incident_id: int) -> Incident:
        incident = await self.repo.get(incident_id)
        if incident is None:
            raise NotFoundError("incident not found")
        return incident

    async def create(self, service_name: str, summary: str) -> tuple[Incident, Service]:
        """Создать ``pending``-инцидент, если сервис существует."""
        svc = await self.repo.get_service_by_name(service_name)
        if svc is None:
            raise NotFoundError(f"service '{service_name}' not found")
        incident = await self.repo.create(svc.id, summary, status="pending")
        if (svc.mode or "managed") == "push":
            try:
                diagnostics_broker.request(svc.name)
            except Exception:  # noqa: BLE001
                pass
        if self._notifier is not None:
            try:
                await asyncio.to_thread(
                    self._notifier.notify_incident_created,
                    incident.id,
                    svc.name,
                    summary,
                )
            except Exception:  # noqa: BLE001 — уведомление не ломает создание инцидента
                pass
        return incident, svc

    async def retry(self, incident_id: int) -> Incident:
        """Перезапустить анализ failed-инцидента (сброс в pending)."""
        incident = await self.get(incident_id)
        if incident.status in ("pending", "analyzing"):
            raise ConflictError("инцидент уже в очереди или анализируется")
        if incident.status != "failed":
            raise ConflictError("перезапустить можно только failed-инцидент")
        await self.repo.reset_for_retry(incident_id)
        return await self.get(incident_id)

    async def suggestions(self, service_id: int) -> tuple[str, list[dict]]:
        """Подсказки для тестового инцидента по сервису."""
        svc = await self.repo.get_service(service_id)
        if svc is None:
            raise NotFoundError("service not found")
        return svc.name, incident_suggestions(svc.name)
