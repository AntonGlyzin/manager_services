"""Репозиторий инцидентов: чтение API-выборок, очередь воркера (lease/fencing)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from db.models import AiAnalysis, Incident, RestartHistory, Service


class IncidentRepository:
    """Выборки инцидентов, атомарная очередь claim/lease/fencing и анализы."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- выборки API/дашборда ---
    async def list(self, *, status: Optional[str] = None, limit: int = 50) -> List[Incident]:
        """Последние инциденты (новые первыми) с сервисом и анализами."""
        stmt = (
            select(Incident)
            .options(selectinload(Incident.service), selectinload(Incident.analyses))
            .order_by(Incident.id.desc())
            .limit(max(1, min(int(limit), 200)))
        )
        if status:
            stmt = stmt.where(Incident.status == status)
        return list((await self.session.scalars(stmt)).all())

    async def get(self, incident_id: int) -> Optional[Incident]:
        """Инцидент по id с сервисом и анализами."""
        stmt = (
            select(Incident)
            .options(selectinload(Incident.service), selectinload(Incident.analyses))
            .where(Incident.id == incident_id)
        )
        return await self.session.scalar(stmt)

    async def get_service_by_name(self, name: str) -> Optional[Service]:
        """Сервис по имени (для создания инцидента)."""
        return await self.session.scalar(select(Service).where(Service.name == name))

    async def get_service(self, service_id: int) -> Optional[Service]:
        """Сервис по id."""
        return await self.session.get(Service, service_id)

    async def create(self, service_id: int, summary: str, status: str = "pending") -> Incident:
        """Создать инцидент и зафиксировать транзакцию."""
        incident = Incident(service_id=service_id, summary=summary, status=status)
        self.session.add(incident)
        await self.session.commit()
        await self.session.refresh(incident)
        return incident

    async def latest_for_service(self, service_id: int) -> Optional[Incident]:
        """Последний инцидент сервиса (для инструмента статуса)."""
        return await self.session.scalar(
            select(Incident)
            .where(Incident.service_id == service_id)
            .order_by(Incident.id.desc())
            .limit(1)
        )

    async def restart_history_for_service(
        self, service_id: int, limit: int = 10
    ) -> List[RestartHistory]:
        """История перезапусков сервиса (новые первыми)."""
        rows = await self.session.scalars(
            select(RestartHistory)
            .where(RestartHistory.service_id == service_id)
            .order_by(RestartHistory.restarted_at.desc())
            .limit(max(1, min(int(limit), 50)))
        )
        return list(rows.all())

    # --- очередь AI Worker: claim / lease / fencing ---
    async def claim_next(
        self, worker_id: str, now: Optional[datetime] = None
    ) -> Optional[int]:
        """Атомарно забрать самый старый готовый ``pending``-инцидент.

        Compare-and-swap через ``UPDATE ... WHERE status='pending'``: если два
        воркера выбрали один id, commit пройдёт только у одного (rowcount == 1).
        """
        now = now or datetime.now(timezone.utc)
        candidate = await self.session.scalar(
            select(Incident.id)
            .where(Incident.status == "pending")
            .where(
                or_(
                    Incident.next_retry_at.is_(None),
                    Incident.next_retry_at <= now,
                )
            )
            .order_by(Incident.id)
            .limit(1)
        )
        if candidate is None:
            return None
        result = await self.session.execute(
            update(Incident)
            .where(Incident.id == candidate, Incident.status == "pending")
            .values(
                status="analyzing",
                claimed_by=worker_id,
                claimed_at=now,
                attempts=Incident.attempts + 1,
            )
        )
        await self.session.commit()
        return candidate if (result.rowcount or 0) == 1 else None

    async def requeue_stale(
        self,
        lease_seconds: int,
        max_attempts: int,
        now: Optional[datetime] = None,
    ) -> int:
        """Вернуть в очередь (или закрыть) инциденты с истёкшим lease."""
        now = now or datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=max(1, int(lease_seconds)))
        stale = and_(
            Incident.status == "analyzing",
            or_(Incident.claimed_at.is_(None), Incident.claimed_at < cutoff),
        )
        dead = await self.session.execute(
            update(Incident)
            .where(stale, Incident.attempts >= max(1, int(max_attempts)))
            .values(
                status="failed",
                claimed_by=None,
                claimed_at=None,
                resolved_at=now,
                last_error="lease expired: max attempts reached",
            )
        )
        requeued = await self.session.execute(
            update(Incident)
            .where(stale, Incident.attempts < max(1, int(max_attempts)))
            .values(
                status="pending",
                claimed_by=None,
                claimed_at=None,
                next_retry_at=now,
            )
        )
        await self.session.commit()
        return int(dead.rowcount or 0) + int(requeued.rowcount or 0)

    async def fenced_update(
        self,
        incident_id: int,
        worker_id: str,
        values: Dict[str, Any],
    ) -> bool:
        """Обновить инцидент, только если lease всё ещё принадлежит воркеру.

        Транзакция остаётся незакоммиченной (вызывающий добавляет анализ и
        коммитит); при потерянном lease делаем rollback и возвращаем False.
        """
        result = await self.session.execute(
            update(Incident)
            .where(
                Incident.id == incident_id,
                Incident.status == "analyzing",
                Incident.claimed_by == worker_id,
            )
            .values(**values)
        )
        if (result.rowcount or 0) != 1:
            await self.session.rollback()
            return False
        return True

    async def heartbeat(
        self,
        incident_id: int,
        worker_id: str,
        now: Optional[datetime] = None,
    ) -> bool:
        """Продлить lease инцидента (только для актуального владельца)."""
        now = now or datetime.now(timezone.utc)
        result = await self.session.execute(
            update(Incident)
            .where(
                Incident.id == incident_id,
                Incident.status == "analyzing",
                Incident.claimed_by == worker_id,
            )
            .values(claimed_at=now)
        )
        await self.session.commit()
        return (result.rowcount or 0) == 1

    async def get_claimed(
        self, incident_id: int, worker_id: str
    ) -> Optional[Tuple[Incident, Optional[Service]]]:
        """Инцидент и его сервис, если lease всё ещё наш; иначе None."""
        incident = await self.session.get(Incident, incident_id)
        if (
            incident is None
            or incident.status != "analyzing"
            or incident.claimed_by != worker_id
        ):
            return None
        service = await self.session.get(Service, incident.service_id)
        return incident, service

    async def commit(self) -> None:
        """Зафиксировать отложенные изменения сессии (например, fenced-update)."""
        await self.session.commit()

    async def save_analysis(self, analysis: AiAnalysis) -> AiAnalysis:
        """Сохранить результат работы ИИ (после fenced-обновления инцидента)."""
        self.session.add(analysis)
        await self.session.commit()
        return analysis

    async def reset_for_retry(self, incident_id: int) -> None:
        """Сбросить failed-инцидент в pending (очистить старые анализы)."""
        await self.session.execute(
            delete(AiAnalysis).where(AiAnalysis.incident_id == incident_id)
        )
        await self.session.execute(
            update(Incident)
            .where(Incident.id == incident_id)
            .values(
                status="pending",
                attempts=0,
                claimed_by=None,
                claimed_at=None,
                next_retry_at=None,
                last_error=None,
                resolved_at=None,
            )
        )
        await self.session.commit()

    async def requeue_failed_llm(self, *, include_rejected: bool = True) -> int:
        """Вернуть в очередь failed-инциденты, упавшие из-за LLM.

        ``LLM unavailable`` (сеть/таймаут/5xx/breaker) можно повторять
        автоматически при восстановлении LLM. ``LLM request rejected``
        (400/401/403 — ключ/модель) повторяем только при смене конфигурации
        (перезапуске воркера), чтобы не долбить API с неверным ключом.
        """
        markers = [Incident.last_error.like("LLM unavailable%")]
        if include_rejected:
            markers.append(Incident.last_error.like("LLM request rejected%"))
        ids = list(
            (
                await self.session.scalars(
                    select(Incident.id).where(
                        Incident.status == "failed",
                        or_(*markers),
                    )
                )
            ).all()
        )
        if not ids:
            return 0
        await self.session.execute(
            delete(AiAnalysis).where(AiAnalysis.incident_id.in_(ids))
        )
        result = await self.session.execute(
            update(Incident)
            .where(Incident.id.in_(ids), Incident.status == "failed")
            .values(
                status="pending",
                attempts=0,
                claimed_by=None,
                claimed_at=None,
                next_retry_at=None,
                last_error=None,
                resolved_at=None,
            )
        )
        await self.session.commit()
        return int(result.rowcount or 0)
