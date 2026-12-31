"""Единый клиент для сервисов: heartbeat/статистика и пересылка логов в менеджер.

Подключается в главный файл сервиса (без правки остального кода):

    from manager_client import ManagerClient
    client = ManagerClient.from_env("sAuth")   # MANAGER_URL/APP_TOKEN/SERVICE_NAME
    client.start()                             # heartbeat в фоне + stderr -> менеджер

Что отправляется:
- ``POST /api/heartbeat``: ``service_name``, ``threads``, ``memory_mb``, ``pid``,
  плюс произвольные поля из ``extra`` (очереди, RPS и т.п.);
- ``POST /api/services/<name>/logs``: строки stderr (ERROR/CRITICAL попадают в
  ``err.log`` менеджера, WARNING/INFO — в ``out.log``).

Только стандартная библиотека Python — модуль можно копировать в любой сервис.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

Transport = Callable[[str, Dict[str, Any], Dict[str, str]], Tuple[bool, str]]

_LEVEL_RE = re.compile(r"\b(CRITICAL|ERROR|WARNING|WARN|INFO|DEBUG)\b", re.IGNORECASE)


def process_memory_mb() -> float:
    """Потребление памяти текущим процессом в МБ (stdlib, Windows/Unix)."""
    try:
        if os.name == "nt":
            from ctypes import wintypes

            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _PMC()
            counters.cb = ctypes.sizeof(_PMC)
            psapi = ctypes.windll.psapi
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return round(counters.WorkingSetSize / (1024 * 1024), 2)
            return 0.0
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux: килобайты; macOS: байты
        return round(usage / (1024 if sys.platform != "darwin" else 1024 * 1024), 2)
    except Exception:  # noqa: BLE001
        return 0.0


class ManagerClient:
    """Клиент менеджера: heartbeat со статистикой и отправка логов."""

    def __init__(
        self,
        service_name: str,
        manager_url: str = "http://127.0.0.1:8000",
        token: str = "",
        *,
        timeout: float = 3.0,
        heartbeat_interval: float = 15.0,
        transport: Optional[Transport] = None,
    ) -> None:
        self.service_name = service_name
        self.manager_url = manager_url.rstrip("/")
        self.token = token.strip()
        self.timeout = timeout
        self.heartbeat_interval = max(1.0, float(heartbeat_interval))
        self._transport = transport or self._http_post
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._saved_stderr = None

    @classmethod
    def from_env(
        cls,
        service_name: Optional[str] = None,
        *,
        manager_url: Optional[str] = None,
        token: Optional[str] = None,
        heartbeat_interval: float = 15.0,
        transport: Optional[Transport] = None,
    ) -> "ManagerClient":
        name = (
            service_name
            or os.environ.get("MANAGER_SERVICE_NAME")
            or os.environ.get("SERVICE_NAME")
            or "unknown"
        )
        url = manager_url or os.environ.get("MANAGER_URL", "http://127.0.0.1:8000")
        tok = token if token is not None else os.environ.get("APP_TOKEN", "")
        return cls(
            name,
            url,
            tok,
            heartbeat_interval=heartbeat_interval,
            transport=transport,
        )

    # --- транспорт ---
    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-API-Token"] = self.token
        return headers

    def _http_post(
        self, url: str, payload: Dict[str, Any], headers: Dict[str, str]
    ) -> Tuple[bool, str]:
        data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
                return 200 <= int(getattr(response, "status", 200)) < 300, raw[:300]
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
            return False, f"HTTP {exc.code}: {body[:300]}"
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}: {exc}"

    def _post(self, path: str, payload: Dict[str, Any]) -> bool:
        ok, detail = self._transport(
            self.manager_url + path, payload, self._headers()
        )
        if not ok:
            print(f"[manager_client] {path}: {detail}", file=sys.stderr)
        return bool(ok)

    # --- heartbeat ---
    def collect_stats(self, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "service_name": self.service_name,
            "threads": threading.active_count(),
            "memory_mb": process_memory_mb(),
            "pid": os.getpid(),
        }
        if extra:
            payload.update(extra)
        return payload

    def send_heartbeat(self, extra: Optional[Dict[str, Any]] = None) -> bool:
        """Отправить heartbeat + статистику (потоки, память, доп. поля)."""
        return self._post("/api/heartbeat", self.collect_stats(extra))

    def start_heartbeat(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()

        def _loop() -> None:
            while not self._stop.is_set():
                try:
                    self.send_heartbeat()
                except Exception as exc:  # noqa: BLE001
                    print(f"[manager_client] heartbeat error: {exc}", file=sys.stderr)
                self._stop.wait(self.heartbeat_interval)

        self._thread = threading.Thread(
            target=_loop, name="manager-heartbeat", daemon=True
        )
        self._thread.start()

    # --- логи ---
    def send_log(
        self,
        level: str,
        message: str,
        *,
        stream: str = "stderr",
        extra: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Отправить одну запись лога в менеджер (err.log/out.log по уровню)."""
        path = (
            "/api/services/"
            + urllib.parse.quote(self.service_name, safe="")
            + "/logs"
        )
        payload: Dict[str, Any] = {
            "level": str(level or "ERROR").upper(),
            "stream": stream,
            "msg": str(message),
        }
        if extra:
            payload.update(extra)
        return self._post(path, payload)

    def redirect_stderr(self, default_level: str = "ERROR", *, tee: bool = True) -> None:
        """Перенаправить ``sys.stderr`` сервиса в лог менеджера (и tee в консоль)."""
        if self._saved_stderr is not None:
            return
        original = sys.stderr
        self._saved_stderr = original
        client = self

        class _Forwarder:
            def __init__(self) -> None:
                self._buf = ""

            def write(self, data):
                if not isinstance(data, str):
                    data = str(data)
                if tee:
                    try:
                        original.write(data)
                    except Exception:  # noqa: BLE001
                        pass
                self._buf += data
                while "\n" in self._buf:
                    line, self._buf = self._buf.split("\n", 1)
                    self._emit(line)
                return len(data)

            def _emit(self, line: str) -> None:
                line = line.rstrip("\r")
                if not line:
                    return
                match = _LEVEL_RE.search(line)
                level = (
                    "ERROR" if match and match.group(1).upper() == "WARN"
                    else (match.group(1).upper() if match else default_level)
                )
                if level == "WARN":
                    level = "WARNING"
                try:
                    client.send_log(level, line, stream="stderr")
                except Exception:  # noqa: BLE001
                    pass

            def flush(self) -> None:
                if self._buf:
                    self._emit(self._buf)
                    self._buf = ""
                try:
                    original.flush()
                except Exception:  # noqa: BLE001
                    pass

            def __getattr__(self, name):
                return getattr(original, name)

        sys.stderr = _Forwarder()

    def start(self, *, forward_stderr: bool = True, tee: bool = True) -> None:
        """Запустить heartbeat в фоне и (опционально) пересылку stderr."""
        if forward_stderr:
            self.redirect_stderr(tee=tee)
        self.start_heartbeat()

    def stop(self, *, restore_stderr: bool = True) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if restore_stderr and self._saved_stderr is not None:
            sys.stderr = self._saved_stderr
            self._saved_stderr = None


def install(
    service_name: Optional[str] = None,
    *,
    manager_url: Optional[str] = None,
    token: Optional[str] = None,
    heartbeat_interval: float = 15.0,
) -> ManagerClient:
    """Удобная точка входа: создать клиент и сразу запустить push."""
    client = ManagerClient.from_env(
        service_name,
        manager_url=manager_url,
        token=token,
        heartbeat_interval=heartbeat_interval,
    )
    client.start()
    return client


__all__ = ["ManagerClient", "install", "process_memory_mb"]
