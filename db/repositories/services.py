"""Репозиторий сервисов (таблица ``services`` и связанные записи)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, List, Mapping, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import AiAnalysis, Incident, RestartHistory, Service


class ServiceRepository:
    """Доступ к сервисам: выборки, сохранение, каскадное удаление, статусы."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self) -> List[Service]:
        """Все сервисы в порядке id."""
        return list(
            (await self.session.scalars(select(Service).order_by(Service.id))).all()
        )

    async def get(self, service_id: int) -> Optional[Service]:
        """Сервис по id или None."""
        return await self.session.get(Service, service_id)

    async def get_by_name(self, name: str) -> Optional[Service]:
        """Сервис по уникальному имени или None."""
        return await self.session.scalar(select(Service).where(Service.name == name))

    async def name_taken(self, name: str, *, exclude_id: Optional[int] = None) -> bool:
        """Занято ли имя другим сервисом."""
        stmt = select(Service.id).where(Service.name == name)
        if exclude_id is not None:
            stmt = stmt.where(Service.id != exclude_id)
        return await self.session.scalar(stmt) is not None

    async def create(self, svc: Service) -> Service:
        """Добавить сервис и зафиксировать транзакцию."""
        self.session.add(svc)
        await self.session.commit()
        await self.session.refresh(svc)
        return svc

    async def save(self, svc: Service) -> Service:
        """Сохранить изменения сервиса."""
        await self.session.commit()
        await self.session.refresh(svc)
        return svc

    async def record_restart(
        self,
        svc: Service,
        *,
        incident_id: Optional[int] = None,
        reason: str = "",
        restarted_at: Optional[datetime] = None,
    ) -> RestartHistory:
        """Зафиксировать перезапуск сервиса (время + запись истории)."""
        now = restarted_at or datetime.now(timezone.utc)
        svc.last_restart_at = now
        entry = RestartHistory(
            service_id=svc.id,
            incident_id=incident_id,
            restarted_at=now,
            reason=reason,
        )
        self.session.add(entry)
        await self.session.commit()
        return entry

    async def delete_with_related(self, svc: Service) -> None:
        """Удалить сервис вместе с инцидентами, анализами и историей рестартов."""
        incident_ids = list(
            (
                await self.session.scalars(
                    select(Incident.id).where(Incident.service_id == svc.id)
                )
            ).all()
        )
        if incident_ids:
            await self.session.execute(
                delete(AiAnalysis).where(AiAnalysis.incident_id.in_(incident_ids))
            )
            await self.session.execute(
                delete(Incident).where(Incident.id.in_(incident_ids))
            )
        await self.session.execute(
            delete(RestartHistory).where(RestartHistory.service_id == svc.id)
        )
        await self.session.delete(svc)
        await self.session.commit()

    async def sync_process_status(
        self,
        name: str,
        status_value: str,
        *,
        restarted: bool = False,
        reason: str = "web console restart",
        mark_control: bool = False,
    ) -> None:
        """Синхронизировать статус сервиса в БД (и историю при рестарте).

        ``mark_control`` фиксирует ``last_control_at`` для окна тишины
        health-монитора после ручного управления push-сервисом.
        """
        svc = await self.get_by_name(name)
        if svc is None:
            return
        svc.status = "online" if status_value == "online" else status_value
        if mark_control:
            svc.last_control_at = datetime.now(timezone.utc)
        if restarted and status_value == "online":
            now = datetime.now(timezone.utc)
            svc.last_restart_at = now
            self.session.add(
                RestartHistory(service_id=svc.id, restarted_at=now, reason=reason)
            )
        await self.session.commit()

    async def apply_heartbeat(
        self,
        svc: Service,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        now: Optional[datetime] = None,
    ) -> Service:
        """Обновить уже загруженный сервис heartbeat'ом (один SELECT вместо двух)."""
        svc.last_heartbeat_at = now or datetime.now(timezone.utc)
        try:
            svc.heartbeat_payload = json.dumps(
                dict(payload or {}), ensure_ascii=False, default=str
            )[:4000]
        except Exception:  # noqa: BLE001
            svc.heartbeat_payload = "{}"
        svc.status = "online"
        await self.session.commit()
        return svc

    async def record_heartbeat(
        self,
        name: str,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        now: Optional[datetime] = None,
    ) -> Optional[Service]:
        """Зафиксировать heartbeat push-сервиса (статус online + payload)."""
        svc = await self.get_by_name(name)
        if svc is None:
            return None
        return await self.apply_heartbeat(svc, payload, now=now)

    async def sync_statuses(self, statuses: Mapping[str, str]) -> int:
        """Реконсилировать ``Service.status`` с фактическими статусами процессов.

        Обновляет только изменившиеся записи; возвращает число изменённых.
        """
        if not statuses:
            return 0
        changed = 0
        for svc in await self.list():
            actual = statuses.get(svc.name)
            if actual and svc.status != actual:
                svc.status = actual
                changed += 1
        if changed:
            await self.session.commit()
        return changed
