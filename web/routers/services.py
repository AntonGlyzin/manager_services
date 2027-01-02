"""REST API сервисов: CRUD, сбор логов, подсказки инцидентов, legacy-список."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends

from application.diagnostics import diagnostics_broker
from application.heartbeat_service import HeartbeatService
from application.incident_service import IncidentService
from application.log_ingest import LogIngestService
from application.plugin_runner import PluginRunner
from application.service_catalog import ServiceCatalog
from domain.errors import ValidationError
from web.deps import (
    get_heartbeat_service,
    get_incident_service,
    get_log_ingest_service,
    get_plugin_runner,
    get_service_catalog,
)
from web.schemas import ServiceCreate, ServiceUpdate
from web.serializers import iso, service_to_dict

router = APIRouter()


@router.get("/api/services")
async def api_services(catalog: ServiceCatalog = Depends(get_service_catalog)):
    services = await catalog.list()
    return [
        service_to_dict(s, catalog.knowledge_info(s.name)) for s in services
    ]


@router.post("/api/services", status_code=201)
async def api_create_service(
    payload: ServiceCreate, catalog: ServiceCatalog = Depends(get_service_catalog)
):
    """Добавить сервис (имя, путь к исходникам, тип логирования)."""
    svc = await catalog.create(
        name=payload.name,
        source_path=payload.source_path,
        logging_type=payload.logging_type,
        start_command=payload.start_command,
        autostart=payload.autostart,
        mode=payload.mode,
        health_url=payload.health_url,
        control_type=payload.control_type,
        control_target=payload.control_target,
    )
    return service_to_dict(svc, catalog.knowledge_info(svc.name))


@router.patch("/api/services/{service_id}")
async def api_update_service(
    service_id: int,
    payload: ServiceUpdate,
    catalog: ServiceCatalog = Depends(get_service_catalog),
):
    """Изменить имя, путь к исходникам или тип логирования сервиса."""
    svc = await catalog.update(
        service_id,
        name=payload.name,
        source_path=payload.source_path,
        logging_type=payload.logging_type,
        start_command=payload.start_command,
        autostart=payload.autostart,
        mode=payload.mode,
        health_url=payload.health_url,
        control_type=payload.control_type,
        control_target=payload.control_target,
    )
    return service_to_dict(svc, catalog.knowledge_info(svc.name))


@router.delete("/api/services/{service_id}")
async def api_delete_service(
    service_id: int, catalog: ServiceCatalog = Depends(get_service_catalog)
):
    """Удалить сервис и связанные с ним инциденты/анализы/перезапуски."""
    return await catalog.delete(service_id)


@router.post("/api/services/{service_id}/collect-logs", status_code=202)
async def api_collect_service_logs(
    service_id: int,
    catalog: ServiceCatalog = Depends(get_service_catalog),
    runner: PluginRunner = Depends(get_plugin_runner),
):
    """Запустить фоновый сбор шаблонов логов из исходников сервиса."""
    svc = await catalog.get(service_id)
    return runner.submit_collect_logs(svc)


@router.get("/api/services/{service_id}/incident-suggestions")
async def api_incident_suggestions(
    service_id: int, service: IncidentService = Depends(get_incident_service)
):
    """Готовые сводки для тестового инцидента по добавленному сервису."""
    name, suggestions = await service.suggestions(service_id)
    return {"service": name, "suggestions": suggestions}


@router.post("/api/services/{service_name}/heartbeat")
async def api_service_heartbeat(
    service_name: str,
    payload: Optional[Dict[str, Any]] = Body(default=None),
    service: HeartbeatService = Depends(get_heartbeat_service),
):
    """Push-heartbeat сервиса: статус online + произвольная статистика."""
    return await service.record(service_name, payload or {})


@router.post("/api/heartbeat")
async def api_heartbeat(
    payload: Dict[str, Any] = Body(...),
    service: HeartbeatService = Depends(get_heartbeat_service),
):
    """Общий endpoint: {service_name|service, ...stats} -> heartbeat сервиса."""
    name = str(payload.get("service_name") or payload.get("service") or "").strip()
    if not name:
        raise ValidationError("укажите service_name или service в теле запроса")
    stats = {
        key: value
        for key, value in payload.items()
        if key not in ("service_name", "service")
    }
    return await service.record(name, stats)


@router.post("/api/services/{service_name}/logs")
async def api_service_logs(
    service_name: str,
    payload: Optional[Dict[str, Any]] = Body(default=None),
    logs: LogIngestService = Depends(get_log_ingest_service),
):
    """Приём одной записи лога от сервиса (JSONL в logs/<service>.{out,err}.log)."""
    # Запись файла и общий lock — в пуле потоков, чтобы потоки логов
    # push-сервисов не блокировали event loop (heartbeat/статистика).
    return await asyncio.to_thread(logs.append, service_name, payload or {})


@router.post("/api/services/{service_name}/diagnostics")
async def api_service_diagnostics(
    service_name: str,
    payload: Dict[str, Any] = Body(...),
    logs: LogIngestService = Depends(get_log_ingest_service),
):
    """Приём снимка последних логов от push-клиента по запросу менеджера."""
    request_id = str(payload.get("request_id") or "")
    result = await asyncio.to_thread(
        logs.save_snapshot, service_name, payload.get("logs") or []
    )
    diagnostics_broker.complete(service_name, request_id or None)
    result["request_id"] = request_id
    return result


@router.get("/api/services-legacy", include_in_schema=False)
async def api_services_legacy(catalog: ServiceCatalog = Depends(get_service_catalog)):
    """Старый формат списка сервисов (оставлен для совместимости)."""
    services = await catalog.list()
    return [
        {
            "id": s.id,
            "name": s.name,
            "status": s.status,
            "last_restart_at": iso(s.last_restart_at),
        }
        for s in services
    ]
