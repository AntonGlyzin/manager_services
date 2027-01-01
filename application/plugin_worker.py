"""Постоянный процесс-воркер для тяжёлых плагинов (``execution="process"``).

Запускается как managed-процесс ``plugin_worker`` (см. ``runtime/supervisor.py``)
и общается с веб-процессом по локальному HTTP (127.0.0.1).

Зачем отдельный процесс:
- тяжёлые RAG-плагины (эмбеддинги, cross-encoder) не делят GIL и память с
  FastAPI — даже зависание или падение воркера не роняет веб-консоль;
- модели загружаются один раз и переиспользуются между запусками;
- CPU-потоки моделей ограничены настройкой ``RAG_CPU_THREADS``.

API воркера:
- ``GET /health`` — готовность и текущая загрузка;
- ``POST /jobs`` — ``{"plugin": name, "params": {...}, "settings": {...}}`` → 202 ``{"id": ...}``;
- ``GET /jobs/<id>`` — ``queued | running | done | error``, прогресс, результат/ошибка.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time
import traceback
import uuid
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Deque, Dict, Optional
from urllib.parse import urlparse

from application.plugin_context import build_plugin_context
from application.plugin_protocol import DEFAULT_PLUGIN_WORKER_PORT, WORKER_HOST
from plugins import discover_plugins, get_plugin_class
from rag.runtime import configure_model_threads, resolve_model_threads

MAX_HISTORY = 100
_MAX_BODY_BYTES = 4 * 1024 * 1024

_lock = threading.RLock()
_jobs: Dict[str, dict] = {}
_order: Deque[str] = deque()
_queue: "queue.Queue[Optional[str]]" = queue.Queue()
_current_job_id: Optional[str] = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _trim_locked() -> None:
    while len(_order) > MAX_HISTORY:
        old_id = _order[0]
        job = _jobs.get(old_id)
        if job is not None and job.get("status") in ("queued", "running"):
            break
        old_id = _order.popleft()
        _jobs.pop(old_id, None)


def _submit(plugin: str, params: Dict[str, Any], settings: Dict[str, Any]) -> str:
    job_id = uuid.uuid4().hex[:12]
    with _lock:
        _jobs[job_id] = {
            "id": job_id,
            "plugin": plugin,
            "params": params,
            "settings": settings,
            "status": "queued",
            "progress": 0.0,
            "message": "в очереди",
            "result": None,
            "error": None,
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
        }
        _order.append(job_id)
        _trim_locked()
    _queue.put(job_id)
    return job_id


def _update(job_id: str, **fields: Any) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(fields)


def _run_job(job_id: str) -> None:
    global _current_job_id
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        snapshot = {
            "plugin": job["plugin"],
            "params": job.get("params") or {},
            "settings": job.get("settings") or {},
        }
    _current_job_id = job_id
    _update(
        job_id,
        status="running",
        started_at=_now(),
        message="запуск плагина",
    )
    try:
        # Актуальные эффективные настройки из веб-процесса (RAG_*, LLM_* и т.п.),
        # чтобы воркер не жил со старым снимком окружения.
        for key, value in (snapshot.get("settings") or {}).items():
            if isinstance(key, str) and value is not None:
                os.environ[key] = str(value)

        plugin_cls = get_plugin_class(snapshot["plugin"])
        if plugin_cls is None:
            raise RuntimeError(f"плагин '{snapshot['plugin']}' не найден в воркере")

        plugin = plugin_cls()
        ctx = build_plugin_context(None)

        def progress(percent: Any, message: str = "") -> None:
            try:
                value = float(percent)
            except (TypeError, ValueError):
                value = 0.0
            _update(
                job_id,
                progress=max(0.0, min(100.0, value)),
                message=str(message or ""),
            )

        result = plugin.run(ctx, snapshot["params"], progress)
    except Exception as exc:  # noqa: BLE001 — ошибка плагина не должна ронять воркер
        traceback.print_exc()
        _update(
            job_id,
            status="error",
            error=f"{type(exc).__name__}: {exc}",
            message="ошибка",
            finished_at=_now(),
        )
    else:
        _update(
            job_id,
            status="done",
            result=result,
            progress=100.0,
            message="готово",
            finished_at=_now(),
        )
    finally:
        _current_job_id = None


def _worker_loop() -> None:
    while True:
        job_id = _queue.get()
        if job_id is None:
            return
        _run_job(job_id)


def _health_payload() -> dict:
    with _lock:
        busy = _current_job_id is not None
        return {
            "status": "ok",
            "pid": os.getpid(),
            "busy": busy,
            "current_job": _current_job_id,
            "queued": _queue.qsize(),
            "model_threads": resolve_model_threads(),
        }


class _Handler(BaseHTTPRequestHandler):
    server_version = "PluginWorker/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        return

    def _send(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def _read_json(self) -> Dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > _MAX_BODY_BYTES:
            raise ValueError("payload too large")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON object expected")
        return data

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/health":
            self._send(200, _health_payload())
            return
        if path.startswith("/jobs/"):
            job_id = path.split("/", 2)[2]
            with _lock:
                job = dict(_jobs[job_id]) if job_id in _jobs else None
            if job is None:
                self._send(404, {"detail": "job not found"})
            else:
                # Служебные поля не отдаём наружу.
                job.pop("settings", None)
                self._send(200, job)
            return
        self._send(404, {"detail": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path != "/jobs":
            self._send(404, {"detail": "not found"})
            return
        try:
            body = self._read_json()
        except Exception as exc:  # noqa: BLE001
            self._send(400, {"detail": f"invalid json: {exc}"})
            return
        plugin = str(body.get("plugin") or "").strip()
        if not plugin:
            self._send(400, {"detail": "plugin required"})
            return
        params = body.get("params")
        if not isinstance(params, dict):
            params = {}
        settings = body.get("settings")
        if not isinstance(settings, dict):
            settings = {}
        job_id = _submit(plugin, params, settings)
        self._send(202, {"id": job_id})


def create_server(host: str = WORKER_HOST, port: int = DEFAULT_PLUGIN_WORKER_PORT) -> ThreadingHTTPServer:
    """Создать HTTP-сервер воркера (используется и в тестах)."""
    server = ThreadingHTTPServer((host, int(port)), _Handler)
    server.daemon_threads = True
    return server


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Plugin Worker (тяжёлые плагины)")
    parser.add_argument("--host", default=WORKER_HOST)
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PLUGIN_WORKER_PORT", DEFAULT_PLUGIN_WORKER_PORT)),
    )
    args = parser.parse_args(argv)

    threads = configure_model_threads(import_torch=False)
    discover_plugins(force=True)
    worker = threading.Thread(target=_worker_loop, name="plugin-worker", daemon=True)
    worker.start()
    server = create_server(args.host, args.port)
    print(
        f"[plugin_worker] listening on http://{args.host}:{args.port} "
        f"pid={os.getpid()} threads={threads}",
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        _queue.put(None)
        try:
            server.server_close()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
