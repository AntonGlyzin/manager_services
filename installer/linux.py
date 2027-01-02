"""Установка/удаление manager_services как systemd-службы Linux."""

from __future__ import annotations

import getpass
import os
import re
import shutil
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .common import (
    ServiceInstallError,
    ServiceSpec,
    app_dir,
    run_command,
    validate_service_name,
    wait_for_health,
)

DEFAULT_UNIT_DIR = Path("/etc/systemd/system")


def _escape_specifiers(value: str) -> str:
    """Экранировать ``%`` (systemd-спецификаторы) в значении unit-файла."""
    return str(value).replace("%", "%%")


def systemd_quote(value: str) -> str:
    """Процитировать аргумент ExecStart/путь для systemd unit-файла."""
    text = _escape_specifiers(value)
    if text and re.fullmatch(r"[A-Za-z0-9_@%+=:,./-]+", text):
        return text
    text = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def render_systemd_unit(spec: ServiceSpec) -> str:
    """Сформировать содержимое unit-файла ``<name>.service``."""
    launch = spec.launch
    if launch is None:
        raise ServiceInstallError("не задана команда запуска службы")
    if not spec.user:
        raise ServiceInstallError("не задан пользователь службы Linux")
    exec_start = " ".join(
        systemd_quote(part) for part in [launch.executable, *launch.args]
    )
    lines: List[str] = [
        "[Unit]",
        f"Description={_escape_specifiers(spec.description)}",
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"User={_escape_specifiers(spec.user)}",
    ]
    if spec.group:
        lines.append(f"Group={_escape_specifiers(spec.group)}")
    lines.extend(
        [
            f"WorkingDirectory={systemd_quote(str(launch.cwd))}",
            f"ExecStart={exec_start}",
            "Environment=PYTHONUNBUFFERED=1",
            "Environment=PYTHONIOENCODING=utf-8",
            "Environment=PYTHONUTF8=1",
            "Environment=PYINSTALLER_SUPPRESS_SPLASH_SCREEN=1",
            "Restart=on-failure",
            "RestartSec=5",
            "TimeoutStopSec=30",
            "KillMode=mixed",
            f"SyslogIdentifier={spec.name}",
            "",
            "[Install]",
            "WantedBy=multi-user.target",
            "",
        ]
    )
    return "\n".join(lines)


def default_linux_user(
    *,
    sudo_user: Optional[str] = None,
    current_user_fn: Callable[[], str] = getpass.getuser,
) -> str:
    """Пользователь, от которого должна работать служба.

    При установке через ``sudo`` берём ``SUDO_USER`` (реальный владелец
    сессии), иначе текущего пользователя.
    """
    value = (sudo_user if sudo_user is not None else os.environ.get("SUDO_USER")) or ""
    value = value.strip()
    return value or current_user_fn()


def resolve_linux_group(user: str, *, pwd_module=None, grp_module=None) -> str:
    """Имя основной группы пользователя Linux (или пустая строка)."""
    try:
        if pwd_module is None:
            import pwd as pwd_module  # type: ignore[no-redef]
        if grp_module is None:
            import grp as grp_module  # type: ignore[no-redef]
        entry = pwd_module.getpwnam(user)
        return grp_module.getgrgid(entry.pw_gid).gr_name
    except Exception:  # noqa: BLE001 — нет пользователя/группы: systemd возьмёт группу по умолчанию
        return ""


class LinuxServiceBackend:
    """Управление systemd-службой Linux."""

    def __init__(
        self,
        *,
        app_dir_path: Optional[Path] = None,
        unit_dir: Optional[Path] = None,
        runner: Callable = run_command,
        euid_fn: Optional[Callable[[], int]] = None,
        sleep: Callable[[float], None] = time.sleep,
        probe: Optional[Callable[[str, int], bool]] = None,
        systemctl: str = "systemctl",
        which_fn: Optional[Callable[[str], Optional[str]]] = None,
        current_user_fn: Callable[[], str] = getpass.getuser,
    ) -> None:
        self.app_dir = Path(app_dir_path) if app_dir_path else app_dir()
        self.unit_dir = Path(unit_dir) if unit_dir else DEFAULT_UNIT_DIR
        self.runner = runner
        self.euid_fn = euid_fn or getattr(os, "geteuid", lambda: 1)
        self.sleep = sleep
        self.probe = probe
        self.systemctl = systemctl
        self.which_fn = which_fn or shutil.which
        self.current_user_fn = current_user_fn

    def default_user(self) -> str:
        return default_linux_user(current_user_fn=self.current_user_fn)

    def default_group(self, user: str) -> str:
        return resolve_linux_group(user)

    def _unit_path(self, name: str) -> Path:
        return self.unit_dir / f"{name}.service"

    def _is_root(self) -> bool:
        return int(self.euid_fn()) == 0

    def _require_root(self) -> None:
        if not self._is_root():
            raise ServiceInstallError(
                "управление системной службой Linux требует прав root: "
                "запустите через sudo"
            )

    def _exec(self, args, *, check: bool = False):
        proc = self.runner([str(a) for a in args])
        if check and proc.returncode != 0:
            detail = ((proc.stderr or "") + " " + (proc.stdout or "")).strip()
            raise ServiceInstallError(
                f"команда {' '.join(str(a) for a in args)} завершилась с кодом "
                f"{proc.returncode}" + (f": {detail}" if detail else "")
            )
        return proc

    def _ensure_systemctl(self) -> None:
        if self.systemctl == "systemctl" and self.which_fn("systemctl") is None:
            raise ServiceInstallError(
                "systemctl не найден: установка systemd-службы недоступна в этом окружении"
            )

    def _is_active(self, name: str) -> bool:
        proc = self._exec([self.systemctl, "is-active", f"{name}.service"])
        return (proc.stdout or "").strip() == "active" or proc.returncode == 0

    def _wait_inactive(self, name: str, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            if not self._is_active(name):
                return True
            if time.monotonic() >= deadline:
                return False
            self.sleep(0.5)

    # --- команды ---
    def install(
        self,
        spec: ServiceSpec,
        *,
        no_start: bool = False,
        timeout: float = 60.0,
        dry_run: bool = False,
    ) -> int:
        name = validate_service_name(spec.name)
        spec.name = name
        unit_path = self._unit_path(name)
        content = render_systemd_unit(spec)
        if dry_run:
            print(f"# dry-run: systemd unit {unit_path}")
            print(content, end="")
            return 0

        self._require_root()
        self._ensure_systemctl()
        if spec.user == "root":
            print(
                "Предупреждение: служба будет работать от root; "
                "для обычного пользователя укажите --user NAME."
            )
        unit_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = unit_path.with_name(unit_path.name + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        try:
            os.chmod(tmp, 0o644)
        except OSError:
            pass
        os.replace(str(tmp), str(unit_path))

        self._exec([self.systemctl, "daemon-reload"], check=True)
        self._exec([self.systemctl, "enable", f"{name}.service"], check=True)
        if no_start:
            print(f"Служба {name} установлена и включена в автозагрузку")
            return 0

        was_active = self._is_active(name)
        action = "restart" if was_active else "start"
        self._exec([self.systemctl, action, f"{name}.service"], check=True)
        if not wait_for_health(
            spec.host,
            spec.port,
            timeout,
            sleep=self.sleep,
            probe=self.probe,
        ):
            print(
                f"Служба {name} запущена, но /health не ответил за {timeout} с; "
                f"смотрите: journalctl -u {name}.service"
            )
            return 1
        print(f"Служба {name} установлена и запущена: http://{spec.host}:{spec.port}/")
        return 0

    def uninstall(self, spec: ServiceSpec, *, timeout: float = 30.0) -> int:
        name = validate_service_name(spec.name)
        self._require_root()
        unit_path = self._unit_path(name)
        existed = unit_path.exists()
        self._exec([self.systemctl, "stop", f"{name}.service"])
        self._wait_inactive(name, timeout)
        self._exec([self.systemctl, "disable", f"{name}.service"])
        try:
            unit_path.unlink(missing_ok=True)
        except OSError as exc:
            raise ServiceInstallError(f"не удалось удалить {unit_path}: {exc}") from exc
        self._exec([self.systemctl, "daemon-reload"])
        if existed:
            print(f"Служба {name} удалена")
        else:
            print(f"Служба {name} не установлена")
        return 0

    def start(self, spec: ServiceSpec, *, timeout: float = 60.0) -> int:
        name = validate_service_name(spec.name)
        self._require_root()
        if not self._unit_path(name).exists():
            raise ServiceInstallError(f"служба {name} не установлена")
        self._exec([self.systemctl, "start", f"{name}.service"], check=True)
        if not wait_for_health(
            spec.host, spec.port, timeout, sleep=self.sleep, probe=self.probe
        ):
            print(f"Служба {name} запущена, но /health не ответил за {timeout} с")
            return 1
        print(f"Служба {name} запущена: http://{spec.host}:{spec.port}/")
        return 0

    def stop(self, spec: ServiceSpec, *, timeout: float = 30.0) -> int:
        name = validate_service_name(spec.name)
        self._require_root()
        if not self._unit_path(name).exists():
            raise ServiceInstallError(f"служба {name} не установлена")
        self._exec([self.systemctl, "stop", f"{name}.service"], check=True)
        if not self._wait_inactive(name, timeout):
            raise ServiceInstallError(f"служба {name} не остановилась за {timeout} с")
        print(f"Служба {name} остановлена")
        return 0

    def restart(self, spec: ServiceSpec, *, timeout: float = 60.0) -> int:
        name = validate_service_name(spec.name)
        self._require_root()
        if not self._unit_path(name).exists():
            raise ServiceInstallError(f"служба {name} не установлена")
        self._exec([self.systemctl, "restart", f"{name}.service"], check=True)
        if not wait_for_health(
            spec.host, spec.port, timeout, sleep=self.sleep, probe=self.probe
        ):
            print(f"Служба {name} запущена, но /health не ответил за {timeout} с")
            return 1
        print(f"Служба {name} перезапущена: http://{spec.host}:{spec.port}/")
        return 0

    def status(self, spec: ServiceSpec, *, timeout: float = 3.0) -> int:
        name = validate_service_name(spec.name)
        if not self._unit_path(name).exists():
            print(f"Служба {name} не установлена")
            return 1
        proc = self._exec([self.systemctl, "is-active", f"{name}.service"])
        state = (proc.stdout or "").strip() or "unknown"
        if proc.returncode != 0 and state == "":
            state = "inactive"
        print(f"Служба {name}: {state}")
        if proc.returncode != 0:
            return 1
        healthy = wait_for_health(
            spec.host, spec.port, timeout, sleep=self.sleep, probe=self.probe
        )
        if healthy:
            print(f"HTTP: http://{spec.host}:{spec.port}/health — ok")
            return 0
        print(f"HTTP: http://{spec.host}:{spec.port}/health — не отвечает")
        return 1


__all__ = [
    "DEFAULT_UNIT_DIR",
    "LinuxServiceBackend",
    "default_linux_user",
    "render_systemd_unit",
    "resolve_linux_group",
    "systemd_quote",
]
