"""Очередь инцидентов AI Worker: атомарный claim, requeue, heartbeat."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from db.repositories import IncidentRepository
from db.session import SessionLocal


class IncidentQueue:
    """Операции очереди инцидентов (сессия на операцию, SQL — в репозитории)."""

    def __init__(self, session_factory=SessionLocal) -> None:
        self._session_factory = session_factory

    async def claim_next(
        self, worker_id: str, now: Optional[datetime] = None
    ) -> Optional[int]:
        """Атомарно забрать следующий готовый ``pending``-инцидент."""
        async with self._session_factory() as session:
            return await IncidentRepository(session).claim_next(worker_id, now=now)

    async def requeue_stale(
        self,
        lease_seconds: int,
        max_attempts: int,
        now: Optional[datetime] = None,
    ) -> int:
        """Вернуть в очередь/закрыть инциденты с истёкшим lease."""
        async with self._session_factory() as session:
            return await IncidentRepository(session).requeue_stale(
                lease_seconds, max_attempts, now=now
            )

    async def requeue_failed_llm(self, *, include_rejected: bool = True) -> int:
        """Вернуть в очередь failed-инциденты с ошибками LLM.

        ``include_rejected=True`` используется при старте воркера (смена
        настроек/ключа перезапускает воркер); ``False`` — при восстановлении
        доступности LLM, чтобы не повторять 400/401/403 бесконечно.
        """
        async with self._session_factory() as session:
            return await IncidentRepository(session).requeue_failed_llm(
                include_rejected=include_rejected
            )

    async def heartbeat(
        self,
        incident_id: int,
        worker_id: str,
        now: Optional[datetime] = None,
    ) -> bool:
        """Продлить lease инцидента, пока агент работает."""
        async with self._session_factory() as session:
            return await IncidentRepository(session).heartbeat(
                incident_id, worker_id, now=now
            )
