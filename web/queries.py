"""Read-агрегаты для дашборда, отчётов и метрик (без ИИ)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import AiAnalysis, Incident, RestartHistory, Service
from db.repositories import ServiceRepository


async def list_services(session: AsyncSession) -> list[Service]:
    """Совместимый фасад: список сервисов через репозиторий."""
    return await ServiceRepository(session).list()


async def db_stats(session: AsyncSession) -> dict:
    """Агрегаты по БД для /stats, /metrics и дашборда."""
    inc_rows = (
        await session.execute(select(Incident.status, func.count(Incident.id)).group_by(Incident.status))
    ).all()
    an_rows = (
        await session.execute(select(AiAnalysis.ai_status, func.count(AiAnalysis.id)).group_by(AiAnalysis.ai_status))
    ).all()
    services_total = await session.scalar(select(func.count(Service.id))) or 0
    restarts_total = await session.scalar(select(func.count(RestartHistory.id))) or 0
    tokens_used_total = (
        await session.scalar(select(func.coalesce(func.sum(AiAnalysis.tokens_used), 0))) or 0
    )
    return {
        "services_total": int(services_total),
        "restarts_total": int(restarts_total),
        "incidents_by_status": {str(k): int(v) for k, v in inc_rows},
        "ai_analyses_by_status": {str(k): int(v) for k, v in an_rows},
        "tokens_used_total": int(tokens_used_total),
    }


async def service_reports(session: AsyncSession) -> list[dict]:
    """Отчёт по каждому сервису — агрегаты по БД, без ИИ (без N+1 запросов)."""
    services = await list_services(session)

    inc_rows = (
        await session.execute(
            select(Incident.service_id, Incident.status, func.count(Incident.id))
            .group_by(Incident.service_id, Incident.status)
        )
    ).all()
    inc_map: dict[int, dict[str, int]] = {}
    for service_id, status, count in inc_rows:
        inc_map.setdefault(int(service_id), {})[str(status)] = int(count)

    token_rows = (
        await session.execute(
            select(
                Incident.service_id,
                func.coalesce(func.sum(AiAnalysis.tokens_used), 0),
            )
            .join(AiAnalysis, AiAnalysis.incident_id == Incident.id)
            .group_by(Incident.service_id)
        )
    ).all()
    tokens_map = {int(service_id): int(tokens or 0) for service_id, tokens in token_rows}

    restart_rows = (
        await session.execute(
            select(RestartHistory.service_id, func.count(RestartHistory.id))
            .group_by(RestartHistory.service_id)
        )
    ).all()
    restarts_map = {int(service_id): int(count or 0) for service_id, count in restart_rows}

    rows: list[dict] = []
    for svc in services:
        by_status = inc_map.get(int(svc.id), {})
        total = sum(by_status.values())
        rows.append(
            {
                "service": svc.name,
                "status": svc.status,
                "last_restart_at": svc.last_restart_at,
                "incidents_total": total,
                "incidents_done": by_status.get("done", 0),
                "incidents_failed": by_status.get("failed", 0),
                "incidents_open": by_status.get("pending", 0) + by_status.get("analyzing", 0),
                "restarts": restarts_map.get(int(svc.id), 0),
                "tokens_used": tokens_map.get(int(svc.id), 0),
            }
        )
    return rows
