"""Зависимости FastAPI (DI): сессия БД, контейнер, прикладные сервисы."""

from __future__ import annotations

from typing import AsyncIterator

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from application.heartbeat_service import HeartbeatService
from application.incident_service import IncidentService
from application.log_ingest import LogIngestService
from application.plugin_runner import PluginRunner
from application.process_service import ProcessService
from application.service_catalog import ServiceCatalog
from application.settings_service import SettingsService
from application.tool_catalog import ToolCatalog
from db.session import SessionLocal
from web.container import AppContainer
from web.metrics import Metrics


async def get_session() -> AsyncIterator[AsyncSession]:
    """Асинхронная сессия БД на один запрос."""
    async with SessionLocal() as session:
        yield session


def get_container(request: Request) -> AppContainer:
    """Контейнер зависимостей из состояния приложения."""
    return request.app.state.container


def get_metrics(container: AppContainer = Depends(get_container)) -> Metrics:
    return container.metrics


def get_service_catalog(
    session: AsyncSession = Depends(get_session),
    container: AppContainer = Depends(get_container),
) -> ServiceCatalog:
    return container.service_catalog(session)


def get_incident_service(
    session: AsyncSession = Depends(get_session),
    container: AppContainer = Depends(get_container),
) -> IncidentService:
    return container.incident_service(session)


def get_process_service(
    session: AsyncSession = Depends(get_session),
    container: AppContainer = Depends(get_container),
) -> ProcessService:
    return container.process_service(session)


def get_heartbeat_service(
    session: AsyncSession = Depends(get_session),
    container: AppContainer = Depends(get_container),
) -> HeartbeatService:
    return container.heartbeat_service(session)


def get_log_ingest_service() -> LogIngestService:
    return LogIngestService()


def get_settings_service(
    container: AppContainer = Depends(get_container),
) -> SettingsService:
    return container.settings_service


def get_plugin_runner(
    container: AppContainer = Depends(get_container),
) -> PluginRunner:
    return container.plugin_runner


def get_tool_catalog(
    container: AppContainer = Depends(get_container),
) -> ToolCatalog:
    return container.tool_catalog
