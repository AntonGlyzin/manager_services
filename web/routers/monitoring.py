"""Мониторинг: health/ready/stats/metrics (Prometheus)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ai.config import AiConfig
from ai.llm import cached_llm_status, probe_llm
from db.session import SessionLocal
from web.deps import get_metrics, get_session
from web.metrics import Metrics, render_prometheus
from web.queries import db_stats

router = APIRouter()


def llm_available(timeout: float = 1.0, *, force: bool = False) -> bool:
    """Проверить доступность активной LLM (результат кэшируется на TTL)."""
    return probe_llm(AiConfig(), timeout=timeout, force=force)


@router.get("/health")
async def health(response: Response):
    """Liveness: приложение живо (отвечает 200 даже без LLM).

    Заголовок ``X-Manager-Service`` помогает desktop-режиму отличить наш
    менеджер от чужого сервиса на том же порту.
    """
    response.headers["X-Manager-Service"] = "manager_services"
    return {"status": "ok"}


@router.get("/ready")
async def ready():
    """Readiness: БД доступна; доступность LLM отдаём информационно."""
    db_ok = True
    try:
        async with SessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        db_ok = False
    llm = await asyncio.to_thread(llm_available)
    payload = {
        "status": "ready" if db_ok else "not_ready",
        "db": db_ok,
        "llm": llm,
        "llm_provider": AiConfig().llm_provider,
    }
    if not db_ok:
        raise HTTPException(status_code=503, detail=payload)
    return payload


@router.get("/stats")
async def stats(
    session: AsyncSession = Depends(get_session),
    metrics: Metrics = Depends(get_metrics),
):
    """HTTP-метрики + бизнес-агрегаты в JSON."""
    return {**metrics.snapshot(), "business": await db_stats(session)}


@router.get("/metrics", response_class=PlainTextResponse)
async def prometheus_metrics(
    session: AsyncSession = Depends(get_session),
    metrics: Metrics = Depends(get_metrics),
):
    """Метрики Prometheus: HTTP + бизнес из БД + последний известный статус LLM.

    Сетевой вызов проверки LLM здесь не делается: берётся кэш ``probe_llm``
    (обновляется из /ready и плагина llm_check), чтобы скрейпы Prometheus не
    создавали постоянную нагрузку и расход rate limit провайдера.
    """
    business = await db_stats(session)
    cached = await asyncio.to_thread(cached_llm_status, AiConfig())
    return render_prometheus(metrics.snapshot(), business, llm_up=bool(cached))
