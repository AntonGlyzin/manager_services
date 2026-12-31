"""REST API каталога инструментов агента."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from application.tool_catalog import ToolCatalog
from web.deps import get_tool_catalog

router = APIRouter()


@router.get("/api/tools")
async def api_tools(catalog: ToolCatalog = Depends(get_tool_catalog)):
    """Каталог инструментов агента (имя, описание, параметры, включён ли)."""
    return catalog.list_tools()
