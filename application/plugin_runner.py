"""Прикладной сервис плагинов: запуск в фоне, журнал задач, сбор логов."""

from __future__ import annotations

from typing import Any, Dict, Optional

from domain.errors import ConflictError, DomainError, NotFoundError, ValidationError
from plugins import PluginContext, get_plugin_class, list_plugins

from .jobs import JobConflict, JobManager, jobs as default_jobs
from .plugin_context import build_plugin_context


class PluginRunner:
    """Запуск плагинов и фоновых задач через ``JobManager``."""

    def __init__(
        self,
        job_manager: Optional[JobManager] = None,
        process_manager=None,
    ) -> None:
        self.job_manager = job_manager if job_manager is not None else default_jobs
        self.process_manager = process_manager

    # --- каталог и журнал ---
    def list_plugins(self) -> list[dict]:
        return list_plugins()

    def list_jobs(self, limit: int = 30) -> list[dict]:
        return self.job_manager.list_recent(limit=limit)

    def get_job(self, job_id: str) -> dict:
        job = self.job_manager.get(job_id)
        if job is None:
            raise NotFoundError("job not found")
        return job

    # --- запуск ---
    def _submit(
        self,
        plugin_cls,
        params: Dict[str, Any],
        *,
        kind: Optional[str] = None,
        title: Optional[str] = None,
    ) -> dict:
        plugin = plugin_cls()
        ctx: PluginContext = build_plugin_context(self.process_manager)

        def _run(progress) -> Any:
            return plugin.run(ctx, params, progress)

        try:
            return self.job_manager.submit(
                kind or plugin_cls.name,
                title or plugin_cls.title,
                _run,
                lock_key=plugin_cls.lock_key_for(params),
            )
        except JobConflict as exc:
            raise ConflictError(
                str(exc),
                detail={"message": str(exc), "job": exc.active_job.to_dict()},
            ) from exc

    def submit_plugin(self, name: str, raw_params: Optional[Dict[str, Any]] = None) -> dict:
        """Запустить плагин по имени с проверкой параметров."""
        plugin_cls = get_plugin_class(name)
        if plugin_cls is None:
            raise NotFoundError(f"плагин '{name}' не найден")
        try:
            params = plugin_cls.coerce_params(raw_params or {})
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        return self._submit(plugin_cls, params)

    def submit_collect_logs(self, svc) -> dict:
        """Запустить сбор шаблонов логов для сервиса из БД."""
        if not (svc.source_path or "").strip():
            raise ValidationError(
                "у сервиса не указан путь к исходникам (source_path)"
            )
        plugin_cls = get_plugin_class("collect_logs")
        if plugin_cls is None:
            raise DomainError("плагин collect_logs не найден")
        params = plugin_cls.coerce_params(
            {
                "service_name": svc.name,
                "source_path": svc.source_path,
                "logging_type": svc.logging_type or "python_logging",
            }
        )
        return self._submit(
            plugin_cls,
            params,
            kind="collect_logs",
            title=f"Сбор логов: {svc.name}",
        )
