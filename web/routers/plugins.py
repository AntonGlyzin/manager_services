"""REST API плагинов и фоновых задач."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends

from application.plugin_runner import PluginRunner
from web.deps import get_plugin_runner
from web.schemas import PluginRunRequest

router = APIRouter()


@router.get("/api/plugins")
async def api_plugins(runner: PluginRunner = Depends(get_plugin_runner)):
    """Каталог плагинов с описанием параметров."""
    return runner.list_plugins()


@router.post("/api/plugins/{name}/run", status_code=202)
async def api_run_plugin(
    name: str,
    payload: Optional[PluginRunRequest] = None,
    runner: PluginRunner = Depends(get_plugin_runner),
):
    """Запустить плагин в фоне; вернуть задачу с прогрессом."""
    params = payload.params if payload else {}
    return runner.submit_plugin(name, params)


@router.get("/api/jobs")
async def api_jobs(
    limit: int = 30, runner: PluginRunner = Depends(get_plugin_runner)
):
    """Последние фоновые задачи (новые первыми)."""
    return runner.list_jobs(limit=limit)


@router.get("/api/jobs/{job_id}")
async def api_job(job_id: str, runner: PluginRunner = Depends(get_plugin_runner)):
    """Статус и прогресс одной фоновой задачи."""
    return runner.get_job(job_id)
