"""Запросы к БД для API, дашборда и отчётов (агрегаты без ИИ)."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from db.models import AiAnalysis, Incident, RestartHistory, Service


async def list_services(session: AsyncSession) -> list[Service]:
    return list((await session.scalars(select(Service).order_by(Service.id))).all())


async def list_incidents(
    session: AsyncSession, *, status: Optional[str] = None, limit: int = 50
) -> list[Incident]:
    stmt = (
        select(Incident)
        .options(selectinload(Incident.service), selectinload(Incident.analyses))
        .order_by(Incident.id.desc())
        .limit(max(1, min(int(limit), 200)))
    )
    if status:
        stmt = stmt.where(Incident.status == status)
    return list((await session.scalars(stmt)).all())


async def get_incident(session: AsyncSession, incident_id: int) -> Optional[Incident]:
    stmt = (
        select(Incident)
        .options(selectinload(Incident.service), selectinload(Incident.analyses))
        .where(Incident.id == incident_id)
    )
    return await session.scalar(stmt)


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
    """Отчёт по каждому сервису — чистые агрегаты по БД, без ИИ."""
    services = await list_services(session)
    rows: list[dict] = []
    for svc in services:
        inc_total = await session.scalar(
            select(func.count(Incident.id)).where(Incident.service_id == svc.id)
        ) or 0
        inc_done = await session.scalar(
            select(func.count(Incident.id)).where(
                Incident.service_id == svc.id, Incident.status == "done"
            )
        ) or 0
        inc_failed = await session.scalar(
            select(func.count(Incident.id)).where(
                Incident.service_id == svc.id, Incident.status == "failed"
            )
        ) or 0
        inc_open = await session.scalar(
            select(func.count(Incident.id)).where(
                Incident.service_id == svc.id, Incident.status.in_(("pending", "analyzing"))
            )
        ) or 0
        tokens = await session.scalar(
            select(func.coalesce(func.sum(AiAnalysis.tokens_used), 0))
            .join(Incident, AiAnalysis.incident_id == Incident.id)
            .where(Incident.service_id == svc.id)
        ) or 0
        restarts = await session.scalar(
            select(func.count(RestartHistory.id)).where(RestartHistory.service_id == svc.id)
        ) or 0
        rows.append(
            {
                "service": svc.name,
                "status": svc.status,
                "last_restart_at": svc.last_restart_at,
                "incidents_total": int(inc_total),
                "incidents_done": int(inc_done),
                "incidents_failed": int(inc_failed),
                "incidents_open": int(inc_open),
                "restarts": int(restarts),
                "tokens_used": int(tokens),
            }
        )
    return rows
