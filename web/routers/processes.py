"""REST API процессов: список, действия start/stop/restart, хвост логов."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse

from application.process_service import ProcessService
from web.deps import get_process_service

router = APIRouter()


@router.get("/api/processes")
async def api_processes(service: ProcessService = Depends(get_process_service)):
    """Процессы pm2 и управляемые процессы (для дашборда в стиле pm2 monit)."""
    return await service.list_processes()


@router.post("/api/processes/{name}/{action}")
async def api_process_action(
    name: str,
    action: str,
    service: ProcessService = Depends(get_process_service),
):
    """Управление процессом: start / stop / restart (worker, LLM, сервисы)."""
    return await service.perform_action(name, action)


@router.get("/api/logs/{name}", response_class=PlainTextResponse)
async def api_process_logs(
    name: str,
    lines: int = Query(120, ge=1, le=500),
    stream: str = "out",
    service: ProcessService = Depends(get_process_service),
):
    """Хвост лога процесса (``out`` или ``err``) для живого просмотра."""
    return await service.log_tail(name, lines, stream)
