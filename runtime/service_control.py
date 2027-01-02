"""Управление push-сервисами по имени службы/процесса (без PID).

Бэкенды:
- ``windows_service`` — Windows SCM через ``sc.exe start/stop/query``;
- ``systemd`` — ``systemctl start/stop/restart`` (Linux/Unix);
- ``pm2`` — существующий ``Pm2Backend`` (``pm2 start/stop/restart``).

Команды выполняются локально на машине менеджера без shell-склейки
(список аргументов), цель берётся из настроек сервиса в БД и проверяется
на безопасный формат. PID не используется: имя службы/unit/процесса pm2
стабильно и не переиспользуется ОС, как числовой PID.
"""

from __future__ import annotations

import locale
import os
import re
import shutil
import subprocess
import threading
import time
from typing import Callable, Dict, Optional, Tuple

from .backends.pm2 import Pm2Backend
from .platform import CREATE_NO_WINDOW

CONTROL_TYPES = ("none", "windows_service", "systemd", "pm2")
CONTROL_ACTIONS = ("start", "stop", "restart")

_TARGET_MAX_LEN = 200
# Управляющие символы/переводы строк не допускаем: имя передаётся в аргументы
# внешних команд, и оно не должно ломать вывод/парсинг.
_TARGET_BAD_RE = re.compile(r"[\x00-\x1f\x7f]")

# Коды sc.exe: служба уже запущена / ещё не запущена (не ошибка для действия).
_SC_ALREADY_RUNNING = 1056
_SC_NOT_STARTED = 1062

_WIN_STATE_NAMES = {
    1: "STOPPED",
    2: "START_PENDING",
    3: "STOP_PENDING",
    4: "RUNNING",
    5: "CONTINUE_PENDING",
    6: "PAUSE_PENDING",
    7: "PAUSED",
}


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


class ServiceController:
    """Выполнение start/stop/restart над службой ОС или процессом pm2."""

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
    ) -> None:
        self._pm2 = pm2_backend or Pm2Backend()
        self._runner = runner or self._default_run
        self._which = which or shutil.which
        self._sleep = sleep or time.sleep
        self._platform = platform_name if platform_name is not None else os.name
        self._windows_timeout = max(0.05, float(windows_timeout))
        self._windows_poll_interval = max(0.01, float(windows_poll_interval))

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
        return False, f"неизвестный тип управления: {control_type}"

    # --- публичное действие ---
    def action(
        self,
        service_name: str,
        control_type: str,
        control_target: str,
        action: str,
    ) -> Dict[str, object]:
        """Выполнить действие управления и вернуть нормализованный результат."""
        ctype = normalize_control_type(control_type)
        base: Dict[str, object] = {
            "name": service_name,
            "title": f"{ctype}: {control_target}" if ctype != "none" else service_name,
            "source": "push",
            "mode": "push",
            "method": ctype,
            "control_type": ctype,
            "control_target": control_target or "",
        }
        if action not in CONTROL_ACTIONS:
            raise ValueError("действие: start | stop | restart")
        if ctype == "none":
            return self._result(base, False, "unknown", "управление сервисом не настроено")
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
            return self._pm2_action(base, target, action)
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


_default_controller: Optional[ServiceController] = None
_controller_lock = threading.Lock()


def get_service_controller() -> ServiceController:
    """Глобальный контроллер сервисов (один на процесс веб-приложения)."""
    global _default_controller
    with _controller_lock:
        if _default_controller is None:
            _default_controller = ServiceController()
        return _default_controller
