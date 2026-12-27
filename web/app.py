"""FastAPI-приложение (Неделя 4): REST API + Jinja2-дашборд + SQLAdmin + мониторинг.

По архитектурному решению (п.1, п.2, п.5):
- всегда доступен (порт 8000);
- REST API + дашборд (Jinja2);
- SQLAdmin для админки;
- отчёты — агрегаты по БД, без ИИ;
- /health, /ready, /metrics, /stats;
- POST /api/incidents кладёт задачу в очередь (incidents.status = pending),
  её разбирает AI Worker (отдельный процесс).
"""

from __future__ import annotations

import asyncio
import os
import time
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ai.presets import INCIDENT_PRESETS
from db.models import Incident, Service
from db.session import SessionLocal, init_db
from observability import init_sentry

from .admin import setup_admin
from .metrics import Metrics, render_prometheus
from .queries import (
    db_stats,
    get_incident,
    list_incidents,
    list_services,
    service_reports,
)

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

LLM_HEALTH_URL = os.environ.get("LLM_HEALTH_URL", "http://127.0.0.1:8080/health")
MONITORING_PATHS = {
    "/health",
    "/ready",
    "/stats",
    "/metrics",
    "/docs",
    "/redoc",
    "/openapi.json",
}

# Sentry включается только если задан SENTRY_DSN (иначе no-op).
# FastAPI/Starlette-интеграции ловят необработанные исключения и добавляют контекст запроса.
init_sentry("web")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Создать таблицы при старте, если их ещё нет (свежая БД)."""
    await init_db()
    yield


app = FastAPI(title="manager_services", version="0.4.0", lifespan=lifespan)
metrics = Metrics()
setup_admin(app)


async def get_session():
    """Зависимость: асинхронная сессия БД на один запрос."""
    async with SessionLocal() as session:
        yield session


def llm_available(timeout: float = 1.0) -> bool:
    """Быстро проверить, отвечает ли локальная LLM (для /ready и /metrics)."""
    try:
        with urllib.request.urlopen(LLM_HEALTH_URL, timeout=timeout) as response:
            return 200 <= response.status < 300
    except Exception:  # noqa: BLE001 — недоступность LLM это нормальная ситуация
        return False


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _incident_to_dict(inc: Incident, *, with_analyses: bool = True) -> dict:
    data = {
        "id": inc.id,
        "service": inc.service.name if inc.service else None,
        "summary": inc.summary,
        "status": inc.status,
        "created_at": _iso(inc.created_at),
        "resolved_at": _iso(inc.resolved_at),
    }
    if with_analyses:
        data["analyses"] = [
            {
                "id": a.id,
                "ai_status": a.ai_status,
                "root_cause": a.root_cause,
                "recommendation": a.recommendation,
                "tokens_used": a.tokens_used,
                "created_at": _iso(a.created_at),
            }
            for a in inc.analyses
        ]
    return data


# --------------------------- middleware ---------------------------


@app.middleware("http")
async def measure_latency(request: Request, call_next):
    """Измерять время и ошибки всех запросов, кроме служебных."""
    if request.url.path in MONITORING_PATHS:
        return await call_next(request)
    start = time.perf_counter()
    try:
        response = await call_next(request)
        metrics.observe(time.perf_counter() - start, error=response.status_code >= 500)
        return response
    except Exception:
        metrics.observe(time.perf_counter() - start, error=True)
        raise


# --------------------------- мониторинг ---------------------------


@app.get("/health")
async def health():
    """Liveness: приложение живо (отвечает 200 даже без LLM)."""
    return {"status": "ok"}


@app.get("/ready")
async def ready():
    """Readiness: БД доступна; доступность LLM отдаём информационно."""
    db_ok = True
    try:
        async with SessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        db_ok = False
    llm = await asyncio.to_thread(llm_available)
    payload = {"status": "ready" if db_ok else "not_ready", "db": db_ok, "llm": llm}
    if not db_ok:
        raise HTTPException(status_code=503, detail=payload)
    return payload


@app.get("/stats")
async def stats(session: AsyncSession = Depends(get_session)):
    """HTTP-метрики + бизнес-агрегаты в JSON."""
    return {**metrics.snapshot(), "business": await db_stats(session)}


@app.get("/metrics", response_class=PlainTextResponse)
async def prometheus_metrics(session: AsyncSession = Depends(get_session)):
    """Метрики в формате Prometheus: HTTP + бизнес из БД + manager_llm_up."""
    business = await db_stats(session)
    llm_up = await asyncio.to_thread(llm_available)
    return render_prometheus(metrics.snapshot(), business, llm_up=llm_up)


# --------------------------- REST API ---------------------------


class IncidentCreate(BaseModel):
    service_name: str = Field(..., description="Имя сервиса, например svc_payments")
    summary: str = Field(..., min_length=3, description="Текст инцидента")


@app.get("/api/services")
async def api_services(session: AsyncSession = Depends(get_session)):
    services = await list_services(session)
    return [
        {
            "id": s.id,
            "name": s.name,
            "status": s.status,
            "last_restart_at": _iso(s.last_restart_at),
        }
        for s in services
    ]


@app.get("/api/incidents")
async def api_incidents(
    status: str | None = None,
    limit: int = 50,
    session: AsyncSession = Depends(get_session),
):
    incidents = await list_incidents(session, status=status, limit=limit)
    return [_incident_to_dict(i) for i in incidents]


@app.post("/api/incidents", status_code=201)
async def api_create_incident(
    payload: IncidentCreate, session: AsyncSession = Depends(get_session)
):
    """Создать инцидент (status=pending) → задача попадёт в очередь AI Worker."""
    svc = await session.scalar(select(Service).where(Service.name == payload.service_name))
    if svc is None:
        raise HTTPException(
            status_code=404, detail=f"service '{payload.service_name}' not found"
        )
    incident = Incident(service_id=svc.id, summary=payload.summary, status="pending")
    session.add(incident)
    await session.commit()
    await session.refresh(incident)
    return {
        "id": incident.id,
        "status": incident.status,
        "service": svc.name,
        "summary": incident.summary,
    }


@app.get("/api/incidents/{incident_id}")
async def api_incident(
    incident_id: int, session: AsyncSession = Depends(get_session)
):
    inc = await get_incident(session, incident_id)
    if inc is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return _incident_to_dict(inc)


@app.get("/api/stats")
async def api_stats(session: AsyncSession = Depends(get_session)):
    """Бизнес-агрегаты по БД (без HTTP-метрик)."""
    return await db_stats(session)


@app.get("/api/reports")
async def api_reports(session: AsyncSession = Depends(get_session)):
    """Отчёты по сервисам — агрегаты по БД, без ИИ."""
    return {"services": await service_reports(session)}


# --------------------------- дашборд (Jinja2) ---------------------------


def _fmt_dt(value) -> str:
    if not value:
        return "—"
    try:
        return value.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        return str(value)


templates.env.filters["dt"] = _fmt_dt


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, session: AsyncSession = Depends(get_session)):
    incidents = await list_incidents(session, limit=50)
    services = await list_services(session)
    stats_data = await db_stats(session)
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "incidents": incidents,
            "services": services,
            "stats": stats_data,
            "presets": INCIDENT_PRESETS,
        },
    )


@app.get("/incidents/{incident_id}", response_class=HTMLResponse)
async def incident_page(
    incident_id: int, request: Request, session: AsyncSession = Depends(get_session)
):
    incident = await get_incident(session, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return templates.TemplateResponse(
        request, "incident.html", {"incident": incident}
    )


@app.get("/reports", response_class=HTMLResponse)
async def reports_page(request: Request, session: AsyncSession = Depends(get_session)):
    rows = await service_reports(session)
    stats_data = await db_stats(session)
    return templates.TemplateResponse(
        request, "reports.html", {"rows": rows, "stats": stats_data}
    )
