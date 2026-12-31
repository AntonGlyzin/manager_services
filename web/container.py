"""Composition root: сборка зависимостей приложения в один контейнер."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app_config import get_settings_store
from application.heartbeat_service import HeartbeatService
from application.incident_service import IncidentService
from application.jobs import JobManager, jobs as default_jobs
from application.notifications import TelegramNotifier
from application.plugin_runner import PluginRunner
from application.process_service import ProcessService
from application.service_catalog import ServiceCatalog
from application.settings_service import SettingsService
from application.tool_catalog import ToolCatalog
from runtime import get_process_manager
from settings.store import SettingsStore
from web.metrics import Metrics


@dataclass
class AppContainer:
    """Зависимости уровня приложения; request-scoped сервисы создаются фабриками."""

    process_manager: object
    job_manager: JobManager
    settings_store: SettingsStore
    metrics: Metrics
    settings_service: SettingsService
    plugin_runner: PluginRunner
    tool_catalog: ToolCatalog
    notifier: TelegramNotifier

    def service_catalog(self, session: AsyncSession) -> ServiceCatalog:
        return ServiceCatalog(session, self.process_manager)

    def incident_service(self, session: AsyncSession) -> IncidentService:
        return IncidentService(session, notifier=self.notifier)

    def process_service(self, session: AsyncSession) -> ProcessService:
        return ProcessService(session, self.process_manager)

    def heartbeat_service(self, session: AsyncSession) -> HeartbeatService:
        return HeartbeatService(session, notifier=self.notifier)


def build_container(
    *,
    process_manager=None,
    job_manager: Optional[JobManager] = None,
    settings_store: Optional[SettingsStore] = None,
    metrics: Optional[Metrics] = None,
) -> AppContainer:
    """Собрать контейнер из глобальных синглтонов (точка внедрения для тестов)."""
    manager = process_manager if process_manager is not None else get_process_manager()
    jobs = job_manager if job_manager is not None else default_jobs
    store = settings_store if settings_store is not None else get_settings_store()
    metrics_obj = metrics if metrics is not None else Metrics()
    settings_service = SettingsService(
        store=store, process_manager=manager, job_manager=jobs
    )
    return AppContainer(
        process_manager=manager,
        job_manager=jobs,
        settings_store=store,
        metrics=metrics_obj,
        settings_service=settings_service,
        plugin_runner=PluginRunner(jobs, manager),
        tool_catalog=ToolCatalog(store),
        notifier=TelegramNotifier(store),
    )
