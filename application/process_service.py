"""Прикладной сервис процессов: статусы, действия, логи, синхронизация с БД."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from ai.config import AiConfig
from app_validation import is_valid_service_name, safe_log_path
from audit_log import log_audit
from db.repositories import ServiceRepository
from domain.errors import NotFoundError, ValidationError
from runtime import read_log_tail
from runtime.service_control import (
    build_pid_launch,
    get_service_controller,
    normalize_control_type,
)

CORE_PROCESSES = ("ai_worker", "llama_server", "plugin_worker")


class ProcessService:
    """Оркестрация действий над процессами и их отображения в БД."""

    def __init__(
        self,
        session: AsyncSession,
        process_manager,
        *,
        audit=log_audit,
        logs_dir: Optional[Path] = None,
        controller=None,
    ) -> None:
        self.session = session
        self.manager = process_manager
        self._audit = audit
        self._controller = controller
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
        # external/push-сервисы не являются процессами ОС, но должны
        # отображаться в таблице процессов со своей статистикой.
        if hasattr(self._services, "list"):
            try:
                services = await self._services.list()
            except Exception:  # noqa: BLE001 — тестовые репозитории могут не иметь list
                services = []
            existing = {str(item.get("name")) for item in items}
            for svc in services:
                mode = (svc.mode or "managed").strip().lower()
                if mode not in ("external", "push") or svc.name in existing:
                    continue
                items.append(self._virtual_process(svc, mode))
                existing.add(svc.name)
        config = AiConfig()
        return {
            "processes": items,
            "llm_provider": config.llm_provider,
            "llm_model": config.llm_model,
        }

    def _virtual_process(self, svc, mode: str) -> Dict[str, Any]:
        """Строка таблицы процессов для external/push-сервиса."""
        safe_name = re.sub(r"[^\w.-]+", "_", svc.name or "service")
        payload: Dict[str, Any] = {}
        if mode == "push" and svc.heartbeat_payload:
            try:
                parsed = json.loads(svc.heartbeat_payload)
                if isinstance(parsed, dict):
                    payload = parsed
            except (TypeError, ValueError):
                payload = {}
        memory_mb = payload.get("memory_mb")
        memory = None
        try:
            if memory_mb is not None:
                memory = float(memory_mb) * 1024 * 1024
            elif payload.get("memory") is not None:
                memory = float(payload["memory"])
        except (TypeError, ValueError):
            memory = None
        cpu = payload.get("cpu")
        try:
            cpu = float(cpu) if cpu is not None else None
        except (TypeError, ValueError):
            cpu = None
        threads = payload.get("threads")
        control_type = normalize_control_type(svc.control_type or "none")
        control_target = (svc.control_target or "").strip() if mode == "push" else ""
        controllable = mode == "push" and (
            control_type == "pid"
            or (control_type != "none" and bool(control_target))
        )
        note_parts = []
        if mode == "push":
            hostname = payload.get("hostname")
            if hostname:
                note_parts.append(f"host: {hostname}")
            if threads is not None:
                note_parts.append(f"threads: {threads}")
            if payload.get("handles") is not None:
                note_parts.append(f"handles: {payload.get('handles')}")
            if svc.last_heartbeat_at:
                note_parts.append(f"heartbeat: {svc.last_heartbeat_at}")
            if controllable:
                note_parts.append(
                    "control: pid"
                    if control_type == "pid"
                    else f"control: {control_type} {control_target}"
                )
        elif mode == "external" and svc.health_url:
            note_parts.append(svc.health_url)
        return {
            "name": svc.name,
            "title": svc.name,
            "source": mode,
            "mode": mode,
            "kind": "service",
            "status": svc.status or "unknown",
            "pid": payload.get("pid") if mode == "push" else None,
            "cpu": cpu,
            "memory": memory,
            "restarts": None,
            "uptime_seconds": payload.get("uptime_seconds") if mode == "push" else None,
            "error": "",
            "note": " · ".join(note_parts),
            "health_url": svc.health_url or "",
            "control_type": control_type if mode == "push" else "none",
            "control_target": control_target,
            "controllable": controllable,
            "heartbeat_at": (
                svc.last_heartbeat_at.isoformat() if svc.last_heartbeat_at else None
            ),
            "heartbeat": payload,
            "out_log": str(self._logs_dir / f"{safe_name}.out.log"),
            "err_log": str(self._logs_dir / f"{safe_name}.err.log"),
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
                if self._is_controlled_push(svc):
                    return await self._perform_control_action(svc, action)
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

    @staticmethod
    def _is_controlled_push(svc) -> bool:
        """Настроено ли управление push-сервисом (по имени или PID adopt)."""
        if (svc.mode or "").strip().lower() != "push":
            return False
        control_type = normalize_control_type(svc.control_type or "none")
        if control_type == "none":
            return False
        if control_type == "pid":
            return True
        return bool((svc.control_target or "").strip())

    @staticmethod
    def _heartbeat_payload(svc) -> dict:
        """Распарсить сохранённый heartbeat push-сервиса (dict или {})."""
        raw = getattr(svc, "heartbeat_payload", None)
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    async def _perform_control_action(self, svc, action: str) -> dict:
        """Действие start/stop/restart для push-сервиса через бэкенд управления."""
        controller = self._controller or get_service_controller()
        control_type = normalize_control_type(svc.control_type or "none")
        heartbeat = self._heartbeat_payload(svc)
        launch = None
        launch_error = ""
        if control_type == "pid" and action in ("start", "restart"):
            try:
                launch = build_pid_launch(
                    svc.name,
                    svc.source_path or "",
                    svc.start_command or "",
                )
            except ValueError as exc:
                launch_error = str(exc)
        result = await asyncio.to_thread(
            controller.action,
            svc.name,
            svc.control_type or "none",
            svc.control_target or "",
            action,
            heartbeat=heartbeat,
            launch=launch,
            launch_error=launch_error,
        )
        self._audit(
            "process.action",
            process=svc.name,
            operation=action,
            method=result.get("method"),
            status=result.get("status"),
            error=result.get("error") or None,
        )
        if result.get("ok"):
            status_value = str(result.get("status") or "unknown")
            await self._services.sync_process_status(
                svc.name,
                status_value,
                restarted=(action == "restart" and status_value == "online"),
                mark_control=True,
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
