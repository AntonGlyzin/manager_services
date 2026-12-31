"""Реконсиляция статусов сервисов в БД с реальным состоянием процессов.

Фоновый наблюдатель периодически спрашивает у ``ProcessSupervisor`` статусы
сервисов (managed/pm2, включая падения), обновляет ``Service.status`` и при
аварийном переходе online → errored создаёт pending-инцидент (с cooldown) и
отправляет уведомления.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from typing import Optional

from app_config import get_settings_store
from db.repositories import IncidentRepository, ServiceRepository
from db.session import SessionLocal
from observability import capture_exception


class StatusReconciler:
    """Периодическая синхронизация статусов процессов с таблицей ``services``."""

    def __init__(
        self,
        process_manager,
        *,
        interval: float = 5.0,
        session_factory=SessionLocal,
        notifier=None,
        settings_store=None,
    ) -> None:
        self.manager = process_manager
        self.interval = max(0.5, float(interval))
        self._session_factory = session_factory
        self._notifier = notifier
        self._settings = settings_store if settings_store is not None else get_settings_store()
        self._last_incident: dict[str, float] = {}
        self._task: Optional[asyncio.Task] = None

    async def _notify_status(self, name: str, old: str, new: str) -> None:
        if self._notifier is None:
            return
        try:
            await asyncio.to_thread(self._notifier.notify_service_status, name, old, new)
        except Exception as exc:  # noqa: BLE001 — уведомление не ломает реконсиляцию
            capture_exception(exc)

    async def _notify_incident(self, incident: dict) -> None:
        if self._notifier is None:
            return
        try:
            await asyncio.to_thread(
                self._notifier.notify_incident_created,
                incident["id"],
                incident["service"],
                incident["summary"],
            )
        except Exception as exc:  # noqa: BLE001
            capture_exception(exc)

    async def reconcile_once(self) -> int:
        """Один проход реконсиляции; вернуть число обновлённых сервисов."""
        statuses_fn = getattr(self.manager, "service_statuses", None)
        if not callable(statuses_fn):
            return 0
        statuses = await asyncio.to_thread(statuses_fn)
        if not statuses:
            return 0
        store = self._settings
        auto_enabled = store.get_bool("AUTO_INCIDENT_ENABLED", True)
        cooldown = max(0.0, store.get_float("AUTO_INCIDENT_COOLDOWN", 300))
        now = time.monotonic()
        async with self._session_factory() as session:
            repo = ServiceRepository(session)
            services = await repo.list()
            by_name = {svc.name: svc for svc in services}
            transitions = []
            for name, new_status in statuses.items():
                svc = by_name.get(name)
                if svc is None:
                    continue
                old_status = svc.status or "unknown"
                if old_status != new_status:
                    transitions.append((svc, old_status, str(new_status)))
            changed = await repo.sync_statuses(statuses)
            incidents = []
            for svc, old_status, new_status in transitions:
                if new_status in ("errored", "offline") and old_status not in (
                    "errored",
                    "offline",
                ):
                    await self._notify_status(svc.name, old_status, new_status)
                    if (
                        auto_enabled
                        and old_status in ("online", "starting")
                        and not (
                            svc.name in self._last_incident
                            and now - self._last_incident[svc.name] < cooldown
                        )
                    ):
                        summary = (
                            f"Сервис {svc.name} аварийно завершился "
                            f"(статус: {new_status}). Проверьте логи процесса."
                        )
                        incident = await IncidentRepository(session).create(
                            svc.id, summary, status="pending"
                        )
                        self._last_incident[svc.name] = now
                        incidents.append(
                            {"id": incident.id, "service": svc.name, "summary": summary}
                        )
                elif new_status == "online" and old_status in ("errored", "offline"):
                    await self._notify_status(svc.name, old_status, new_status)
            for incident in incidents:
                await self._notify_incident(incident)
            return changed

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            try:
                await self.reconcile_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — наблюдатель не должен падать
                capture_exception(exc)
                print(f"[web] реконсиляция статусов сервисов: {exc}")

    def start(self) -> None:
        """Запустить фоновую задачу (идемпотентно)."""
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Остановить фоновую задачу."""
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
