"""Прикладной сервис плагинов: запуск в фоне, журнал задач, сбор логов."""

from __future__ import annotations

from typing import Any, Dict, Optional

from domain.errors import ConflictError, DomainError, NotFoundError, ValidationError
from plugins import PluginContext, get_plugin_class, list_plugins
from plugins.base import PLUGIN_EXECUTION_MODES

from .jobs import JobConflict, JobManager, jobs as default_jobs
from .plugin_context import build_plugin_context
from .plugin_process import PluginProcessExecutor


class PluginRunner:
    """Запуск плагинов и фоновых задач через ``JobManager``.

    Лёгкие плагины (``execution="thread"``) выполняются в потоке веб-процесса,
    тяжёлые (``execution="process"``) — в постоянном ``plugin_worker``.
    """

    def __init__(
        self,
        job_manager: Optional[JobManager] = None,
        process_manager=None,
        process_executor: Optional[PluginProcessExecutor] = None,
    ) -> None:
        self.job_manager = job_manager if job_manager is not None else default_jobs
        self.process_manager = process_manager
        self.process_executor = (
            process_executor
            if process_executor is not None
            else PluginProcessExecutor(process_manager)
        )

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
    def _run_in_web(self, plugin_cls) -> Any:
        """После выполнения process-плагина обновить кэш/воркер в веб-процессе."""

        def _post(result: Any) -> Any:
            if getattr(plugin_cls, "invalidate_rag_after", False):
                try:
                    from rag.cache import invalidate_cache

                    invalidate_cache()
                except Exception:  # noqa: BLE001 — сброс кэша не должен ломать job
                    pass
            if getattr(plugin_cls, "restart_worker_after", False):
                try:
                    restart = (
                        self.process_manager.restart_ai_worker()
                        if self.process_manager is not None
                        else {"ok": False, "detail": "process_manager не настроен"}
                    )
                except Exception as exc:  # noqa: BLE001
                    restart = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
                if isinstance(result, dict) and "restart_worker" in result:
                    result["restart_worker"] = restart
            return result

        return _post

    def _submit(
        self,
        plugin_cls,
        params: Dict[str, Any],
        *,
        kind: Optional[str] = None,
        title: Optional[str] = None,
    ) -> dict:
        mode = str(getattr(plugin_cls, "execution", "thread") or "thread").strip().lower()
        if mode not in PLUGIN_EXECUTION_MODES:
            raise ValidationError(
                f"неизвестный режим выполнения плагина '{plugin_cls.name}': {mode}"
            )
        if mode == "service":
            raise ValidationError(
                f"плагин '{plugin_cls.name}' выполняется как отдельный процесс "
                "и не запускается через /run"
            )

        if mode == "process":
            post = self._run_in_web(plugin_cls)

            def _run(progress) -> Any:
                result = self.process_executor.execute(plugin_cls.name, params, progress)
                return post(result)

        else:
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
