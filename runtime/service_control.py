"""Управление push-сервисами по имени службы/процесса и adopt по PID.

Бэкенды:
- ``windows_service`` — Windows SCM через ``sc.exe start/stop/query``;
- ``systemd`` — ``systemctl start/stop/restart`` (Linux/Unix);
- ``pm2`` — существующий ``Pm2Backend`` (``pm2 start/stop/restart``);
- ``pid`` — adopt локального процесса по PID из heartbeat: перед
  остановкой проверяется идентичность процесса (hostname, время старта,
  исполняемый файл), чтобы не убить чужой процесс при переиспользовании PID;
  start/restart выполняются только при заданной команде запуска
  (``source_path``/``start_command``).

Команды выполняются локально на машине менеджера без shell-склейки
(список аргументов), цели проверяются на безопасный формат.
"""

from __future__ import annotations

import ctypes
import locale
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from app_config import get_settings_store
from app_paths import APP_DIR, LOGS_DIR, SUPERVISOR_DIR

from .backends.pm2 import Pm2Backend
from .platform import CREATE_NO_WINDOW, kill_process_tree
from .process import DEFAULT_ENTRYPOINTS, python_script_command, split_command

CONTROL_TYPES = ("none", "windows_service", "systemd", "pm2", "pid")
CONTROL_ACTIONS = ("start", "stop", "restart")

_TARGET_MAX_LEN = 200
# Управляющие символы/переводы строк не допускаем: имя передаётся в аргументы
# внешних команд, и оно не должно ломать вывод/парсинг.
_TARGET_BAD_RE = re.compile(r"[\x00-\x1f\x7f]")

# Коды sc.exe: служба уже запущена / ещё не запущена (не ошибка для действия).
_SC_ALREADY_RUNNING = 1056
_SC_NOT_STARTED = 1062

# CREATE_NEW_PROCESS_GROUP + CREATE_NO_WINDOW: процесс не показывается окном
# консоли и не привязан к Job Object менеджера (переживает его перезапуск).
_CREATE_NEW_PROCESS_GROUP = 0x00000200

# Допуск сравнения времени старта процесса (секунды): клиент и менеджер
# вычисляют его одним и тем же способом, но ОС может отдавать разную точность.
_PROCESS_START_TOLERANCE = 1.0

_MISSING_IDENTITY_ERROR = (
    "heartbeat не содержит идентичности процесса "
    "(process_start_time/executable) — обновите manager-client "
    "для безопасного PID adopt"
)


def normalize_control_type(value: Optional[str]) -> str:
    """Нормализовать тип управления (пусто/None → ``none``)."""
    raw = (value or "none").strip().lower()
    return raw or "none"


def validate_control_target(target: Optional[str]) -> str:
    """Проверить и вернуть имя цели управления (иначе ``ValueError``)."""
    clean = (target or "").strip()
    if not clean:
        raise ValueError("control_target не может быть пустым")
    if len(clean) > _TARGET_MAX_LEN:
        raise ValueError(
            f"control_target слишком длинный (максимум {_TARGET_MAX_LEN} символов)"
        )
    if _TARGET_BAD_RE.search(clean):
        raise ValueError("control_target содержит недопустимые символы")
    # Защита от подстановки опции вместо имени (например, "-f" для pm2).
    if clean.startswith("-"):
        raise ValueError("control_target не может начинаться с '-'")
    return clean


def is_valid_control_target(target: Optional[str]) -> bool:
    """Быстрая проверка корректности имени цели управления."""
    try:
        validate_control_target(target)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# Идентичность локального процесса и запуск по команде (PID adopt)
# ---------------------------------------------------------------------------


class _FILETIME(ctypes.Structure):
    """Структура FILETIME для WinAPI GetProcessTimes."""

    _fields_ = [
        ("dwLowDateTime", ctypes.c_uint32),
        ("dwHighDateTime", ctypes.c_uint32),
    ]


def _filetime_to_unix(ft) -> float:
    """FILETIME (100-нс интервалы с 1601) → Unix-секунды."""
    ticks = (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)
    return ticks / 10_000_000.0 - 11644473600.0


def _linux_boot_time() -> Optional[int]:
    """Время загрузки системы (btime) из ``/proc/stat``."""
    try:
        with open("/proc/stat", "r", encoding="ascii", errors="replace") as fh:
            for line in fh:
                if line.startswith("btime "):
                    return int(line.split()[1])
    except Exception:  # noqa: BLE001
        return None
    return None


def _linux_stat_start_time(pid: int) -> Tuple[Optional[float], bool]:
    """Вернуть (start_time, exists) процесса по ``/proc/<pid>/stat``."""
    stat_path = f"/proc/{pid}/stat"
    try:
        with open(stat_path, "r", encoding="ascii", errors="replace") as fh:
            raw = fh.read()
    except FileNotFoundError:
        return None, False
    except OSError:
        return None, True
    try:
        after_comm = raw.rsplit(")", 1)[1].split()
        start_ticks = int(after_comm[19])  # поле 22 (starttime)
        btime = _linux_boot_time()
        clk = float(os.sysconf("SC_CLK_TCK"))
        if btime is None:
            return None, True
        return float(btime) + start_ticks / clk, True
    except Exception:  # noqa: BLE001
        return None, True


def query_process_identity(pid: int) -> Dict[str, Any]:
    """Сведения о локальном процессе: exists, start_time, executable, error.

    Используются те же формулы, что и в ``manager_client`` (start_time),
    поэтому клиент и менеджер сравнивают одинаковые значения.
    """
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return {
            "exists": False,
            "start_time": None,
            "executable": "",
            "error": f"некорректный pid: {pid!r}",
        }
    if pid_int <= 0:
        return {
            "exists": False,
            "start_time": None,
            "executable": "",
            "error": f"некорректный pid: {pid!r}",
        }
    if os.name == "nt":
        return _windows_process_identity(pid_int)
    return _posix_process_identity(pid_int)


def _windows_process_identity(pid: int) -> Dict[str, Any]:
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    ERROR_INVALID_PARAMETER = 87
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        err = ctypes.get_last_error()
        if err == ERROR_INVALID_PARAMETER:
            return {
                "exists": False,
                "start_time": None,
                "executable": "",
                "error": "",
            }
        return {
            "exists": False,
            "start_time": None,
            "executable": "",
            "error": f"OpenProcess({pid}) failed: Windows error {err}",
        }
    try:
        creation = _FILETIME()
        exit_time = _FILETIME()
        kernel = _FILETIME()
        user = _FILETIME()
        start_time: Optional[float] = None
        error = ""
        if kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            start_time = _filetime_to_unix(creation)
        else:
            error = f"GetProcessTimes({pid}) failed: Windows error {ctypes.get_last_error()}"
        executable = ""
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(
            handle, 0, buffer, ctypes.byref(size)
        ):
            executable = buffer.value
        return {
            "exists": True,
            "start_time": start_time,
            "executable": executable,
            "error": error,
        }
    finally:
        kernel32.CloseHandle(handle)


def _posix_process_identity(pid: int) -> Dict[str, Any]:
    start_time, exists = _linux_stat_start_time(pid)
    if not exists:
        return {
            "exists": False,
            "start_time": None,
            "executable": "",
            "error": "",
        }
    executable = ""
    try:
        executable = os.readlink(f"/proc/{pid}/exe")
    except FileNotFoundError:
        # процесс успел завершиться
        return {
            "exists": False,
            "start_time": None,
            "executable": "",
            "error": "",
        }
    except OSError:
        executable = ""
    error = ""
    if start_time is None:
        error = f"не удалось определить время старта процесса {pid}"
    return {
        "exists": True,
        "start_time": start_time,
        "executable": executable,
        "error": error,
    }


def terminate_process(pid: int, timeout: float = 5.0) -> str:
    """Завершить локальный процесс (Windows — дерево процессов, Unix — сигналы).

    Возвращает текст ошибки или пустую строку при успехе.
    """
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return f"некорректный pid: {pid!r}"
    timeout = max(0.0, float(timeout))
    if os.name == "nt":
        kill_process_tree(pid_int, timeout=timeout)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            info = query_process_identity(pid_int)
            if info.get("error"):
                return str(info["error"])
            if not info.get("exists"):
                return ""
            time.sleep(0.1)
        info = query_process_identity(pid_int)
        if info.get("error"):
            return str(info["error"])
        if not info.get("exists"):
            return ""
        return f"процесс {pid_int} не завершился за {timeout:.0f} с"
    import signal

    try:
        os.kill(pid_int, signal.SIGTERM)
    except ProcessLookupError:
        return ""
    except PermissionError as exc:
        return f"нет прав завершить процесс {pid_int}: {exc}"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = query_process_identity(pid_int)
        if info.get("error"):
            return str(info["error"])
        if not info.get("exists"):
            return ""
        time.sleep(0.1)
    try:
        os.kill(pid_int, signal.SIGKILL)
    except ProcessLookupError:
        return ""
    except PermissionError as exc:
        return f"нет прав завершить процесс {pid_int}: {exc}"
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        info = query_process_identity(pid_int)
        if info.get("error"):
            return str(info["error"])
        if not info.get("exists"):
            return ""
        time.sleep(0.05)
    return f"процесс {pid_int} не завершился после SIGKILL"


def build_pid_launch(
    name: str, source_path: str = "", start_command: str = ""
) -> Dict[str, Any]:
    """Собрать команду запуска для PID adopt (без sitecustomize-обёртки).

    Если ``start_command`` задана — разбирается через ``shlex``; иначе
    выводится из ``source_path`` (каталог с main.py/app.py/__main__.py/run.py,
    .py-файл или готовый исполняемый файл). Возвращает ``{"command", "cwd"}``.
    """
    path = Path(source_path).expanduser() if (source_path or "").strip() else None
    cwd = APP_DIR
    explicit = (start_command or "").strip()
    command = []
    if explicit:
        command = split_command(explicit)
        if not command:
            raise ValueError("пустая команда запуска")
        if path and path.exists():
            cwd = path if path.is_dir() else path.parent
    elif path is None:
        raise ValueError("для start/restart нужен source_path или start_command")
    elif not path.exists():
        raise ValueError(f"путь к исходникам не найден: {path}")
    elif path.is_dir():
        cwd = path
        entrypoint = next(
            (item for item in DEFAULT_ENTRYPOINTS if (path / item).is_file()), None
        )
        if entrypoint is None:
            raise ValueError(
                "в каталоге не найден main.py/app.py/__main__.py/run.py — "
                "укажите команду запуска вручную"
            )
        command = python_script_command(entrypoint)
    else:
        cwd = path.parent
        if path.suffix.lower() == ".py":
            command = python_script_command(str(path))
        else:
            command = [str(path)]
    return {"command": command, "cwd": str(cwd)}


class ServiceController:
    """Выполнение start/stop/restart над службой ОС, pm2 или локальным PID."""

    def __init__(
        self,
        *,
        pm2_backend: Optional[Pm2Backend] = None,
        runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
        which: Optional[Callable[[str], Optional[str]]] = None,
        sleep: Optional[Callable[[float], None]] = None,
        platform_name: Optional[str] = None,
        windows_timeout: float = 15.0,
        windows_poll_interval: float = 0.5,
        identity_fn: Optional[Callable[[int], Dict[str, Any]]] = None,
        terminate_fn: Optional[Callable[[int, float], str]] = None,
        popen: Optional[Callable[..., object]] = None,
        hostname_fn: Optional[Callable[[], str]] = None,
        logs_dir: Optional[Path] = None,
        settings_store=None,
    ) -> None:
        self._pm2 = pm2_backend or Pm2Backend()
        self._runner = runner or self._default_run
        self._which = which or shutil.which
        self._sleep = sleep or time.sleep
        self._platform = platform_name if platform_name is not None else os.name
        self._windows_timeout = max(0.05, float(windows_timeout))
        self._windows_poll_interval = max(0.01, float(windows_poll_interval))
        self._identity = identity_fn or query_process_identity
        self._terminate_fn = terminate_fn or terminate_process
        self._popen = popen or subprocess.Popen
        self._hostname_fn = hostname_fn or socket.gethostname
        self._logs_dir = Path(logs_dir) if logs_dir is not None else LOGS_DIR
        self._settings = (
            settings_store if settings_store is not None else get_settings_store()
        )

    # --- запуск внешних команд ---
    def _default_run(self, command, timeout: float = 10.0):
        try:
            encoding = locale.getpreferredencoding(False) or "utf-8"
        except Exception:  # noqa: BLE001
            encoding = "utf-8"
        return subprocess.run(
            command,
            shell=False,
            capture_output=True,
            text=True,
            encoding=encoding,
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )

    @staticmethod
    def _proc_text(proc) -> str:
        """Собрать вывод команды (stdout/stderr) для detail/ошибки."""
        parts = [
            part.strip()
            for part in (
                getattr(proc, "stdout", "") or "",
                getattr(proc, "stderr", "") or "",
            )
            if part and part.strip()
        ]
        return " | ".join(parts)[:500]

    def availability(self, control_type: str) -> Tuple[bool, str]:
        """Доступен ли бэкенд на этой машине; (False, причина) при недоступности."""
        ctype = normalize_control_type(control_type)
        if ctype == "none":
            return False, "управление сервисом не настроено"
        if ctype == "windows_service":
            if self._platform != "nt":
                return False, "windows_service доступен только на Windows"
            if not (self._which("sc.exe") or self._which("sc")):
                return False, "sc.exe не найден в PATH"
            return True, ""
        if ctype == "systemd":
            if self._platform == "nt":
                return False, "systemd доступен только на Linux/Unix"
            if not self._which("systemctl"):
                return False, "systemctl не найден в PATH"
            return True, ""
        if ctype == "pm2":
            if not self._pm2.available():
                return False, "pm2 не найден в PATH"
            return True, ""
        if ctype == "pid":
            return True, ""
        return False, f"неизвестный тип управления: {control_type}"

    # --- публичное действие ---
    def action(
        self,
        service_name: str,
        control_type: str,
        control_target: str,
        action: str,
        *,
        heartbeat: Optional[Dict[str, Any]] = None,
        launch: Optional[Dict[str, Any]] = None,
        launch_error: str = "",
    ) -> Dict[str, object]:
        """Выполнить действие управления и вернуть нормализованный результат."""
        ctype = normalize_control_type(control_type)
        if ctype == "none":
            title = service_name
        elif ctype == "pid":
            title = "pid: adopt"
        else:
            title = f"{ctype}: {control_target}"
        base: Dict[str, object] = {
            "name": service_name,
            "title": title,
            "source": "push",
            "mode": "push",
            "method": ctype,
            "control_type": ctype,
            "control_target": "" if ctype == "pid" else (control_target or ""),
        }
        if action not in CONTROL_ACTIONS:
            raise ValueError("действие: start | stop | restart")
        if ctype == "none":
            return self._result(base, False, "unknown", "управление сервисом не настроено")
        target = ""
        if ctype != "pid":
            try:
                target = validate_control_target(control_target)
            except ValueError as exc:
                return self._result(base, False, "errored", str(exc))
            base["title"] = f"{ctype}: {target}"
            base["control_target"] = target
        available, reason = self.availability(ctype)
        if not available:
            return self._result(base, False, "errored", reason)
        try:
            if ctype == "windows_service":
                return self._windows_action(base, target, action)
            if ctype == "systemd":
                return self._systemd_action(base, target, action)
            if ctype == "pm2":
                return self._pm2_action(base, target, action)
            return self._pid_action(
                base,
                service_name,
                action,
                heartbeat=heartbeat,
                launch=launch,
                launch_error=launch_error,
            )
        except Exception as exc:  # noqa: BLE001 — команда/таймаут не должны ронять API
            return self._result(
                base,
                False,
                "errored",
                f"{type(exc).__name__}: {exc}",
            )

    @staticmethod
    def _result(
        base: Dict[str, object],
        ok: bool,
        status: str,
        error: str = "",
        detail: str = "",
    ) -> Dict[str, object]:
        result = dict(base)
        result.update(
            {
                "ok": bool(ok),
                "status": status,
                "error": error,
                "detail": detail,
            }
        )
        return result

    # --- Windows service (sc.exe) ---
    def _sc(self, args, timeout: float = 10.0):
        exe = self._which("sc.exe") or self._which("sc") or "sc.exe"
        return self._runner([exe, *args], timeout=timeout)

    @staticmethod
    def _parse_sc_state(output: str) -> Optional[int]:
        """Извлечь числовой код состояния из вывода ``sc query``.

        Вывод ``sc.exe`` локализован, поэтому сначала ищем английский STATE,
        затем строку с числом состояния 1..7 и известным названием, затем
        любую строку вида ``<поле> : <1..7> <слово>``.
        """
        text = output or ""
        match = re.search(r"STATE\s*:\s*(\d+)", text, re.IGNORECASE)
        if match:
            return int(match.group(1))
        match = re.search(
            r":\s*([1-7])\s+(?:STOPPED|START_PENDING|STOP_PENDING|RUNNING|"
            r"CONTINUE_PENDING|PAUSE_PENDING|PAUSED)\b",
            text,
            re.IGNORECASE,
        )
        if match:
            return int(match.group(1))
        match = re.search(r":\s*([1-7])\s+\S+", text)
        return int(match.group(1)) if match else None

    def _windows_state(self, target: str) -> Tuple[Optional[int], str]:
        proc = self._sc(["query", target])
        if proc.returncode != 0:
            detail = self._proc_text(proc)
            return None, detail or f"sc query завершился с кодом {proc.returncode}"
        state = self._parse_sc_state(proc.stdout or "")
        if state is None:
            return None, "не удалось определить состояние службы из вывода sc query"
        return state, ""

    def _wait_windows_state(
        self, target: str, desired: Tuple[int, ...], timeout: float
    ) -> Tuple[Optional[int], str]:
        deadline = time.monotonic() + timeout
        state: Optional[int] = None
        while True:
            state, err = self._windows_state(target)
            if state is None:
                return None, err
            if state in desired:
                return state, ""
            if time.monotonic() >= deadline:
                return state, (
                    f"служба '{target}' не перешла в состояние {desired} "
                    f"за {timeout:.0f} с (текущее: {state})"
                )
            self._sleep(self._windows_poll_interval)

    def _windows_stop(self, target: str) -> Tuple[bool, str, str]:
        proc = self._sc(["stop", target])
        rc = int(proc.returncode)
        detail = self._proc_text(proc)
        if rc == _SC_NOT_STARTED:
            return True, "", detail
        if rc != 0:
            return False, detail or f"sc stop завершился с кодом {rc}", detail
        state, err = self._wait_windows_state(
            target, (1,), self._windows_timeout
        )
        if state is None:
            return False, err, detail
        if state != 1:
            return False, err or f"служба '{target}' не остановилась", detail
        return True, "", detail

    def _windows_start(self, target: str) -> Tuple[bool, str, str]:
        proc = self._sc(["start", target])
        rc = int(proc.returncode)
        detail = self._proc_text(proc)
        if rc == _SC_ALREADY_RUNNING:
            return True, "", detail
        if rc != 0:
            return False, detail or f"sc start завершился с кодом {rc}", detail
        state, err = self._wait_windows_state(
            target, (4,), self._windows_timeout
        )
        if state is None:
            return False, err, detail
        if state != 4:
            return False, err or f"служба '{target}' не запустилась", detail
        return True, "", detail

    def _windows_action(
        self, base: Dict[str, object], target: str, action: str
    ) -> Dict[str, object]:
        if action == "stop":
            ok, error, detail = self._windows_stop(target)
        elif action == "start":
            ok, error, detail = self._windows_start(target)
        else:
            ok, error, detail = self._windows_stop(target)
            if ok:
                ok, error, detail2 = self._windows_start(target)
                detail = detail2 or detail
        status = ("stopped" if action == "stop" else "online") if ok else "errored"
        return self._result(base, ok, status, error, detail)

    # --- systemd ---
    def _systemd_action(
        self, base: Dict[str, object], target: str, action: str
    ) -> Dict[str, object]:
        proc = self._runner(["systemctl", action, target], timeout=15.0)
        rc = int(proc.returncode)
        detail = self._proc_text(proc)
        ok = rc == 0
        error = "" if ok else (detail or f"systemctl {action} завершился с кодом {rc}")
        status = ("stopped" if action == "stop" else "online") if ok else "errored"
        return self._result(base, ok, status, error, detail)

    # --- pm2 ---
    def _pm2_action(
        self, base: Dict[str, object], target: str, action: str
    ) -> Dict[str, object]:
        try:
            processes = self._pm2.by_name()
        except Exception as exc:  # noqa: BLE001
            return self._result(
                base, False, "errored", f"не удалось получить список pm2: {exc}"
            )
        if target not in processes:
            return self._result(
                base, False, "errored", f"процесс '{target}' не найден в pm2"
            )
        result = self._pm2.action([action, target], target)
        ok = bool(result.get("ok"))
        detail = str(result.get("detail") or "")
        error = "" if ok else (detail or f"pm2 {action} завершился с ошибкой")
        status = ("stopped" if action == "stop" else "online") if ok else "errored"
        return self._result(base, ok, status, error, detail)

    # --- PID adopt ---
    def _resolve_heartbeat_pid(
        self, heartbeat: Optional[Dict[str, Any]]
    ) -> Tuple[Optional[int], Optional[float], Optional[str], str]:
        """Проверить hostname и извлечь идентичность процесса из heartbeat.

        Возвращает ``(pid, start_time, executable, error)``. ``pid=None`` без
        ошибки означает, что heartbeat ещё не содержит pid (сервис не слал).
        """
        hb = heartbeat if isinstance(heartbeat, dict) else {}
        pid_raw = hb.get("pid")
        if pid_raw in (None, ""):
            return None, None, None, ""
        try:
            pid = int(pid_raw)
        except (TypeError, ValueError):
            return None, None, None, f"некорректный pid в heartbeat: {pid_raw!r}"
        if pid <= 0:
            return None, None, None, f"некорректный pid в heartbeat: {pid_raw!r}"
        host = str(hb.get("hostname") or "").strip()
        local_host = str(self._hostname_fn() or "").strip()
        if not host:
            return (
                pid,
                None,
                None,
                "в heartbeat нет hostname — невозможно подтвердить машину",
            )
        if local_host and host.casefold() != local_host.casefold():
            return (
                pid,
                None,
                None,
                (
                    f"heartbeat пришёл с другой машины ({host}); менеджер работает "
                    f"на {local_host}: PID adopt поддерживается только для локального процесса"
                ),
            )
        start_raw = hb.get("process_start_time")
        executable = str(hb.get("executable") or "").strip()
        if start_raw is None and not executable:
            return pid, None, None, _MISSING_IDENTITY_ERROR
        start_time: Optional[float] = None
        if start_raw is not None:
            try:
                start_time = float(start_raw)
            except (TypeError, ValueError):
                return (
                    pid,
                    None,
                    None,
                    f"некорректный process_start_time в heartbeat: {start_raw!r}",
                )
        return pid, start_time, executable or None, ""

    def _inspect_pid(
        self,
        pid: int,
        expected_start: Optional[float],
        expected_exe: Optional[str],
    ) -> Tuple[str, str]:
        """Сверить локальный процесс с идентичностью из heartbeat.

        Возвращает ``(state, error)``, где state ∈ ``match``/``missing``/
        ``mismatch``/``error``.
        """
        try:
            info = self._identity(pid)
        except Exception as exc:  # noqa: BLE001
            return "error", f"не удалось получить сведения о процессе {pid}: {exc}"
        if not isinstance(info, dict):
            return "error", f"не удалось получить сведения о процессе {pid}"
        if info.get("error"):
            return "error", str(info["error"])
        if not info.get("exists"):
            return "missing", ""
        local_start = info.get("start_time")
        if expected_start is not None:
            try:
                if local_start is None or abs(
                    float(local_start) - float(expected_start)
                ) > _PROCESS_START_TOLERANCE:
                    return "mismatch", ""
            except (TypeError, ValueError):
                return "mismatch", ""
        if expected_exe:
            local_exe = str(info.get("executable") or "")
            if not local_exe:
                return "mismatch", ""
            if os.path.normcase(os.path.normpath(local_exe)) != os.path.normcase(
                os.path.normpath(str(expected_exe))
            ):
                return "mismatch", ""
        return "match", ""

    def _local_pid_state(self, pid: int) -> Tuple[str, str]:
        """Проверить только наличие локального PID (без сверки идентичности)."""
        try:
            info = self._identity(pid)
        except Exception as exc:  # noqa: BLE001
            return "error", f"не удалось проверить процесс {pid}: {exc}"
        if not isinstance(info, dict):
            return "error", f"не удалось проверить процесс {pid}"
        if info.get("error"):
            return "error", str(info["error"])
        return ("exists" if info.get("exists") else "missing"), ""

    def _terminate(self, pid: int) -> str:
        try:
            return str(self._terminate_fn(pid, 5.0) or "")
        except Exception as exc:  # noqa: BLE001
            return f"{type(exc).__name__}: {exc}"

    def _start_pid_process(
        self, service_name: str, launch: Dict[str, Any]
    ) -> Tuple[bool, Optional[int], str, str]:
        command = [str(item) for item in (launch.get("command") or [])]
        cwd = str(launch.get("cwd") or APP_DIR)
        if not command:
            return False, None, "пустая команда запуска", ""
        env = os.environ.copy()
        env.setdefault("PYTHONUNBUFFERED", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYINSTALLER_SUPPRESS_SPLASH_SCREEN", "1")
        env["SERVICE_NAME"] = service_name
        exe_name = Path(command[0]).name.lower()
        is_python = (
            re.match(r"^pythonw?(?:\d+(?:\.\d+)*)?(?:\.exe)?$", exe_name)
            is not None
        )
        try:
            log_mode = str(
                self._settings.get("PID_LAUNCH_LOG_MODE", "push_errors")
                or "push_errors"
            ).strip().lower()
        except Exception:  # noqa: BLE001
            log_mode = "push_errors"
        def _setting_int(key: str, default: int) -> int:
            try:
                return int(self._settings.get(key, default))
            except (TypeError, ValueError):
                return default

        capture_all = is_python and log_mode == "all_jsonl"
        raw_rotate = is_python and not capture_all
        safe_name = re.sub(r"[^\w.-]+", "_", service_name or "service")
        if capture_all:
            # Режим all_jsonl: sitecustomize превращает stdout/stderr в JSONL
            # (как managed), а manager-client не перехватывает stderr повторно
            # и не дублирует записи через HTTP.
            existing_pythonpath = env.get("PYTHONPATH", "")
            pythonpath = str(SUPERVISOR_DIR)
            if existing_pythonpath:
                pythonpath += os.pathsep + existing_pythonpath
            env["PYTHONPATH"] = pythonpath
            env["PROJECT_ROOT"] = str(APP_DIR)
            env["MANAGER_CLIENT_STDIO_SUPERVISED"] = "1"
            env.pop("SUPERVISOR_STDIO_MODE", None)
            out_path = self._logs_dir / f"{safe_name}.out.log"
            err_path = self._logs_dir / f"{safe_name}.err.log"
        elif raw_rotate:
            # Режим push_errors: sitecustomize оборачивает stdout/stderr
            # ротируемыми raw-файлами (размер ограничен настройками), а
            # manager-client активен и шлёт только ERROR/CRITICAL в err.log;
            # контекст до ошибки хранится в кольцевом буфере клиента.
            existing_pythonpath = env.get("PYTHONPATH", "")
            pythonpath = str(SUPERVISOR_DIR)
            if existing_pythonpath:
                pythonpath += os.pathsep + existing_pythonpath
            env["PYTHONPATH"] = pythonpath
            env["PROJECT_ROOT"] = str(APP_DIR)
            env.pop("MANAGER_CLIENT_STDIO_SUPERVISED", None)
            out_path = self._logs_dir / f"{safe_name}.stdio.out.log"
            err_path = self._logs_dir / f"{safe_name}.stdio.err.log"
            env["SUPERVISOR_STDIO_MODE"] = "raw_rotate"
            env["SUPERVISOR_STDIO_OUT_PATH"] = str(out_path)
            env["SUPERVISOR_STDIO_ERR_PATH"] = str(err_path)
            env["SUPERVISOR_STDIO_MAX_BYTES"] = str(
                _setting_int("PID_STDIO_LOG_MAX_BYTES", 5 * 1024 * 1024)
            )
            env["SUPERVISOR_STDIO_BACKUP_COUNT"] = str(
                _setting_int("PID_STDIO_LOG_BACKUP_COUNT", 2)
            )
        else:
            # Нативные exe: sitecustomize недоступен, raw-потоки — в отдельные
            # файлы (логи в менеджер шлёт сам клиент, если он есть).
            env.pop("MANAGER_CLIENT_STDIO_SUPERVISED", None)
            out_path = self._logs_dir / f"{safe_name}.stdio.out.log"
            err_path = self._logs_dir / f"{safe_name}.stdio.err.log"
        try:
            self._logs_dir.mkdir(parents=True, exist_ok=True)
            out_fh = None
            err_fh = None
            if capture_all or not is_python:
                # Чистый старт: старые строки не смешиваются с новым запуском.
                out_fh = out_path.open("w", encoding="utf-8", errors="replace")
                err_fh = err_path.open("w", encoding="utf-8", errors="replace")
                stdout_arg = out_fh
                stderr_arg = err_fh
            else:
                # Python + raw_rotate: реальные файлы откроет и будет ротировать
                # sitecustomize внутри процесса (менеджеру не нужно держать
                # handle, а процесс переживает перезапуск менеджера). Здесь
                # очищаем файлы/архивы и отдаём OS-потоки в DEVNULL.
                backups = max(
                    0, _setting_int("PID_STDIO_LOG_BACKUP_COUNT", 2)
                )
                for path in (out_path, err_path):
                    path.write_bytes(b"")
                    for index in range(1, backups + 1):
                        Path(f"{path}.{index}").unlink(missing_ok=True)
                stdout_arg = subprocess.DEVNULL
                stderr_arg = subprocess.DEVNULL
            try:
                kwargs: Dict[str, Any] = {
                    "cwd": cwd,
                    "env": env,
                    "stdout": stdout_arg,
                    "stderr": stderr_arg,
                    "stdin": subprocess.DEVNULL,
                }
                if self._platform == "nt":
                    kwargs["creationflags"] = (
                        CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP
                    )
                else:
                    kwargs["start_new_session"] = True
                proc = self._popen(command, **kwargs)
            finally:
                if out_fh is not None:
                    out_fh.close()
                if err_fh is not None:
                    err_fh.close()
            started_pid = int(getattr(proc, "pid", 0) or 0)
            return (
                True,
                started_pid or None,
                "",
                f"запущен pid {started_pid or '?'}; лог: {out_path}",
            )
        except Exception as exc:  # noqa: BLE001
            return False, None, f"{type(exc).__name__}: {exc}", ""

    def _start_pid_result(
        self,
        base: Dict[str, object],
        service_name: str,
        launch: Optional[Dict[str, Any]],
    ) -> Dict[str, object]:
        ok, pid, error, detail = self._start_pid_process(service_name, launch or {})
        result = dict(base)
        if pid:
            result["pid"] = pid
            result["title"] = f"pid: {pid}"
        if ok:
            return self._result(result, True, "online", "", detail)
        return self._result(result, False, "errored", error, detail)

    def _pid_action(
        self,
        base: Dict[str, object],
        service_name: str,
        action: str,
        *,
        heartbeat: Optional[Dict[str, Any]],
        launch: Optional[Dict[str, Any]],
        launch_error: str,
    ) -> Dict[str, object]:
        if action in ("start", "restart") and not launch:
            return self._result(
                base,
                False,
                "errored",
                launch_error or "для start/restart нужен source_path или start_command",
            )
        pid, expected_start, expected_exe, resolve_error = self._resolve_heartbeat_pid(
            heartbeat
        )
        if pid is None:
            if resolve_error:
                return self._result(base, False, "errored", resolve_error)
            if action == "stop":
                return self._result(
                    base,
                    False,
                    "errored",
                    "в heartbeat нет pid — нечего останавливать (сервис ещё не присылал heartbeat?)",
                )
            # start/restart без известного PID — просто запускаем процесс
            return self._start_pid_result(base, service_name, launch)
        base = dict(base)
        base["title"] = f"pid: {pid}"
        base["pid"] = pid
        if resolve_error:
            if resolve_error != _MISSING_IDENTITY_ERROR:
                return self._result(base, False, "errored", resolve_error)
            # Старый manager-client прислал pid, но без идентичности процесса.
            # Безопасно поступаем только если этого PID уже нет локально:
            # stop считаем идемпотентно выполненным, start/restart запускаем;
            # если PID существует — не убиваем и не плодим дубль.
            local_state, local_error = self._local_pid_state(pid)
            if local_state == "error":
                return self._result(base, False, "errored", local_error)
            if local_state == "missing":
                if action == "stop":
                    return self._result(
                        base,
                        True,
                        "stopped",
                        "",
                        f"процесс {pid} не найден локально (устаревший heartbeat) — уже остановлен",
                    )
                return self._start_pid_result(base, service_name, launch)
            return self._result(
                base,
                False,
                "errored",
                f"PID {pid} существует локально, но heartbeat не содержит идентичности "
                "процесса (process_start_time/executable) — обновите manager-client "
                "(или остановите процесс вручную, чтобы запустить новый)",
            )
        state, inspect_error = self._inspect_pid(pid, expected_start, expected_exe)
        if state == "error":
            return self._result(base, False, "errored", inspect_error)
        if action == "stop":
            if state == "missing":
                return self._result(
                    base, True, "stopped", "", f"процесс {pid} уже не запущен"
                )
            if state == "mismatch":
                return self._result(
                    base,
                    False,
                    "errored",
                    f"PID {pid} не совпадает с процессом из heartbeat "
                    "(время старта/исполняемый файл) — остановка отменена",
                )
            terminate_error = self._terminate(pid)
            if terminate_error:
                return self._result(base, False, "errored", terminate_error)
            return self._result(
                base, True, "stopped", "", f"процесс {pid} остановлен"
            )
        if action == "start":
            if state == "match":
                return self._result(
                    base, True, "online", "", f"процесс {pid} уже запущен"
                )
            return self._start_pid_result(base, service_name, launch)
        # restart
        if state == "mismatch":
            return self._result(
                base,
                False,
                "errored",
                f"PID {pid} не совпадает с процессом из heartbeat "
                "(время старта/исполняемый файл) — перезапуск отменён",
            )
        if state == "match":
            terminate_error = self._terminate(pid)
            if terminate_error:
                return self._result(base, False, "errored", terminate_error)
        return self._start_pid_result(base, service_name, launch)


_default_controller: Optional[ServiceController] = None
_controller_lock = threading.Lock()


def get_service_controller() -> ServiceController:
    """Глобальный контроллер сервисов (один на процесс веб-приложения)."""
    global _default_controller
    with _controller_lock:
        if _default_controller is None:
            _default_controller = ServiceController()
        return _default_controller
