"""Поиск/запуск локального веб-сервера менеджера для desktop-окна.

Режимы:
- если на целевом адресе уже отвечает менеджер (например, он установлен
  службой ОС), окно просто подключается к нему и не владеет сервером;
- иначе desktop-режим поднимает uvicorn в фоновом потоке этого же процесса на
  свободном порту и при закрытии окна штатно его останавливает (lifespan
  останавливает только managed-процессы/worker/локальную LLM; push-сервисы и
  внешние службы не затрагиваются).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
from typing import Any, Callable, Optional, Tuple

logger = logging.getLogger("desktop.server")

MANAGER_SERVICE_HEADER = "X-Manager-Service"
MANAGER_SERVICE_NAME = "manager_services"
DEFAULT_START_TIMEOUT = 90.0


def url_host(host: str) -> str:
    """Адрес для HTTP-запроса к серверу: wildcard-адреса заменяем на loopback."""
    value = str(host or "").strip()
    if value in ("", "0.0.0.0", "::", "[::]"):
        return "127.0.0.1"
    return value


def base_url_for(host: str, port: int, scheme: str = "http") -> str:
    """Собрать базовый URL локального менеджера (с IPv6-скобками при необходимости)."""
    target = url_host(host)
    if ":" in target and not target.startswith("["):
        target = f"[{target}]"
    return f"{scheme}://{target}:{int(port)}"


def probe_manager(base_url: str, timeout: float = 1.0) -> bool:
    """Проверить, что на ``base_url`` отвечает именно manager_services."""
    url = base_url.rstrip("/") + "/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            if int(getattr(response, "status", 200)) != 200:
                return False
            header = ""
            headers = getattr(response, "headers", None)
            if headers is not None:
                header = str(headers.get(MANAGER_SERVICE_HEADER) or "")
            if header and header != MANAGER_SERVICE_NAME:
                return False
            raw = response.read(1024).decode("utf-8", errors="replace")
        payload = json.loads(raw)
    except Exception:  # noqa: BLE001 — сервер может быть ещё не готов/чужой
        return False
    return isinstance(payload, dict) and payload.get("status") == "ok"


def bind_socket(
    host: str,
    preferred: int,
    *,
    attempts: int = 50,
) -> Tuple[socket.socket, int]:
    """Занять первый свободный порт начиная с ``preferred`` (сокет уже привязан)."""
    host_value = url_host(host)
    start = int(preferred)
    last_error: Optional[OSError] = None
    for port in range(start, min(65536, start + max(1, int(attempts)))):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":
                # На Unix SO_REUSEADDR нужен, чтобы не ждать TIME_WAIT;
                # на Windows он, наоборот, позволяет занять уже слушаемый порт.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host_value, port))
            actual = int(sock.getsockname()[1])
            return sock, actual
        except OSError as exc:
            last_error = exc
            try:
                sock.close()
            except OSError:
                pass
    detail = f": {last_error}" if last_error else ""
    raise OSError(
        f"не удалось занять свободный порт начиная с {start} ({host_value}){detail}"
    )


class ManagerServer:
    """uvicorn-сервер менеджера в фоновом потоке (владелец — desktop-окно)."""

    def __init__(
        self,
        host: str,
        port: int,
        sock: socket.socket,
        *,
        log_level: str = "info",
        access_log: bool = True,
        app: Any = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.sock = sock
        self.log_level = log_level
        self.access_log = access_log
        self._app = app
        self._server: Any = None
        self._thread: Optional[threading.Thread] = None
        self.error: Optional[BaseException] = None

    @property
    def url(self) -> str:
        return base_url_for(self.host, self.port)

    @property
    def is_alive(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def start(self) -> None:
        """Запустить сервер в фоновом daemon-потоке."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._run,
            name="manager-web",
            daemon=True,
        )
        self._thread.start()

    def _run(self) -> None:
        old_policy = None
        try:
            # На Windows ProactorEventLoop закрывает слушающий сокет при единичной
            # ошибке accept (WinError 64/10054) — используем Selector, как run.py.
            # Политика глобальна для процесса, поэтому после остановки сервера
            # возвращаем прежнюю (важно для тестов/встраивания в тот же процесс).
            if sys.platform == "win32":
                old_policy = asyncio.get_event_loop_policy()
                asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
            import uvicorn

            if self._app is None:
                from web.app import app as fastapi_app

                self._app = fastapi_app
            config = uvicorn.Config(
                self._app,
                host=self.host,
                port=self.port,
                log_level=self.log_level,
                log_config=None,
                loop="none",
                access_log=self.access_log,
            )
            server = uvicorn.Server(config)
            self._server = server
            server.run(sockets=[self.sock])
        except BaseException as exc:  # noqa: BLE001 — ошибку покажем в окне
            self.error = exc
            logger.exception("Фоновый веб-сервер desktop-режима завершился с ошибкой")
        finally:
            if old_policy is not None:
                try:
                    asyncio.set_event_loop_policy(old_policy)
                except Exception:  # noqa: BLE001
                    pass
            try:
                self.sock.close()
            except OSError:
                pass

    def wait_ready(
        self,
        timeout: float = DEFAULT_START_TIMEOUT,
        *,
        interval: float = 0.2,
        probe: Optional[Callable[[str, float], bool]] = None,
        cancel: Optional[Callable[[], bool]] = None,
    ) -> bool:
        """Дождаться ответа /health или завершения потока сервера."""
        check = probe or probe_manager
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            if cancel is not None and cancel():
                return False
            if self.error is not None:
                return False
            if self._thread is not None and not self._thread.is_alive():
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                if check(self.url, min(1.0, max(0.05, remaining))):
                    return True
            except Exception:  # noqa: BLE001 — пробуем ещё до таймаута
                pass
            time.sleep(min(max(0.05, float(interval)), remaining))

    def stop(self, timeout: float = 30.0) -> None:
        """Штатно остановить сервер (выполнит lifespan shutdown приложения)."""
        server = self._server
        if server is not None:
            try:
                server.should_exit = True
            except Exception:  # noqa: BLE001
                pass
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
            if thread.is_alive():
                if server is not None:
                    try:
                        server.force_exit = True
                    except Exception:  # noqa: BLE001
                        pass
                thread.join(5.0)
        try:
            self.sock.close()
        except OSError:
            pass
        self._thread = None

    def stop_in_background(self) -> None:
        """Запустить stop() в отдельном потоке (например, при выходе из меню)."""
        threading.Thread(
            target=self.stop,
            name="manager-web-stop",
            daemon=True,
        ).start()


__all__ = [
    "DEFAULT_START_TIMEOUT",
    "MANAGER_SERVICE_HEADER",
    "MANAGER_SERVICE_NAME",
    "ManagerServer",
    "base_url_for",
    "bind_socket",
    "probe_manager",
    "url_host",
]
