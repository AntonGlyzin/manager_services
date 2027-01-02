"""Общие части установки менеджера как службы ОС.

Модуль не зависит от FastAPI/настроек приложения: только стандартная
библиотека, чтобы скрипты установки работали и из исходников, и из
собранного exe.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

DEFAULT_NAME = "manager_services"
DEFAULT_DISPLAY_NAME = "Manager Services"
DEFAULT_DESCRIPTION = (
    "Локальный менеджер сервисов: веб-консоль, супервизор процессов и AI Worker"
)
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000

# WinSW 2.15.0 (Windows Service Wrapper, MIT). Берём NET462-сборку (~0.8 МБ):
# .NET Framework 4.6.2+ есть на Windows 10 1607+/Server 2016+/Windows 11.
WINSW_VERSION = "v2.15.0"
WINSW_ASSET = "WinSW.NET462.exe"
WINSW_URL = (
    f"https://github.com/winsw/winsw/releases/download/{WINSW_VERSION}/{WINSW_ASSET}"
)
WINSW_SHA256 = "EBE20E08107B2BB0B27125D22AEE432018B1A55F33FB2F4D9ACC678328D0515B"


class ServiceInstallError(RuntimeError):
    """Ошибка установки/управления службой ОС."""


@dataclass
class LaunchSpec:
    """Команда запуска менеджера в режиме службы."""

    executable: str
    args: List[str]
    cwd: Path


@dataclass
class ServiceSpec:
    """Параметры устанавливаемой службы ОС."""

    name: str = DEFAULT_NAME
    display_name: str = DEFAULT_DISPLAY_NAME
    description: str = DEFAULT_DESCRIPTION
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    launch: Optional[LaunchSpec] = None
    user: str = ""  # Windows: DOMAIN\\user или LocalSystem; Linux: имя пользователя
    group: str = ""  # Linux: основная группа
    metadata: dict = field(default_factory=dict)


def app_dir() -> Path:
    """Рабочий корень приложения (как app_paths.APP_DIR, без импорта приложения)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def validate_service_name(name: str) -> str:
    """Проверить имя службы (используется в путях и аргументах команд)."""
    value = str(name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ServiceInstallError(
            "недопустимое имя службы: используйте латиницу, цифры, '_', '.', '-'"
        )
    return value


def _venv_python(root: Path) -> Path:
    if sys.platform == "win32":
        return root / ".venv" / "Scripts" / "python.exe"
    return root / ".venv" / "bin" / "python"


def resolve_launch(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    exe: Optional[str] = None,
    root: Optional[Path] = None,
    frozen: Optional[bool] = None,
) -> LaunchSpec:
    """Определить, какой процесс и с какими аргументами запускать как службу.

    - ``exe`` задан явно — используем этот файл;
    - собранный exe (PyInstaller, ``sys.frozen``) — запускаем сам exe;
    - исходники — ``run.py`` через python из ``.venv`` (если есть) или текущий.
    """
    args = ["--host", str(host), "--port", str(port)]
    if exe:
        exe_path = Path(exe).expanduser().resolve()
        if not exe_path.is_file():
            raise ServiceInstallError(f"exe не найден: {exe_path}")
        return LaunchSpec(str(exe_path), args, exe_path.parent)

    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    if is_frozen:
        exe_path = Path(sys.executable).resolve()
        return LaunchSpec(str(exe_path), args, exe_path.parent)

    project_root = (root or app_dir()).resolve()
    entry = project_root / "run.py"
    if not entry.is_file():
        raise ServiceInstallError(f"не найден run.py в каталоге проекта: {project_root}")
    python = _venv_python(project_root)
    if not python.is_file():
        python = Path(sys.executable).resolve()
    return LaunchSpec(str(python), [str(entry), *args], project_root)


def run_command(
    args: Sequence[str],
    *,
    check: bool = False,
    timeout: Optional[float] = 60.0,
) -> subprocess.CompletedProcess:
    """Запустить внешнюю команду и вернуть результат (без падения по умолчанию)."""
    cmd = [str(item) for item in args]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except OSError as exc:
        raise ServiceInstallError(f"не удалось запустить {' '.join(cmd)}: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ServiceInstallError(
            f"команда {' '.join(cmd)} не завершилась за {timeout} с"
        ) from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise ServiceInstallError(
            f"команда {' '.join(cmd)} завершилась с кодом {proc.returncode}"
            + (f": {detail}" if detail else "")
        )
    return proc


def health_host(host: str) -> str:
    """Адрес для HTTP-проверки: wildcard-адреса заменяем на loopback."""
    value = str(host or "").strip()
    if value in ("", "0.0.0.0", "::", "[::]"):
        return "127.0.0.1"
    return value


def default_probe(host: str, port: int) -> bool:
    """Проверить доступность ``/health`` менеджера."""
    url = f"http://{health_host(host)}:{int(port)}/health"
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return int(getattr(response, "status", 200)) == 200
    except Exception:  # noqa: BLE001 — сервер может быть ещё не готов
        return False


def wait_for_health(
    host: str,
    port: int,
    timeout: float = 60.0,
    *,
    interval: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    probe: Optional[Callable[[str, int], bool]] = None,
) -> bool:
    """Ждать, пока менеджер ответит на ``/health`` (или истечёт timeout)."""
    check = probe or default_probe
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        if check(host, int(port)):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        sleep(min(max(0.05, float(interval)), remaining))


def download_file(url: str, dest: Path, *, timeout: float = 120.0) -> None:
    """Скачать файл по HTTP(S) во временный путь и атомарно заменить dest."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".download")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            with tmp.open("wb") as fh:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    fh.write(chunk)
        os.replace(str(tmp), str(dest))
    except Exception as exc:  # noqa: BLE001
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise ServiceInstallError(f"не удалось скачать {url}: {exc}") from exc


__all__ = [
    "DEFAULT_DESCRIPTION",
    "DEFAULT_DISPLAY_NAME",
    "DEFAULT_HOST",
    "DEFAULT_NAME",
    "DEFAULT_PORT",
    "LaunchSpec",
    "ServiceInstallError",
    "ServiceSpec",
    "WINSW_ASSET",
    "WINSW_SHA256",
    "WINSW_URL",
    "WINSW_VERSION",
    "app_dir",
    "default_probe",
    "download_file",
    "health_host",
    "resolve_launch",
    "run_command",
    "validate_service_name",
    "wait_for_health",
]
