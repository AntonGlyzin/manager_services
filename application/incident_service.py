"""Прикладной сервис инцидентов: создание, чтение, подсказки."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from ai.presets import get_test_scenario
from app_validation import is_valid_service_name
from db.models import Incident, Service
from db.repositories import IncidentRepository, ServiceRepository
from domain.errors import ConflictError, NotFoundError, ValidationError

from .diagnostics import diagnostics_broker
from .knowledge import incident_suggestions
from .test_incidents import append_test_log


class IncidentService:
    """Варианты использования вокруг очереди инцидентов (без ИИ)."""

    def __init__(
        self,
        session: AsyncSession,
        notifier=None,
        *,
        logs_dir: Optional[Path] = None,
    ) -> None:
        self.session = session
        self.repo = IncidentRepository(session)
        self._notifier = notifier
        self._logs_dir = Path(logs_dir) if logs_dir is not None else None

    async def list(
        self, *, status: Optional[str] = None, limit: int = 50
    ) -> list[Incident]:
        return await self.repo.list(status=status, limit=limit)

    async def get(self, incident_id: int) -> Incident:
        incident = await self.repo.get(incident_id)
        if incident is None:
            raise NotFoundError("incident not found")
        return incident

    async def _after_created(
        self, incident: Incident, svc: Service, summary: str
    ) -> None:
        """Побочные действия после создания инцидента (диагностика, Telegram)."""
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

    async def create(self, service_name: str, summary: str) -> tuple[Incident, Service]:
        """Создать ``pending``-инцидент, если сервис существует."""
        svc = await self.repo.get_service_by_name(service_name)
        if svc is None:
            raise NotFoundError(f"service '{service_name}' not found")
        incident = await self.repo.create(svc.id, summary, status="pending")
        await self._after_created(incident, svc, summary)
        return incident, svc

    async def _ensure_service(self, name: str) -> Service:
        """Найти сервис по имени или создать синтетический push-сервис."""
        svc = await self.repo.get_service_by_name(name)
        if svc is not None:
            return svc
        svc = Service(
            name=name,
            status="unknown",
            logging_type="python_logging",
            mode="push",
        )
        return await ServiceRepository(self.session).create(svc)

    async def create_test(
        self,
        *,
        preset: Optional[str] = None,
        service_name: Optional[str] = None,
        summary: Optional[str] = None,
    ) -> tuple[Incident, Service, Path]:
        """Создать тестовый инцидент и дописать ошибку в лог сервиса.

        Не зависит от заранее добавленного списка сервисов: сервис сценария
        создаётся автоматически (``mode=push``). Лог пишется до создания
        инцидента, чтобы ``LogIncidentWatcher`` не породил дубль.
        """
        scenario = None
        if preset:
            scenario = get_test_scenario(preset)
            if scenario is None:
                raise ValidationError(f"неизвестный тестовый сценарий: {preset!r}")
        target_name = (
            (service_name or "").strip()
            or (scenario["service"] if scenario else "")
            or "test_service"
        )
        if not is_valid_service_name(target_name):
            raise ValidationError(
                "имя сервиса: латиница/цифры/._-, начинается с буквы или цифры, "
                "длина до 64 символов"
            )
        clean_summary = (
            (summary or "").strip()
            or (scenario["summary"] if scenario else "")
        ).strip()
        if len(clean_summary) < 3:
            raise ValidationError("сводка инцидента: минимум 3 символа")
        if scenario and scenario["service"] != target_name:
            clean_summary = clean_summary.replace(
                scenario["service"], target_name
            )
        svc = await self._ensure_service(target_name)
        if scenario:
            level = scenario["log_level"]
            message = scenario["log_message"]
            if scenario["service"] != target_name:
                message = message.replace(scenario["service"], target_name)
        else:
            level = "ERROR"
            message = clean_summary
        log_path = await asyncio.to_thread(
            append_test_log,
            target_name,
            level=level,
            message=message,
            logs_dir=self._logs_dir,
        )
        incident = await self.repo.create(
            svc.id, clean_summary, status="pending"
        )
        await self._after_created(incident, svc, clean_summary)
        return incident, svc, log_path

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
