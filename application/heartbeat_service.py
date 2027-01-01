"""Приём heartbeat/статистики от внешних push-сервисов."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from db.repositories import ServiceRepository
from domain.errors import NotFoundError

from .diagnostics import diagnostics_broker


class HeartbeatService:
    """POST /api/services/<name>/heartbeat: статус, время, статистика сервиса."""

    def __init__(self, session: AsyncSession, notifier=None) -> None:
        self.repo = ServiceRepository(session)
        self._notifier = notifier

    async def record(
        self, service_name: str, payload: Optional[Dict[str, Any]] = None
    ) -> dict:
        svc = await self.repo.get_by_name(service_name)
        if svc is None:
            raise NotFoundError(f"service '{service_name}' not found")
        old_status = svc.status or "unknown"
        updated = await self.repo.apply_heartbeat(
            svc, payload or {}, now=datetime.now(timezone.utc)
        )
        if (
            self._notifier is not None
            and old_status in ("offline", "errored")
        ):
            try:
                await asyncio.to_thread(
                    self._notifier.notify_service_status,
                    service_name,
                    old_status,
                    "online",
                )
            except Exception:  # noqa: BLE001
                pass
        result = {
            "ok": True,
            "service": service_name,
            "status": updated.status if updated else "online",
        }
        try:
            diagnostics = diagnostics_broker.peek(service_name)
        except Exception:  # noqa: BLE001
            diagnostics = None
        if diagnostics:
            result["diagnostics"] = diagnostics
        return result
