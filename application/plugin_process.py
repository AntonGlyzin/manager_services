"""Клиент к постоянному plugin_worker (выполнение CPU-тяжёлых плагинов).

Веб-процесс не запускает RAG/модели у себя: ``PluginRunner`` для плагинов с
``execution = "process"`` отправляет задачу воркеру и транслирует прогресс в
``JobManager``. Воркер — managed-процесс ``plugin_worker`` (супервизор),
поэтому он виден в таблице процессов, пишет логи в ``logs/plugin_worker.*``
и может быть перезапущен/остановлен как обычный процесс.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

from app_config import get_settings_store
from application.plugin_protocol import DEFAULT_PLUGIN_WORKER_PORT, WORKER_HOST
from settings.schema import DEFAULTS, SETTINGS

ProgressFn = Callable[[float, str], None]

_HEALTH_TIMEOUT = 1.0
_REQUEST_TIMEOUT = 10.0
_POLL_INTERVAL = 0.15
_STARTUP_TIMEOUT = 30.0
_MAX_POLL_FAILURES = 20


def _settings_snapshot() -> Dict[str, str]:
    """Эффективные несекретные настройки для передачи воркеру."""
    store = get_settings_store()
    snapshot: Dict[str, str] = {}
    for key, default in DEFAULTS.items():
        spec = SETTINGS.get(key)
        if spec is not None and spec.secret:
            continue
        snapshot[key] = str(store.get(key, default) or "")
    return snapshot


class PluginProcessExecutor:
    """Отправка задач в plugin_worker и ожидание результата с прогрессом."""

    def __init__(
        self,
        process_manager=None,
        *,
        host: str = WORKER_HOST,
        port: int = DEFAULT_PLUGIN_WORKER_PORT,
        base_url: Optional[str] = None,
    ) -> None:
        self.process_manager = process_manager
        self.host = host
        self.port = int(port)
        self.base_url = (base_url or f"http://{host}:{self.port}").rstrip("/")

    # --- HTTP ---
    def _request(
        self,
        method: str,
        path: str,
        payload: Optional[dict] = None,
        *,
        timeout: float = _REQUEST_TIMEOUT,
    ) -> Tuple[int, Any]:
        url = self.base_url + path
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
                status = int(getattr(response, "status", 200))
                try:
                    body = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    body = raw
                return status, body
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read().decode("utf-8", errors="replace")
                body = json.loads(raw) if raw else {}
            except Exception:  # noqa: BLE001
                body = ""
            return int(exc.code), body

    def healthy(self, timeout: float = _HEALTH_TIMEOUT) -> bool:
        try:
            status, body = self._request("GET", "/health", timeout=timeout)
        except Exception:  # noqa: BLE001
            return False
        return status == 200 and isinstance(body, dict) and body.get("status") == "ok"

    def _worker_running(self) -> Optional[bool]:
        if self.process_manager is None:
            return None
        getter = getattr(self.process_manager, "get", None)
        if getter is None:
            return None
        try:
            proc = getter("plugin_worker")
        except Exception:  # noqa: BLE001
            return None
        if proc is None:
            return None
        is_running = getattr(proc, "is_running", None)
        if callable(is_running):
            return bool(is_running())
        return None

    def ensure_worker(self) -> None:
        """Убедиться, что plugin_worker запущен и отвечает на /health."""
        if self.healthy():
            return
        if self.process_manager is not None:
            starter = getattr(self.process_manager, "start", None)
            if callable(starter):
                try:
                    starter("plugin_worker")
                except Exception:  # noqa: BLE001 — проверим здоровье ниже
                    pass
        deadline = time.monotonic() + _STARTUP_TIMEOUT
        while time.monotonic() < deadline:
            if self.healthy():
                return
            if self._worker_running() is False and time.monotonic() > deadline - _STARTUP_TIMEOUT + 3.0:
                # Даём процессу шанс стартовать, затем проверяем ошибку запуска.
                status_getter = getattr(self.process_manager, "get", None)
                error = ""
                if status_getter is not None:
                    proc = status_getter("plugin_worker")
                    if proc is not None:
                        try:
                            error = str(proc.status().get("error") or "")
                        except Exception:  # noqa: BLE001
                            error = ""
                if error:
                    raise RuntimeError(f"plugin_worker не запустился: {error}")
            time.sleep(0.2)
        raise RuntimeError(
            f"plugin_worker не отвечает на {self.base_url}/health за {_STARTUP_TIMEOUT:.0f} с "
            "(см. logs/plugin_worker.err.log)"
        )

    def execute(
        self,
        plugin_name: str,
        params: Dict[str, Any],
        progress: Optional[ProgressFn] = None,
    ) -> Any:
        """Выполнить плагин в воркере; вернуть результат или бросить RuntimeError."""
        self.ensure_worker()
        try:
            status, body = self._request(
                "POST",
                "/jobs",
                {
                    "plugin": plugin_name,
                    "params": params or {},
                    "settings": _settings_snapshot(),
                },
            )
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"plugin_worker недоступен: {exc}") from exc
        if status not in (200, 202) or not isinstance(body, dict) or not body.get("id"):
            raise RuntimeError(f"plugin_worker отклонил задачу: HTTP {status}: {body}")
        worker_job_id = str(body["id"])

        failures = 0
        last_progress = -1.0
        last_message = ""
        while True:
            try:
                status, job = self._request("GET", f"/jobs/{worker_job_id}")
                failures = 0
            except Exception as exc:  # noqa: BLE001
                failures += 1
                running = self._worker_running()
                if running is False or failures >= _MAX_POLL_FAILURES:
                    raise RuntimeError(
                        f"plugin_worker недоступен во время выполнения {plugin_name}: {exc}"
                    ) from exc
                time.sleep(_POLL_INTERVAL)
                continue

            if status == 404:
                raise RuntimeError(
                    f"plugin_worker потерял задачу {worker_job_id} ({plugin_name}) — "
                    "возможно, процесс был перезапущен"
                )
            if status != 200 or not isinstance(job, dict):
                raise RuntimeError(f"plugin_worker: HTTP {status}: {job}")

            job_status = str(job.get("status") or "")
            if progress is not None:
                try:
                    value = float(job.get("progress") or 0.0)
                except (TypeError, ValueError):
                    value = 0.0
                message = str(job.get("message") or "")
                if value != last_progress or message != last_message:
                    last_progress = value
                    last_message = message
                    progress(value, message)

            if job_status == "done":
                return job.get("result")
            if job_status == "error":
                detail = str(job.get("error") or "ошибка плагина")
                raise RuntimeError(detail)
            time.sleep(_POLL_INTERVAL)


__all__ = ["PluginProcessExecutor"]
