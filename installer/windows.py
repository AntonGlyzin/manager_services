"""Установка/удаление manager_services как службы Windows (через WinSW)."""

from __future__ import annotations

import getpass
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional, Tuple
from xml.etree import ElementTree as ET

from .common import (
    ServiceInstallError,
    ServiceSpec,
    WINSW_SHA256,
    WINSW_URL,
    app_dir,
    download_file,
    run_command,
    validate_service_name,
    wait_for_health,
)

STATE_STOPPED = 1
STATE_RUNNING = 4
_STATE_NAMES = {
    1: "stopped",
    2: "start_pending",
    3: "stop_pending",
    4: "running",
    5: "continue_pending",
    6: "pause_pending",
    7: "paused",
}


def is_admin_windows() -> bool:
    """Запущена ли текущая консоль с правами администратора."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def current_windows_account() -> str:
    """Текущая учётная запись Windows в формате ``DOMAIN\\user``."""
    try:
        proc = subprocess.run(
            ["whoami"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            value = proc.stdout.strip().splitlines()[0].strip()
            if "\\" in value:
                return value
    except Exception:  # noqa: BLE001 — fallback на переменные окружения
        pass
    domain = os.environ.get("USERDOMAIN") or os.environ.get("COMPUTERNAME") or "."
    user = os.environ.get("USERNAME") or getpass.getuser()
    return f"{domain}\\{user}"


def split_windows_account(account: str) -> Tuple[str, str, bool]:
    """Разобрать ``DOMAIN\\user`` / UPN / LocalSystem.

    Возвращает ``(domain, user, is_local_system)``.
    """
    value = str(account or "").strip()
    if value.lower() in (
        "localsystem",
        "system",
        "local system",
        "nt authority\\system",
    ):
        return "", "LocalSystem", True
    if "\\" in value:
        domain, user = value.split("\\", 1)
        return domain.strip(), user.strip(), False
    if "@" in value:
        # UPN: домен (для локальной машины) не указываем, SCM/Windows примет UPN.
        return "", value, False
    return ".", value, False


def render_winsw_xml(
    spec: ServiceSpec,
    log_dir: Path,
    *,
    include_account: bool = True,
    include_password: bool = True,
    password: Optional[str] = None,
) -> str:
    """Сформировать XML-конфигурацию WinSW для службы."""
    launch = spec.launch
    if launch is None:
        raise ServiceInstallError("не задана команда запуска службы")
    root = ET.Element("service")
    ET.SubElement(root, "id").text = spec.name
    ET.SubElement(root, "name").text = spec.display_name
    ET.SubElement(root, "description").text = spec.description
    ET.SubElement(root, "executable").text = str(launch.executable)
    ET.SubElement(root, "arguments").text = subprocess.list2cmdline(
        [str(a) for a in launch.args]
    )
    ET.SubElement(root, "workingdirectory").text = str(launch.cwd)
    ET.SubElement(root, "startmode").text = "Automatic"

    log = ET.SubElement(root, "log", {"mode": "roll-by-size"})
    ET.SubElement(log, "sizeThreshold").text = "10240"  # КБ (10 МБ)
    ET.SubElement(log, "keepFiles").text = "5"
    ET.SubElement(root, "logpath").text = str(log_dir)

    ET.SubElement(root, "onfailure", {"action": "restart", "delay": "5 sec"})
    ET.SubElement(root, "stoptimeout").text = "30 sec"
    ET.SubElement(root, "stopparentprocessfirst").text = "true"

    for key, value in (
        ("PYTHONUNBUFFERED", "1"),
        ("PYTHONIOENCODING", "utf-8"),
        ("PYTHONUTF8", "1"),
        ("PYINSTALLER_SUPPRESS_SPLASH_SCREEN", "1"),
    ):
        ET.SubElement(root, "env", {"name": key, "value": value})

    if include_account:
        domain, user, is_system = split_windows_account(spec.user)
        account = ET.SubElement(root, "serviceaccount")
        if is_system:
            ET.SubElement(account, "user").text = "LocalSystem"
        else:
            if domain:
                ET.SubElement(account, "domain").text = domain
            ET.SubElement(account, "user").text = user
            if include_password:
                if not password:
                    raise ServiceInstallError(
                        "не задан пароль учётной записи службы Windows"
                    )
                ET.SubElement(account, "password").text = password
            ET.SubElement(account, "allowservicelogon").text = "true"

    if hasattr(ET, "indent"):
        ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n"


def shell_execute_runas_wait(command, *, cwd: Optional[str] = None) -> int:
    """Запустить команду с повышением прав (UAC) и дождаться завершения.

    Нужен, чтобы ``run.py service install`` (и .bat-обёртки) работали из
    обычной консоли: Windows покажет запрос UAC, запустит команду в отдельном
    окне администратора, а исходный процесс дождётся завершения и вернёт её
    код. В дочернем процессе выставляется ``MANAGER_SERVICE_ELEVATED_WAIT=1``,
    чтобы при ошибке окно не закрывалось мгновенно.
    """
    if sys.platform != "win32":
        raise ServiceInstallError("повышение прав Windows доступно только на Windows")
    cmd = [str(item) for item in command]
    if not cmd:
        raise ServiceInstallError("пустая команда для повышения прав")

    import ctypes
    from ctypes import wintypes

    class _ShellExecuteInfoW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", ctypes.c_void_p),
            ("lpVerb", ctypes.c_wchar_p),
            ("lpFile", ctypes.c_wchar_p),
            ("lpParameters", ctypes.c_wchar_p),
            ("lpDirectory", ctypes.c_wchar_p),
            ("nShow", ctypes.c_int),
            ("hInstApp", ctypes.c_void_p),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", ctypes.c_wchar_p),
            ("hkeyClass", ctypes.c_void_p),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", ctypes.c_void_p),
            ("hProcess", ctypes.c_void_p),
        ]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfoW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    info = _ShellExecuteInfoW()
    info.cbSize = ctypes.sizeof(_ShellExecuteInfoW)
    # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    info.fMask = 0x00000040 | 0x00000100
    info.lpVerb = "runas"
    info.lpFile = cmd[0]
    info.lpParameters = subprocess.list2cmdline(cmd[1:])
    info.lpDirectory = str(cwd or os.getcwd())
    info.nShow = 1  # SW_SHOWNORMAL

    previous = os.environ.get("MANAGER_SERVICE_ELEVATED_WAIT")
    os.environ["MANAGER_SERVICE_ELEVATED_WAIT"] = "1"
    try:
        ok = shell32.ShellExecuteExW(ctypes.byref(info))
        error = ctypes.get_last_error() if not ok else 0
    finally:
        if previous is None:
            os.environ.pop("MANAGER_SERVICE_ELEVATED_WAIT", None)
        else:
            os.environ["MANAGER_SERVICE_ELEVATED_WAIT"] = previous

    if not ok:
        if error == 1223:  # ERROR_CANCELLED — пользователь отклонил UAC
            raise ServiceInstallError("запрос прав администратора отклонён")
        raise ServiceInstallError(
            f"не удалось запустить команду с правами администратора (код {error})"
        )
    handle = info.hProcess
    if not handle:
        raise ServiceInstallError("не удалось получить процесс повышенных прав")
    try:
        kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)
        code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            raise ServiceInstallError("не удалось получить код завершения команды")
        return int(code.value)
    finally:
        kernel32.CloseHandle(handle)


class WindowsServiceBackend:
    """Управление службой Windows: WinSW-обёртка + ``sc.exe``."""

    def __init__(
        self,
        *,
        app_dir_path: Optional[Path] = None,
        runner: Callable = run_command,
        admin_fn: Callable[[], bool] = is_admin_windows,
        sleep: Callable[[float], None] = time.sleep,
        probe: Optional[Callable[[str, int], bool]] = None,
        password_prompt: Callable[[str], str] = getpass.getpass,
        whoami_fn: Callable[[], str] = current_windows_account,
        downloader: Callable = download_file,
    ) -> None:
        self.app_dir = Path(app_dir_path) if app_dir_path else app_dir()
        self.service_dir = self.app_dir / "data" / "service"
        self.logs_dir = self.app_dir / "logs" / "service"
        self.runner = runner
        self.admin_fn = admin_fn
        self.sleep = sleep
        self.probe = probe
        self.password_prompt = password_prompt
        self.whoami_fn = whoami_fn
        self.downloader = downloader

    # --- интроспекция ---
    def current_account(self) -> str:
        value = str(self.whoami_fn() or "").strip()
        if not value:
            raise ServiceInstallError("не удалось определить текущую учётную запись Windows")
        return value

    def _paths(self, name: str) -> Tuple[Path, Path]:
        return (
            self.service_dir / f"{name}.exe",
            self.service_dir / f"{name}.xml",
        )

    def _exec(self, args) -> subprocess.CompletedProcess:
        return self.runner([str(a) for a in args])

    @staticmethod
    def _proc_text(proc: subprocess.CompletedProcess) -> str:
        return ((proc.stderr or "") + " " + (proc.stdout or "")).strip()

    def _require_admin(self) -> None:
        if not self.admin_fn():
            raise ServiceInstallError(
                "управление службой Windows требует прав администратора: "
                "запустите терминал от имени администратора"
            )

    def _query_state(self, name: str) -> Tuple[bool, Optional[int]]:
        """Вернуть ``(установлена, числовой код состояния)``."""
        proc = self._exec(["sc.exe", "query", name])
        if proc.returncode != 0:
            return False, None
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        match = re.search(r"STATE\s*:\s*(\d+)", text, re.IGNORECASE)
        if not match:
            # локализованный вывод: «СОСТОЯНИЕ : 4 RUNNING» / «STATE : 4 ...»
            match = re.search(r":\s*([1-7])\s+\S+", text)
        state = int(match.group(1)) if match else None
        return True, state

    def _wait_state(self, name: str, targets, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            installed, state = self._query_state(name)
            if installed and state in targets:
                return True
            if time.monotonic() >= deadline:
                return False
            self.sleep(0.5)

    def _wait_absent(self, name: str, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            installed, _ = self._query_state(name)
            if not installed:
                return True
            if time.monotonic() >= deadline:
                return False
            self.sleep(0.5)

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest().upper()

    def _ensure_winsw(self, wrapper: Path, winsw_path: Optional[str]) -> None:
        if winsw_path:
            source = Path(winsw_path).expanduser().resolve()
            if not source.is_file():
                raise ServiceInstallError(f"WinSW не найден: {source}")
            if source != wrapper:
                wrapper.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, wrapper)
            return
        if wrapper.is_file():
            try:
                if self._sha256(wrapper) == WINSW_SHA256:
                    return
            except OSError:
                pass
        print(f"Скачиваю WinSW {WINSW_URL} ...")
        self.downloader(WINSW_URL, wrapper)
        if not wrapper.is_file() or self._sha256(wrapper) != WINSW_SHA256:
            try:
                wrapper.unlink(missing_ok=True)
            except OSError:
                pass
            raise ServiceInstallError(
                "скачанный WinSW не прошёл проверку SHA-256; "
                "укажите рабочий файл через --winsw PATH"
            )

    def _stop_service(self, name: str, timeout: float = 30.0) -> None:
        installed, state = self._query_state(name)
        if not installed or state == STATE_STOPPED:
            return
        proc = self._exec(["sc.exe", "stop", name])
        # 1062 — служба уже остановлена, 1060 — не установлена; основной
        # критерий — фактическое состояние в SCM.
        if not self._wait_state(name, {STATE_STOPPED}, timeout):
            raise ServiceInstallError(
                f"служба {name} не остановилась за {timeout} с: {self._proc_text(proc)}"
            )

    def _delete_service(self, name: str, wrapper: Path, timeout: float = 15.0) -> None:
        installed, _ = self._query_state(name)
        if not installed:
            return
        proc: Optional[subprocess.CompletedProcess] = None
        if wrapper.is_file():
            try:
                proc = self._exec([str(wrapper), "uninstall"])
            except ServiceInstallError:
                proc = None
        if proc is None or proc.returncode != 0:
            proc = self._exec(["sc.exe", "delete", name])
        if not self._wait_absent(name, timeout):
            raise ServiceInstallError(
                f"не удалось удалить службу {name}: {self._proc_text(proc)}"
            )

    def _start_service(self, name: str, timeout: float = 30.0) -> None:
        proc = self._exec(["sc.exe", "start", name])
        # 1056 — служба уже запущена; проверяем фактическое состояние.
        if not self._wait_state(name, {STATE_RUNNING}, timeout):
            raise ServiceInstallError(
                f"служба {name} не запустилась за {timeout} с: {self._proc_text(proc)}"
            )

    # --- команды ---
    def install(
        self,
        spec: ServiceSpec,
        *,
        password: Optional[str] = None,
        no_start: bool = False,
        timeout: float = 60.0,
        dry_run: bool = False,
        winsw_path: Optional[str] = None,
        password_env: Optional[str] = None,
    ) -> int:
        name = validate_service_name(spec.name)
        spec.name = name
        spec.user = str(spec.user or "").strip() or self.current_account()
        wrapper, config = self._paths(name)
        _, _, is_system = split_windows_account(spec.user)

        if password is None and password_env:
            password = os.environ.get(password_env)
            if password is None:
                raise ServiceInstallError(
                    f"переменная окружения {password_env} с паролем не задана"
                )

        if dry_run:
            shown = None if is_system else (password or "***")
            xml = render_winsw_xml(
                spec,
                self.logs_dir,
                include_account=True,
                include_password=not is_system,
                password=shown,
            )
            print(f"# dry-run: служба Windows {name}")
            print(f"# WinSW: {wrapper}")
            print(f"# конфиг: {config}")
            print(xml, end="")
            return 0

        self._require_admin()
        if not is_system and not password:
            password = self.password_prompt(
                f"Пароль учётной записи {spec.user} для службы {name}: "
            )
            if not password:
                raise ServiceInstallError("не задан пароль учётной записи службы")

        installed, _ = self._query_state(name)
        if installed:
            print(f"Служба {name} уже установлена — останавливаю и переустанавливаю…")
            self._stop_service(name)
            self._delete_service(name, wrapper)

        self._ensure_winsw(wrapper, winsw_path)
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

        full_xml = render_winsw_xml(
            spec,
            self.logs_dir,
            include_account=True,
            include_password=not is_system,
            password=password,
        )
        config.write_text(full_xml, encoding="utf-8")
        try:
            proc = self._exec([str(wrapper), "install"])
            if proc.returncode != 0:
                raise ServiceInstallError(
                    f"WinSW не смог установить службу (код {proc.returncode}): "
                    f"{self._proc_text(proc)}"
                )
        finally:
            # SCM уже сохранил пароль у себя — не держим его в XML на диске.
            try:
                config.write_text(
                    render_winsw_xml(spec, self.logs_dir, include_account=False),
                    encoding="utf-8",
                )
            except OSError:
                pass

        print(f"Служба {name} установлена")
        if no_start:
            return 0
        self._start_service(name)
        if not wait_for_health(
            spec.host,
            spec.port,
            timeout,
            sleep=self.sleep,
            probe=self.probe,
        ):
            print(
                f"Служба {name} запущена, но /health не ответил за {timeout} с; "
                f"смотрите логи в {self.logs_dir}"
            )
            return 1
        print(f"Служба {name} запущена: http://{spec.host}:{spec.port}/")
        return 0

    def uninstall(self, spec: ServiceSpec, *, timeout: float = 30.0) -> int:
        name = validate_service_name(spec.name)
        self._require_admin()
        wrapper, config = self._paths(name)
        installed, _ = self._query_state(name)
        if installed:
            self._stop_service(name, timeout)
            self._delete_service(name, wrapper)
            print(f"Служба {name} удалена")
        else:
            print(f"Служба {name} не установлена")
        for path in (config, wrapper):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        return 0

    def start(self, spec: ServiceSpec, *, timeout: float = 60.0) -> int:
        name = validate_service_name(spec.name)
        self._require_admin()
        if not self._query_state(name)[0]:
            raise ServiceInstallError(f"служба {name} не установлена")
        self._start_service(name)
        if not wait_for_health(
            spec.host, spec.port, timeout, sleep=self.sleep, probe=self.probe
        ):
            print(
                f"Служба {name} запущена, но /health не ответил за {timeout} с"
            )
            return 1
        print(f"Служба {name} запущена: http://{spec.host}:{spec.port}/")
        return 0

    def stop(self, spec: ServiceSpec, *, timeout: float = 30.0) -> int:
        name = validate_service_name(spec.name)
        self._require_admin()
        if not self._query_state(name)[0]:
            raise ServiceInstallError(f"служба {name} не установлена")
        self._stop_service(name, timeout)
        print(f"Служба {name} остановлена")
        return 0

    def restart(self, spec: ServiceSpec, *, timeout: float = 60.0) -> int:
        name = validate_service_name(spec.name)
        self._require_admin()
        if not self._query_state(name)[0]:
            raise ServiceInstallError(f"служба {name} не установлена")
        self._stop_service(name, timeout)
        self._start_service(name)
        if not wait_for_health(
            spec.host, spec.port, timeout, sleep=self.sleep, probe=self.probe
        ):
            print(
                f"Служба {name} запущена, но /health не ответил за {timeout} с"
            )
            return 1
        print(f"Служба {name} перезапущена: http://{spec.host}:{spec.port}/")
        return 0

    def status(self, spec: ServiceSpec, *, timeout: float = 3.0) -> int:
        name = validate_service_name(spec.name)
        installed, state = self._query_state(name)
        if not installed:
            print(f"Служба {name} не установлена")
            return 1
        state_name = _STATE_NAMES.get(state, f"unknown({state})")
        print(f"Служба {name}: {state_name}")
        if state != STATE_RUNNING:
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
    "WindowsServiceBackend",
    "current_windows_account",
    "is_admin_windows",
    "render_winsw_xml",
    "shell_execute_runas_wait",
    "split_windows_account",
]
