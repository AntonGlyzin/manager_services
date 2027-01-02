"""REST API каталога инструментов агента."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from application.tool_catalog import ToolCatalog
from audit_log import log_audit
from web.deps import get_session, get_tool_catalog
from web.i18n import get_lang, normalize_lang
from web.schemas import ToolRunRequest

router = APIRouter()


@router.get("/api/tools")
async def api_tools(
    request: Request,
    lang: Optional[str] = Query(
        None, description="Язык описаний: ru или en (по умолчанию из cookie lang)"
    ),
    catalog: ToolCatalog = Depends(get_tool_catalog),
):
    """Каталог инструментов агента (имя, описание, параметры, включён ли)."""
    language = normalize_lang(lang) if lang else get_lang(request)
    return catalog.list_tools(language)


@router.post("/api/tools/{name}/run")
async def api_run_tool(
    name: str,
    payload: Optional[ToolRunRequest] = None,
    session: AsyncSession = Depends(get_session),
    catalog: ToolCatalog = Depends(get_tool_catalog),
):
    """Выполнить инструмент агента вручную с переданными параметрами."""
    params = payload.params if payload else {}
    result = await catalog.run_tool(name, params, session)
    log_audit(
        "tool.run",
        tool=name,
        ok=bool(result.get("ok")),
        duration_ms=result.get("duration_ms"),
    )
    return result
