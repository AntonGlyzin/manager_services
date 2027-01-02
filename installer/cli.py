"""CLI установки/управления manager_services как службой ОС.

Запуск:
    python run.py service install [--host 127.0.0.1] [--port 8000]
    manager_services.exe service install ...
    python run.py service status
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional

from .common import (
    DEFAULT_DESCRIPTION,
    DEFAULT_DISPLAY_NAME,
    DEFAULT_HOST,
    DEFAULT_NAME,
    DEFAULT_PORT,
    ServiceInstallError,
    ServiceSpec,
    resolve_launch,
    validate_service_name,
)

COMMANDS = ("install", "uninstall", "start", "stop", "restart", "status")


def _add_base(parser: argparse.ArgumentParser, *, host_port: bool = True) -> None:
    parser.add_argument(
        "--name",
        default=DEFAULT_NAME,
        help=f"имя службы ОС (по умолчанию {DEFAULT_NAME})",
    )
    if host_port:
        parser.add_argument(
            "--host",
            default=DEFAULT_HOST,
            help=f"адрес веб-консоли (по умолчанию {DEFAULT_HOST})",
        )
        parser.add_argument(
            "--port",
            type=int,
            default=DEFAULT_PORT,
            help=f"порт веб-консоли (по умолчанию {DEFAULT_PORT})",
        )


def build_parser(platform: Optional[str] = None) -> argparse.ArgumentParser:
    """Собрать парсер CLI (платформа влияет только на специфичные опции)."""
    plat = platform or sys.platform
    parser = argparse.ArgumentParser(
        prog="run.py service",
        description=(
            "Установка и управление manager_services как службой ОС "
            "(Windows Service через WinSW / systemd на Linux)"
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    install = sub.add_parser("install", help="установить службу (идемпотентно)")
    _add_base(install)
    install.add_argument(
        "--exe",
        default=None,
        help="путь к собранному manager_services.exe (иначе автоопределение)",
    )
    install.add_argument(
        "--no-start",
        action="store_true",
        help="установить/включить автозагрузку, но не запускать сейчас",
    )
    install.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="сколько секунд ждать /health после запуска (по умолчанию 60)",
    )
    install.add_argument(
        "--dry-run",
        action="store_true",
        help="только показать итоговый конфиг службы, ничего не менять",
    )
    if plat == "win32":
        install.add_argument(
            "--account",
            default=None,
            help=(
                "учётная запись Windows для службы (DOMAIN\\user; "
                "по умолчанию текущая; LocalSystem — от SYSTEM)"
            ),
        )
        install.add_argument(
            "--password-env",
            default=None,
            metavar="VAR",
            help="взять пароль учётной записи из переменной окружения VAR (иначе спросить)",
        )
        install.add_argument(
            "--winsw",
            default=None,
            help="путь к уже скачанному WinSW .exe (по умолчанию скачать WinSW.NET462)",
        )
    elif plat.startswith("linux"):
        install.add_argument(
            "--user",
            default=None,
            help=(
                "пользователь Linux для службы (по умолчанию SUDO_USER "
                "или текущий пользователь)"
            ),
        )
        install.add_argument(
            "--group",
            default=None,
            help="группа Linux для службы (по умолчанию основная группа пользователя)",
        )
        install.add_argument(
            "--unit-dir",
            default=None,
            help="каталог systemd unit-файлов (по умолчанию /etc/systemd/system)",
        )

    uninstall = sub.add_parser("uninstall", help="остановить и удалить службу")
    _add_base(uninstall, host_port=False)
    uninstall.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="сколько секунд ждать остановки (по умолчанию 30)",
    )

    stop = sub.add_parser("stop", help="остановить службу")
    _add_base(stop, host_port=False)
    stop.add_argument("--timeout", type=float, default=30.0)

    for command, help_text in (
        ("start", "запустить службу"),
        ("restart", "перезапустить службу"),
    ):
        cmd = sub.add_parser(command, help=help_text)
        _add_base(cmd)
        cmd.add_argument("--timeout", type=float, default=60.0)

    status = sub.add_parser("status", help="показать состояние службы и /health")
    _add_base(status)

    return parser


def _make_spec(
    args: argparse.Namespace,
    *,
    user: str = "",
    group: str = "",
    with_launch: bool = False,
) -> ServiceSpec:
    name = validate_service_name(args.name)
    launch = None
    if with_launch:
        launch = resolve_launch(
            args.host,
            args.port,
            exe=getattr(args, "exe", None),
        )
    return ServiceSpec(
        name=name,
        display_name=DEFAULT_DISPLAY_NAME,
        description=DEFAULT_DESCRIPTION,
        host=getattr(args, "host", DEFAULT_HOST),
        port=getattr(args, "port", DEFAULT_PORT),
        launch=launch,
        user=user,
        group=group,
    )


def _needs_elevation(args: argparse.Namespace) -> bool:
    """Нужны ли для команды права администратора Windows."""
    if args.command == "status":
        return False
    if args.command == "install" and getattr(args, "dry_run", False):
        return False
    return True


def _elevated_command() -> List[str]:
    """Реконструировать текущий вызов для перезапуска с UAC-повышением."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *sys.argv[1:]]
    if sys.argv:
        script = Path(sys.argv[0]).resolve()
        if script.name == "__main__.py" and script.parent.name == "installer":
            return [sys.executable, "-m", "installer", *sys.argv[1:]]
        if script.is_file():
            return [sys.executable, str(script), *sys.argv[1:]]
    return [sys.executable, *sys.argv]


def _pause_if_elevated() -> None:
    """Не дать окну администратора закрыться сразу после ошибки."""
    if os.environ.get("MANAGER_SERVICE_ELEVATED_WAIT") != "1":
        return
    try:
        if sys.stdin and sys.stdin.isatty():
            input("\nНажмите Enter, чтобы закрыть окно…")
    except Exception:  # noqa: BLE001
        pass


def _run_windows(args: argparse.Namespace) -> int:
    from .windows import (
        WindowsServiceBackend,
        is_admin_windows,
        shell_execute_runas_wait,
    )

    if (
        _needs_elevation(args)
        and not is_admin_windows()
        and os.environ.get("MANAGER_SERVICE_ELEVATED_WAIT") != "1"
    ):
        print("Требуются права администратора — запрашиваю повышение прав (UAC)…")
        rc = shell_execute_runas_wait(_elevated_command())
        print(f"Команда в окне администратора завершилась с кодом {rc}.")
        return rc

    backend = WindowsServiceBackend()
    command = args.command
    if command == "install":
        account = str(args.account or "").strip() or backend.current_account()
        spec = _make_spec(args, user=account, with_launch=True)
        return backend.install(
            spec,
            password_env=args.password_env,
            no_start=args.no_start,
            timeout=args.timeout,
            dry_run=args.dry_run,
            winsw_path=args.winsw,
        )
    spec = _make_spec(args, with_launch=False)
    if command == "uninstall":
        return backend.uninstall(spec, timeout=args.timeout)
    if command == "start":
        return backend.start(spec, timeout=args.timeout)
    if command == "stop":
        return backend.stop(spec, timeout=args.timeout)
    if command == "restart":
        return backend.restart(spec, timeout=args.timeout)
    return backend.status(spec)


def _run_linux(args: argparse.Namespace) -> int:
    from .linux import LinuxServiceBackend

    unit_dir = Path(args.unit_dir) if getattr(args, "unit_dir", None) else None
    backend = LinuxServiceBackend(unit_dir=unit_dir)
    command = args.command
    if command == "install":
        user = str(args.user or "").strip() or backend.default_user()
        group = args.group if args.group is not None else backend.default_group(user)
        spec = _make_spec(
            args, user=user, group=group or "", with_launch=True
        )
        return backend.install(
            spec,
            no_start=args.no_start,
            timeout=args.timeout,
            dry_run=args.dry_run,
        )
    spec = _make_spec(args, with_launch=False)
    if command == "uninstall":
        return backend.uninstall(spec, timeout=args.timeout)
    if command == "start":
        return backend.start(spec, timeout=args.timeout)
    if command == "stop":
        return backend.stop(spec, timeout=args.timeout)
    if command == "restart":
        return backend.restart(spec, timeout=args.timeout)
    return backend.status(spec)


def main(argv: Optional[List[str]] = None) -> int:
    """Точка входа ``run.py service ...`` / ``scripts/manager_service.py``."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if sys.platform == "win32":
            rc = _run_windows(args)
        elif sys.platform.startswith("linux"):
            rc = _run_linux(args)
        else:
            print(
                "Установка службы ОС поддерживается только на Windows и Linux.",
                file=sys.stderr,
            )
            return 2
        if rc != 0:
            _pause_if_elevated()
        return rc
    except ServiceInstallError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        _pause_if_elevated()
        return 1
    except KeyboardInterrupt:
        print("\nОтменено.", file=sys.stderr)
        _pause_if_elevated()
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
