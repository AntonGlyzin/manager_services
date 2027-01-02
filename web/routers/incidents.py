"""REST API инцидентов, отчётов и бизнес-агрегатов."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ai.presets import list_test_scenarios
from application.incident_service import IncidentService
from web.deps import get_incident_service, get_session
from web.queries import db_stats, service_reports
from web.schemas import IncidentCreate, TestIncidentCreate
from web.serializers import incident_to_dict

router = APIRouter()


@router.get("/api/incidents")
async def api_incidents(
    status: Optional[str] = None,
    limit: int = 50,
    service: IncidentService = Depends(get_incident_service),
):
    incidents = await service.list(status=status, limit=limit)
    return [incident_to_dict(i) for i in incidents]


@router.post("/api/incidents", status_code=201)
async def api_create_incident(
    payload: IncidentCreate,
    service: IncidentService = Depends(get_incident_service),
):
    """Создать инцидент (status=pending) → задача попадёт в очередь AI Worker."""
    incident, svc = await service.create(payload.service_name, payload.summary)
    return {
        "id": incident.id,
        "status": incident.status,
        "service": svc.name,
        "summary": incident.summary,
    }


@router.get("/api/test-incidents")
async def api_test_incidents():
    """Базовые тестовые сценарии (не зависят от списка сервисов в БД)."""
    return {"presets": list_test_scenarios()}


@router.post("/api/incidents/test", status_code=201)
async def api_create_test_incident(
    payload: TestIncidentCreate,
    service: IncidentService = Depends(get_incident_service),
):
    """Создать тестовый инцидент и дописать ошибку в лог его сервиса."""
    incident, svc, log_path = await service.create_test(
        preset=payload.preset,
        service_name=payload.service_name,
        summary=payload.summary,
    )
    return {
        "id": incident.id,
        "status": incident.status,
        "service": svc.name,
        "summary": incident.summary,
        "preset": payload.preset,
        "log_file": log_path.name,
    }


@router.get("/api/incidents/{incident_id}")
async def api_incident(
    incident_id: int, service: IncidentService = Depends(get_incident_service)
):
    inc = await service.get(incident_id)
    return incident_to_dict(inc)


@router.post("/api/incidents/{incident_id}/retry")
async def api_retry_incident(
    incident_id: int, service: IncidentService = Depends(get_incident_service)
):
    """Перезапустить анализ failed-инцидента (снова в очередь AI Worker)."""
    incident = await service.retry(incident_id)
    return incident_to_dict(incident)


@router.get("/api/stats")
async def api_stats(session: AsyncSession = Depends(get_session)):
    """Бизнес-агрегаты по БД (без HTTP-метрик)."""
    return await db_stats(session)


@router.get("/api/reports")
async def api_reports(session: AsyncSession = Depends(get_session)):
    """Отчёты по сервисам — агрегаты по БД, без ИИ."""
    return {"services": await service_reports(session)}
