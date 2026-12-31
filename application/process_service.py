"""Прикладной сервис процессов: статусы, действия, логи, синхронизация с БД."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from ai.config import AiConfig
from app_validation import is_valid_service_name, safe_log_path
from audit_log import log_audit
from db.repositories import ServiceRepository
from domain.errors import NotFoundError, ValidationError
from runtime import read_log_tail

CORE_PROCESSES = ("ai_worker", "llama_server")


class ProcessService:
    """Оркестрация действий над процессами и их отображения в БД."""

    def __init__(
        self,
        session: AsyncSession,
        process_manager,
        *,
        audit=log_audit,
        logs_dir: Optional[Path] = None,
    ) -> None:
        self.session = session
        self.manager = process_manager
        self._audit = audit
        self._services = ServiceRepository(session)
        if logs_dir is None:
            from app_config import ROOT

            logs_dir = ROOT / "logs"
        self._logs_dir = Path(logs_dir)

    async def list_processes(self) -> dict:
        """Процессы pm2 и управляемые процессы + активная LLM.

        Заодно реконсилирует ``Service.status`` в БД с реальным состоянием
        процессов (включая падения), чтобы дашборд не показывал устаревший статус.
        """
        items = await asyncio.to_thread(self.manager.status)
        statuses_fn = getattr(self.manager, "service_statuses", None)
        if callable(statuses_fn):
            statuses = await asyncio.to_thread(statuses_fn)
            if statuses:
                await self._services.sync_statuses(statuses)
        config = AiConfig()
        return {
            "processes": items,
            "llm_provider": config.llm_provider,
            "llm_model": config.llm_model,
        }

    async def perform_action(self, name: str, action: str) -> dict:
        """Выполнить start/stop/restart и синхронизировать статус с БД."""
        if action not in ("start", "stop", "restart"):
            raise ValidationError("действие: start | stop | restart")
        if not is_valid_service_name(name) and name not in CORE_PROCESSES:
            raise ValidationError("некорректное имя процесса")
        if name not in CORE_PROCESSES:
            svc = await self._services.get_by_name(name)
            if svc is not None and (svc.mode or "managed") != "managed":
                raise ValidationError(
                    "внешний/push-сервис не управляется веб-консолью (health-check/heartbeat)"
                )
        if name not in CORE_PROCESSES and self.manager.get(name) is None:
            raise NotFoundError("процесс не управляется вебом")
        try:
            method = getattr(self.manager, action)
            result = await asyncio.to_thread(method, name)
        except KeyError as exc:
            raise NotFoundError("процесс не найден") from exc
        self._audit(
            "process.action",
            process=name,
            operation=action,
            status=result.get("status") if isinstance(result, dict) else None,
            error=result.get("error") if isinstance(result, dict) else None,
        )
        if name not in CORE_PROCESSES:
            status_value = (result.get("status") if isinstance(result, dict) else None) or "unknown"
            await self._services.sync_process_status(
                name,
                status_value,
                restarted=(action == "restart" and status_value == "online"),
            )
        return result

    async def log_tail(self, name: str, lines: int = 120, stream: str = "out") -> str:
        """Хвост лога процесса (``out`` или ``err``)."""
        stream = "err" if stream == "err" else "out"
        if not is_valid_service_name(name):
            raise ValidationError("некорректное имя процесса")
        path: Optional[Path] = None
        managed = self.manager.get(name)
        if managed is not None:
            path = managed.err_log if stream == "err" else managed.out_log
        else:
            processes = await asyncio.to_thread(self.manager.status)
            for item in processes:
                if item.get("name") == name:
                    raw = item.get("err_log" if stream == "err" else "out_log")
                    if raw:
                        path = Path(raw)
                    break
        if path is None:
            # безопасный путь внутри logs/: имя уже проверено регэкспом, путь нормализуется
            path = safe_log_path(self._logs_dir, name, stream)
        return await asyncio.to_thread(read_log_tail, path, lines)
