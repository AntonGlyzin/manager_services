"""HTML-страницы (Jinja2): дашборд, инцидент, отчёты, плагины, настройки, инструменты."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ai.config import AiConfig
from ai.presets import INCIDENT_PRESETS, PRESET_TITLES, list_test_scenarios
from application.incident_service import IncidentService
from application.plugin_runner import PluginRunner
from application.service_catalog import ServiceCatalog
from application.settings_service import SettingsService
from application.tool_catalog import ToolCatalog
from logscan import describe_log_types
from web.deps import (
    get_incident_service,
    get_plugin_runner,
    get_service_catalog,
    get_session,
    get_settings_service,
    get_tool_catalog,
)
from web.docviewer import list_docs, render_doc
from web.i18n import get_lang
from web.queries import db_stats, service_reports
from web.templating import templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    catalog: ServiceCatalog = Depends(get_service_catalog),
    incidents_service: IncidentService = Depends(get_incident_service),
    session: AsyncSession = Depends(get_session),
):
    """Дашборд: процессы, логи, сервисы, инциденты, задачи."""
    incidents = await incidents_service.list(limit=20)
    services = await catalog.list()
    stats_data = await db_stats(session)
    config = AiConfig()
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "incidents": incidents,
            "services": services,
            "stats": stats_data,
            "presets": INCIDENT_PRESETS,
            "preset_titles": PRESET_TITLES,
            "test_scenarios": list_test_scenarios(),
            "log_types": describe_log_types(),
            "llm_provider": config.llm_provider,
            "llm_model": config.llm_model,
        },
    )


@router.get("/incidents/{incident_id}", response_class=HTMLResponse)
async def incident_page(
    incident_id: int,
    request: Request,
    service: IncidentService = Depends(get_incident_service),
):
    incident = await service.get(incident_id)
    return templates.TemplateResponse(
        request, "incident.html", {"incident": incident}
    )


@router.get("/reports", response_class=HTMLResponse)
async def reports_page(
    request: Request, session: AsyncSession = Depends(get_session)
):
    rows = await service_reports(session)
    stats_data = await db_stats(session)
    return templates.TemplateResponse(
        request, "reports.html", {"rows": rows, "stats": stats_data}
    )


@router.get("/plugins", response_class=HTMLResponse)
async def plugins_page(
    request: Request, runner: PluginRunner = Depends(get_plugin_runner)
):
    """Страница плагинов: запуск RAG-индекса, поиска, оценки и т.д."""
    return templates.TemplateResponse(
        request,
        "plugins.html",
        {"plugins": runner.list_plugins(), "jobs": runner.list_jobs(limit=15)},
    )


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(
    request: Request, service: SettingsService = Depends(get_settings_service)
):
    """Страница настроек LLM и RAG."""
    payload = service.payload()
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "groups": service.groups(),
            "api_key_set": payload["llm_api_key_set"],
            "api_key_source": payload["llm_api_key_source"],
            "deepseek_api_key_set": payload["llm_deepseek_api_key_set"],
            "telegram_bot_token_set": payload["telegram_bot_token_set"],
            "llm_provider": payload["llm_provider"],
        },
    )


@router.get("/documentation", response_class=HTMLResponse)
async def documentation_page(request: Request):
    """Локальный просмотр документации из docs/ (markdown)."""
    docs = list_docs()
    current = render_doc("index.md") if any(d["name"] == "index.md" for d in docs) else None
    if current is None and docs:
        current = render_doc(docs[0]["name"])
    return templates.TemplateResponse(
        request, "documentation.html", {"docs": docs, "current": current}
    )


@router.get("/documentation/{doc_name}", response_class=HTMLResponse)
async def documentation_doc_page(request: Request, doc_name: str):
    """Страница конкретного markdown-документа из docs/."""
    docs = list_docs()
    current = render_doc(doc_name)
    if current is None:
        from domain.errors import NotFoundError

        raise NotFoundError("документ не найден")
    return templates.TemplateResponse(
        request, "documentation.html", {"docs": docs, "current": current}
    )


@router.get("/tools", response_class=HTMLResponse)
async def tools_page(
    request: Request, catalog: ToolCatalog = Depends(get_tool_catalog)
):
    """Каталог инструментов агента: что есть и для чего используется."""
    return templates.TemplateResponse(
        request, "tools.html", catalog.page_context(lang=get_lang(request))
    )
