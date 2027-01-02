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

Только стандартная библиотека Python — пакет ``manager-client`` (wheel) можно
поставить в venv любого сервиса или скопировать один файл вручную.
"""

from __future__ import annotations

__version__ = "0.2.2"

import ctypes
import json
import logging
import os
import platform
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime
from typing import Any, Callable, Deque, Dict, Optional, Tuple

Transport = Callable[[str, Dict[str, Any], Dict[str, str]], Tuple[bool, str]]

# Ориентир uptime: момент импорта клиента (обычно совпадает со стартом сервиса).
_PROCESS_STARTED_MONO = time.monotonic()
try:
    _HOSTNAME = socket.gethostname()
except Exception:  # noqa: BLE001
    _HOSTNAME = ""

_LEVEL_RE = re.compile(r"\b(CRITICAL|ERROR|WARNING|WARN|INFO|DEBUG)\b", re.IGNORECASE)
_LOG_LEVEL_RANK = {
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}


def _normalize_log_level(value: Any, default: str = "ERROR") -> str:
    """Привести уровень лога к одному из DEBUG/INFO/WARNING/ERROR/CRITICAL."""
    if value is None or not str(value).strip():
        return default
    raw = str(value).strip().upper()
    if raw == "WARN":
        return "WARNING"
    if raw == "FATAL":
        return "CRITICAL"
    return raw if raw in _LOG_LEVEL_RANK else default


def process_memory_stats() -> Tuple[float, float]:
    """Вернуть (текущая, пиковая) память процесса в МБ (stdlib, Windows/Unix)."""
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
            # Без argtypes/restype 64-битный pseudo-handle и структура
            # передаются неверно, и GetProcessMemoryInfo возвращает 0.
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_PMC),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return (
                    round(counters.WorkingSetSize / (1024 * 1024), 2),
                    round(counters.PeakWorkingSetSize / (1024 * 1024), 2),
                )
            return 0.0, 0.0
        import resource

        divider = 1024 if sys.platform != "darwin" else 1024 * 1024
        peak = round(
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / divider, 2
        )
        current = peak
        try:
            with open("/proc/self/statm", "r", encoding="ascii") as fh:
                pages = int(fh.read().split()[1])
            current = round(
                pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024), 2
            )
        except Exception:  # noqa: BLE001 — macOS/ограничения proc
            pass
        return current, peak
    except Exception:  # noqa: BLE001
        return 0.0, 0.0


def process_memory_mb() -> float:
    """Текущая память процесса в МБ (совместимый враппер process_memory_stats)."""
    return process_memory_stats()[0]


def process_start_time() -> Optional[float]:
    """Время старта процесса (Unix-секунды) или None, если недоступно.

    Используется менеджером для безопасного PID adopt: при переиспользовании
    PID время старта и исполняемый файл не совпадут с данными heartbeat.
    """
    try:
        if os.name == "nt":
            from ctypes import wintypes

            class _FILETIME(ctypes.Structure):
                _fields_ = [
                    ("dwLowDateTime", ctypes.c_uint32),
                    ("dwHighDateTime", ctypes.c_uint32),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.GetProcessTimes.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_FILETIME),
                ctypes.POINTER(_FILETIME),
                ctypes.POINTER(_FILETIME),
                ctypes.POINTER(_FILETIME),
            ]
            kernel32.GetProcessTimes.restype = wintypes.BOOL
            creation = _FILETIME()
            exit_time = _FILETIME()
            kernel = _FILETIME()
            user = _FILETIME()
            if not kernel32.GetProcessTimes(
                kernel32.GetCurrentProcess(),
                ctypes.byref(creation),
                ctypes.byref(exit_time),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                return None
            ticks = (int(creation.dwHighDateTime) << 32) | int(
                creation.dwLowDateTime
            )
            return ticks / 10_000_000.0 - 11644473600.0
        btime = None
        with open("/proc/stat", "r", encoding="ascii", errors="replace") as fh:
            for line in fh:
                if line.startswith("btime "):
                    btime = int(line.split()[1])
                    break
        if btime is None:
            return None
        with open(
            f"/proc/{os.getpid()}/stat", "r", encoding="ascii", errors="replace"
        ) as fh:
            raw = fh.read()
        after_comm = raw.rsplit(")", 1)[1].split()
        start_ticks = int(after_comm[19])  # поле 22 (starttime)
        clk = float(os.sysconf("SC_CLK_TCK"))
        return float(btime) + start_ticks / clk
    except Exception:  # noqa: BLE001 — идентичность не должна ломать heartbeat
        return None


def process_executable() -> str:
    """Путь к исполняемому файлу текущего процесса (или пустая строка)."""
    try:
        if os.name == "nt":
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [
                wintypes.DWORD,
                wintypes.BOOL,
                wintypes.DWORD,
            ]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(0x1000, False, os.getpid())
            if not handle:
                return sys.executable or ""
            try:
                size = wintypes.DWORD(32768)
                buffer = ctypes.create_unicode_buffer(size.value)
                if kernel32.QueryFullProcessImageNameW(
                    handle, 0, buffer, ctypes.byref(size)
                ):
                    return buffer.value
            finally:
                kernel32.CloseHandle(handle)
        else:
            return os.readlink(f"/proc/{os.getpid()}/exe")
    except Exception:  # noqa: BLE001
        pass
    return sys.executable or ""


def process_uptime_seconds() -> float:
    """Uptime процесса с момента импорта клиента, секунд."""
    return round(max(0.0, time.monotonic() - _PROCESS_STARTED_MONO), 1)


def process_handle_count() -> Optional[int]:
    """Число открытых хендлов (Windows) / файловых дескрипторов (Unix) или None."""
    try:
        if os.name == "nt":
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.GetProcessHandleCount.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.GetProcessHandleCount.restype = wintypes.BOOL
            count = wintypes.DWORD()
            if kernel32.GetProcessHandleCount(
                kernel32.GetCurrentProcess(), ctypes.byref(count)
            ):
                return int(count.value)
            return None
        return len(os.listdir("/proc/self/fd"))
    except Exception:  # noqa: BLE001
        return None


def process_cpu_times() -> float:
    """Суммарное процессорное время процесса (user+kernel) в секундах."""
    try:
        if os.name == "nt":
            from ctypes import wintypes

            class _FILETIME(ctypes.Structure):
                _fields_ = [
                    ("dwLowDateTime", wintypes.DWORD),
                    ("dwHighDateTime", wintypes.DWORD),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.GetProcessTimes.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_FILETIME),
                ctypes.POINTER(_FILETIME),
                ctypes.POINTER(_FILETIME),
                ctypes.POINTER(_FILETIME),
            ]
            kernel32.GetProcessTimes.restype = wintypes.BOOL
            creation = _FILETIME()
            exit_time = _FILETIME()
            kernel = _FILETIME()
            user = _FILETIME()
            ok = kernel32.GetProcessTimes(
                kernel32.GetCurrentProcess(),
                ctypes.byref(creation),
                ctypes.byref(exit_time),
                ctypes.byref(kernel),
                ctypes.byref(user),
            )
            if not ok:
                return 0.0

            def _to_seconds(ft: "_FILETIME") -> float:
                ticks = (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)
                return ticks / 10_000_000.0  # 100-нс интервалы

            return _to_seconds(kernel) + _to_seconds(user)
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF)
        return float(usage.ru_utime + usage.ru_stime)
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
        timeout: float = 5.0,
        heartbeat_interval: float = 15.0,
        transport: Optional[Transport] = None,
        error_log_interval: float = 60.0,
        min_log_level: str = "ERROR",
        extra_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        recent_log_lines: int = 200,
        log_connection_events: bool = True,
        log_connection_errors: bool = True,
    ) -> None:
        self.service_name = service_name
        self.manager_url = manager_url.rstrip("/")
        self.token = token.strip()
        self.timeout = timeout
        self.heartbeat_interval = max(1.0, float(heartbeat_interval))
        self.error_log_interval = max(0.0, float(error_log_interval))
        # Логировать только переходы состояния связи (первое подключение,
        # восстановление), а не каждый успешный heartbeat.
        self.log_connection_events = bool(log_connection_events)
        # Можно полностью отключить диагностику недоступности менеджера
        # (полезно, когда менеджер запускают окном и закрывают на ночь).
        self.log_connection_errors = bool(log_connection_errors)
        # По умолчанию пересылаем только ошибки (ERROR/CRITICAL): по ним
        # создаются инциденты, а INFO/WARNING не засоряют сеть и файлы логов.
        self.min_log_level = _normalize_log_level(min_log_level, "ERROR")
        self._min_log_rank = _LOG_LEVEL_RANK[self.min_log_level]
        # Дополнительные метрики сервиса (queue, rps, active_requests и т.п.):
        # вызываются на каждом heartbeat и сливаются с базовой статистикой.
        self.extra_provider = extra_provider
        # Локальный кольцевой буфер последних логов (включая INFO/WARNING,
        # которые не пересылаются постоянно): по запросу менеджера клиент
        # отправит снимок, чтобы AI видел контекст перед ошибкой.
        self.recent_log_lines = max(10, min(int(recent_log_lines or 200), 1000))
        self._recent_logs: Deque[dict] = deque(maxlen=self.recent_log_lines)
        self._recent_lock = threading.Lock()
        self._transport = transport or self._http_post
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._saved_stderr = None
        # Состояние анти-спама и короткой паузы после сетевой ошибки:
        # если менеджер недоступен, сервис не блокируется на каждом логе и
        # не засыпает stderr одинаковыми сообщениями.
        self._state_lock = threading.Lock()
        self._fail_streak = 0
        self._backoff_until = 0.0
        self._error_state: Dict[str, Dict[str, Any]] = {}
        self._connected = False
        # Для CPU% храним прошлый замер (время, процессорные секунды).
        self._cpu_wall = time.monotonic()
        self._cpu_times = process_cpu_times()
        # Уровень текущей записи logging (для многострочных трейсбеков).
        self._tls = threading.local()
        self._patched_handlers: list[tuple[logging.Handler, Any, Any]] = []

    @classmethod
    def from_env(
        cls,
        service_name: Optional[str] = None,
        *,
        manager_url: Optional[str] = None,
        token: Optional[str] = None,
        heartbeat_interval: float = 15.0,
        transport: Optional[Transport] = None,
        min_log_level: Optional[str] = None,
        extra_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        recent_log_lines: Optional[int] = None,
        log_connection_events: Optional[bool] = None,
        log_connection_errors: Optional[bool] = None,
        error_log_interval: Optional[float] = None,
    ) -> "ManagerClient":
        name = (
            service_name
            or os.environ.get("MANAGER_SERVICE_NAME")
            or os.environ.get("SERVICE_NAME")
            or "unknown"
        )
        url = manager_url or os.environ.get("MANAGER_URL", "http://127.0.0.1:8000")
        tok = token if token is not None else os.environ.get("APP_TOKEN", "")
        level = (
            min_log_level
            if min_log_level is not None
            else os.environ.get("MANAGER_LOG_LEVEL", "ERROR")
        )
        if recent_log_lines is None:
            try:
                recent_log_lines = int(os.environ.get("MANAGER_LOG_BUFFER_LINES", "200"))
            except ValueError:
                recent_log_lines = 200
        if log_connection_events is None:
            log_connection_events = os.environ.get(
                "MANAGER_LOG_CONNECT", "0"
            ).strip().lower() not in ("0", "false", "no", "off")
        if log_connection_errors is None:
            log_connection_errors = os.environ.get(
                "MANAGER_LOG_CONNECT_ERRORS", "0"
            ).strip().lower() not in ("0", "false", "no", "off")
        if error_log_interval is None:
            try:
                error_log_interval = float(
                    os.environ.get("MANAGER_LOG_ERROR_INTERVAL", "60")
                )
            except (TypeError, ValueError):
                error_log_interval = 60.0
        return cls(
            name,
            url,
            tok,
            heartbeat_interval=heartbeat_interval,
            transport=transport,
            min_log_level=level,
            extra_provider=extra_provider,
            recent_log_lines=recent_log_lines,
            log_connection_events=log_connection_events,
            log_connection_errors=log_connection_errors,
            error_log_interval=error_log_interval,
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
                return 200 <= int(getattr(response, "status", 200)) < 300, raw[:8000]
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
            return False, f"HTTP {exc.code}: {body[:300]}"
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}: {exc}"

    def _diag_stream(self):
        """Поток для диагностики: исходный stderr (не наш перехватчик).

        Если писать ошибку в подменённый ``sys.stderr``, её снова попытаются
        отправить в менеджер → рекурсия и лавина одинаковых сообщений.
        """
        return self._saved_stderr if self._saved_stderr is not None else sys.stderr

    def _log_event(self, message: str) -> None:
        """Напечатать событие связи с менеджером в исходный stderr."""
        if not self.log_connection_events:
            return
        try:
            print(f"[manager_client] {message}", file=self._diag_stream())
        except Exception:  # noqa: BLE001 — диагностика не должна ломать сервис
            pass

    def _log_failure(self, path: str, detail: str) -> None:
        """Напечатать ошибку с троттлингом (не чаще ``error_log_interval``).

        Номер попытки и счётчик подавленных повторов в stderr не выводим:
        диагностика остаётся короткой, а факт «менеджер недоступен» понятен
        из текста ошибки и периодичности сообщения.
        """
        now = time.monotonic()
        with self._state_lock:
            state = self._error_state.get(path)
            if state is None:
                state = {"detail": detail, "at": 0.0}
                self._error_state[path] = state
            if state["detail"] == detail and now - state["at"] < self.error_log_interval:
                return
            state["detail"] = detail
            state["at"] = now
        if not self.log_connection_errors:
            return
        try:
            print(f"[manager_client] {path}: {detail}", file=self._diag_stream())
        except Exception:  # noqa: BLE001 — диагностика не должна ломать сервис
            pass

    def _post_raw(
        self,
        path: str,
        payload: Dict[str, Any],
        *,
        affect_backoff: bool = True,
    ) -> Tuple[bool, str]:
        now = time.monotonic()
        with self._state_lock:
            if now < self._backoff_until:
                # менеджер недавно был недоступен — не блокируем сервис
                return False, ""
        try:
            ok, detail = self._transport(
                self.manager_url + path, payload, self._headers()
            )
        except Exception as exc:  # noqa: BLE001 — транспорт не должен ронять сервис
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        if ok:
            if affect_backoff:
                with self._state_lock:
                    was_connected = self._connected
                    had_failures = self._fail_streak > 0
                    self._connected = True
                    self._fail_streak = 0
                    self._backoff_until = 0.0
                    self._error_state.clear()
                if not was_connected:
                    self._log_event(f"подключён к {self.manager_url}")
                elif had_failures:
                    self._log_event(
                        f"подключение восстановлено: {self.manager_url}"
                    )
            return True, str(detail or "")
        if affect_backoff:
            with self._state_lock:
                self._fail_streak = min(self._fail_streak + 1, 6)
                backoff = min(15.0, 2.0 ** (self._fail_streak - 1))
                self._backoff_until = now + backoff
        self._log_failure(path, detail)
        return False, str(detail or "")

    def _post(self, path: str, payload: Dict[str, Any]) -> bool:
        ok, _detail = self._post_raw(path, payload)
        return ok

    def _record_recent(
        self, level: str, message: str, stream: str, ts: Optional[str] = None
    ) -> None:
        record = {
            "ts": ts
            or datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "level": level,
            "stream": stream,
            "msg": str(message)[:4000],
        }
        with self._recent_lock:
            self._recent_logs.append(record)

    def _send_diagnostics(self, request_id: str, lines: Optional[int] = None) -> None:
        """Отправить менеджеру снимок последних логов по запросу."""
        try:
            limit = int(lines or self.recent_log_lines)
        except (TypeError, ValueError):
            limit = self.recent_log_lines
        with self._recent_lock:
            logs = list(self._recent_logs)
        if limit > 0:
            logs = logs[-limit:]
        path = (
            "/api/services/"
            + urllib.parse.quote(self.service_name, safe="")
            + "/diagnostics"
        )
        self._post_raw(
            path,
            {"request_id": request_id, "logs": logs},
            affect_backoff=False,
        )

    def _handle_response_diagnostics(self, detail: str) -> None:
        """Обработать ответ менеджера с запросом снимка логов."""
        if not detail:
            return
        try:
            data = json.loads(detail)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        request = data.get("diagnostics")
        if not isinstance(request, dict):
            return
        request_id = str(request.get("id") or "")
        if not request_id:
            return
        try:
            self._send_diagnostics(request_id, request.get("lines"))
        except Exception:  # noqa: BLE001
            pass

    # --- heartbeat ---
    def _cpu_percent(self) -> float:
        """Загрузка процесса в % (100% = одно ядро) с прошлого замера."""
        now = time.monotonic()
        times = process_cpu_times()
        with self._state_lock:
            wall_prev = self._cpu_wall
            times_prev = self._cpu_times
            self._cpu_wall = now
            self._cpu_times = times
        delta_wall = now - wall_prev
        delta_cpu = times - times_prev
        if delta_wall <= 0 or delta_cpu < 0:
            return 0.0
        return round(delta_cpu / delta_wall * 100.0, 1)

    def collect_stats(self, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        memory_mb, peak_memory_mb = process_memory_stats()
        payload: Dict[str, Any] = {
            "service_name": self.service_name,
            "client_version": __version__,
            "hostname": _HOSTNAME,
            "python_version": platform.python_version(),
            "threads": threading.active_count(),
            "memory_mb": memory_mb,
            "peak_memory_mb": peak_memory_mb,
            "cpu": self._cpu_percent(),
            "uptime_seconds": process_uptime_seconds(),
            "pid": os.getpid(),
        }
        start_time = process_start_time()
        if start_time is not None:
            payload["process_start_time"] = start_time
        executable = process_executable()
        if executable:
            payload["executable"] = executable
        handles = process_handle_count()
        if handles is not None:
            payload["handles"] = handles
        provider_extra = None
        if self.extra_provider is not None:
            try:
                value = self.extra_provider()
                if isinstance(value, dict):
                    provider_extra = value
            except Exception:  # noqa: BLE001 — метрики сервиса не должны ломать heartbeat
                provider_extra = None
        if provider_extra:
            payload.update(provider_extra)
        if extra:
            payload.update(extra)
        return payload

    def send_heartbeat(self, extra: Optional[Dict[str, Any]] = None) -> bool:
        """Отправить heartbeat + статистику (CPU, память, потоки, доп. поля)."""
        ok, detail = self._post_raw("/api/heartbeat", self.collect_stats(extra))
        if ok:
            self._handle_response_diagnostics(detail)
        return ok

    def start_heartbeat(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()

        def _loop() -> None:
            while not self._stop.is_set():
                try:
                    self.send_heartbeat()
                except Exception as exc:  # noqa: BLE001
                    self._log_failure("heartbeat", str(exc))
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
        """Отправить одну запись лога в менеджер (err.log/out.log по уровню).

        Записи ниже ``min_log_level`` (по умолчанию ERROR) не отправляются;
        возвращается True как признак штатной фильтрации.
        """
        normalized = _normalize_log_level(
            level, default="ERROR" if not str(level or "").strip() else "INFO"
        )
        ts = datetime.now().astimezone().isoformat(timespec="milliseconds")
        # В буфер пишем все уровни (включая отфильтрованные): по запросу
        # менеджера они уйдут снимком как контекст перед ошибкой.
        self._record_recent(normalized, str(message), stream, ts)
        if _LOG_LEVEL_RANK[normalized] < self._min_log_rank:
            return True
        path = (
            "/api/services/"
            + urllib.parse.quote(self.service_name, safe="")
            + "/logs"
        )
        payload: Dict[str, Any] = {
            "level": normalized,
            "stream": stream,
            "msg": str(message),
            "ts": ts,
        }
        if extra:
            payload.update(extra)
        ok, detail = self._post_raw(path, payload)
        if ok:
            self._handle_response_diagnostics(detail)
        return ok

    @staticmethod
    def _iter_stream_handlers():
        """Все StreamHandler'ы зарегистрированных логгеров (без дублей)."""
        loggers = [logging.getLogger()]
        for value in list(logging.Logger.manager.loggerDict.values()):
            if isinstance(value, logging.Logger):
                loggers.append(value)
        seen = set()
        for logger in loggers:
            for handler in list(getattr(logger, "handlers", ())):
                if id(handler) in seen:
                    continue
                seen.add(id(handler))
                if isinstance(handler, logging.StreamHandler):
                    yield handler

    def redirect_stderr(self, default_level: str = "ERROR", *, tee: bool = True) -> None:
        """Перенаправить ``sys.stderr`` (и logging StreamHandler'ы) в менеджер.

        ``logging.StreamHandler`` запоминает ``sys.stderr`` в момент создания,
        поэтому одного подмена ``sys.stderr`` недостаточно: обработчики,
        созданные до ``start()``, продолжали бы писать мимо менеджера.
        """
        if self._saved_stderr is not None:
            return
        # Локальный запуск менеджером (PID adopt): stdout/stderr уже обёрнуты
        # supervisor/sitecustomize и пишут JSONL в logs/ напрямую. Повторный
        # перехват дал бы дубли ошибок (файл + HTTP push).
        if os.environ.get("MANAGER_CLIENT_STDIO_SUPERVISED", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        ):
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
                # Уровень из logging-записи (может быть многострочной).
                hint = getattr(client._tls, "level", None)
                if hint:
                    level = str(hint).upper()
                else:
                    match = _LEVEL_RE.search(line)
                    level = (
                        "ERROR"
                        if match and match.group(1).upper() == "WARN"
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

        forwarder = _Forwarder()
        sys.stderr = forwarder

        # Подключаем уже созданные logging-обработчики (ConsoleHandler и т.п.).
        for handler in self._iter_stream_handlers():
            if isinstance(handler, logging.FileHandler):
                continue
            old_stream = getattr(handler, "stream", None)
            if old_stream not in (original, None, getattr(sys, "__stderr__", None)):
                continue
            original_emit = handler.emit

            def make_emit(orig_emit):
                def emit(record):
                    previous = getattr(client._tls, "level", None)
                    client._tls.level = getattr(record, "levelname", None)
                    try:
                        return orig_emit(record)
                    finally:
                        client._tls.level = previous

                return emit

            try:
                handler.emit = make_emit(original_emit)  # type: ignore[method-assign]
                handler.setStream(forwarder)
            except Exception:  # noqa: BLE001
                try:
                    handler.emit = original_emit  # type: ignore[method-assign]
                except Exception:  # noqa: BLE001
                    pass
                continue
            self._patched_handlers.append((handler, original_emit, old_stream))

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
            for handler, original_emit, old_stream in self._patched_handlers:
                try:
                    handler.emit = original_emit  # type: ignore[method-assign]
                    if old_stream is not None:
                        handler.setStream(old_stream)
                except Exception:  # noqa: BLE001
                    pass
            self._patched_handlers.clear()
            sys.stderr = self._saved_stderr
            self._saved_stderr = None


_installed_clients: Dict[str, ManagerClient] = {}
_install_lock = threading.Lock()


def install(
    service_name: Optional[str] = None,
    *,
    manager_url: Optional[str] = None,
    token: Optional[str] = None,
    heartbeat_interval: float = 15.0,
    transport: Optional[Transport] = None,
    min_log_level: Optional[str] = None,
    extra_provider: Optional[Callable[[], Dict[str, Any]]] = None,
    recent_log_lines: Optional[int] = None,
    log_connection_events: Optional[bool] = None,
    log_connection_errors: Optional[bool] = None,
    error_log_interval: Optional[float] = None,
    forward_stderr: bool = True,
    tee: bool = True,
) -> ManagerClient:
    """Удобная точка входа: создать клиент и сразу запустить push.

    Повторный вызов в том же процессе с теми же сервисом/URL возвращает уже
    запущенный клиент (не плодит потоки heartbeat).
    """
    with _install_lock:
        client = ManagerClient.from_env(
            service_name,
            manager_url=manager_url,
            token=token,
            heartbeat_interval=heartbeat_interval,
            transport=transport,
            min_log_level=min_log_level,
            extra_provider=extra_provider,
            recent_log_lines=recent_log_lines,
            log_connection_events=log_connection_events,
            log_connection_errors=log_connection_errors,
            error_log_interval=error_log_interval,
        )
        key = f"{os.getpid()}|{client.manager_url}|{client.service_name}"
        existing = _installed_clients.get(key)
        if (
            existing is not None
            and existing._thread is not None
            and existing._thread.is_alive()
        ):
            return existing
        client.start(forward_stderr=forward_stderr, tee=tee)
        _installed_clients[key] = client
        return client


def _is_testing_process() -> bool:
    """Тесты/APP_ENV=test: упрощённый авто-запуск не должен стартовать потоки."""
    env = os.environ
    if env.get("PYTEST_CURRENT_TEST"):
        return True
    if env.get("APP_ENV", "").strip().lower() == "test":
        return True
    return env.get("APP_TESTING", "").strip().lower() in ("1", "true", "yes", "on")


def auto_install(
    service_name: Optional[str] = None,
    **kwargs: Any,
) -> Optional[ManagerClient]:
    """Упрощённый запуск из ``settings.py`` сервиса.

    Запускает push-клиент, если не тестовый процесс и не задан
    ``MANAGER_CLIENT_DISABLED=1``/``MANAGER_CLIENT_ENABLED=0``. Повторный вызов
    идемпотентен. Возвращает клиент или ``None`` (если запуск отключён/тесты).
    """
    env = os.environ
    if _is_testing_process():
        return None
    if env.get("MANAGER_CLIENT_DISABLED", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return None
    enabled = env.get("MANAGER_CLIENT_ENABLED")
    if enabled is not None and enabled.strip().lower() not in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return None
    return install(service_name, **kwargs)


__all__ = [
    "ManagerClient",
    "auto_install",
    "install",
    "process_executable",
    "process_handle_count",
    "process_memory_mb",
    "process_memory_stats",
    "process_start_time",
    "process_uptime_seconds",
]
