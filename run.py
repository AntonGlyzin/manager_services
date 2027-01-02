"""Единая точка запуска manager_services: веб-приложение FastAPI.

Запуск:  python run.py [--host 127.0.0.1] [--port 8000]

Вместе с веб-приложением поднимаются AI Worker и (если выбран локальный
провайдер) llama-server — см. ``runtime/process_manager.py``. Дочерние
процессы также управляются из дашборда (/api/processes). Настройки берутся
из ``.env`` (редактируются на странице /settings).

Старые скрипты из ``scripts/`` оставлены для совместимости; основной сценарий
запускается этой точкой входа.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from app_paths import APP_DIR, is_frozen

ROOT = APP_DIR
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# на Windows консоль по умолчанию не UTF-8
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

from app_config import ensure_env_file, get_settings_store, load_env  # noqa: E402
from app_logging import setup_manager_logging  # noqa: E402
from app_validation import is_loopback_host  # noqa: E402

ensure_env_file()
load_env()
_settings = get_settings_store()


def _close_boot_splash() -> None:
    """Закрыть bootloader-splash PyInstaller (если он был показан)."""
    try:
        import pyi_splash  # type: ignore

        pyi_splash.close()
    except Exception:  # noqa: BLE001 — в исходниках/без splash модуля нет
        pass


def main() -> int:
    """Запустить uvicorn с веб-приложением или окно desktop-режима."""
    argv = sys.argv[1:]
    desktop_requested = "--desktop" in argv or "--desktop-debug" in argv
    # Собранный exe без аргументов открывает окно (один exe на CLI и desktop);
    # CLI-режимы/служба передают аргументы явно и работают как раньше.
    default_desktop = is_frozen() and not argv
    desktop_mode = bool(desktop_requested or default_desktop)
    if is_frozen() and desktop_mode:
        from desktop.console import hide_console_if_own

        hide_console_if_own()
    elif not desktop_mode:
        # Для CLI/служебных режимов splash не нужен (дочерние процессы
        # дополнительно запускаются с PYINSTALLER_SUPPRESS_SPLASH_SCREEN=1).
        _close_boot_splash()

    # Скрытый режим для изолированных пользовательских AI-инструментов:
    # manager_services.exe --tool-runner (и python run.py --tool-runner).
    if len(argv) >= 1 and argv[0] == "--tool-runner":
        from ai.tool_runner import main as tool_runner_main

        return tool_runner_main(argv[1:])

    # Служебные режимы для frozen-exe: дочерние процессы запускаются тем же
    # exe с этими флагами вместо `python -m <модуль>` / `python <скрипт>`.
    if len(argv) >= 1 and argv[0] == "--ai-worker":
        from ai.worker import main as ai_worker_main

        return ai_worker_main(argv[1:])

    if len(argv) >= 1 and argv[0] == "--plugin-worker":
        from application.plugin_worker import main as plugin_worker_main

        return plugin_worker_main(argv[1:])

    if len(argv) >= 1 and argv[0] == "--python-script":
        if len(argv) < 2:
            print("ERROR: --python-script требует путь к скрипту", file=sys.stderr)
            return 2
        import runpy

        script = Path(argv[1]).expanduser().resolve()
        if not script.is_file():
            print(f"ERROR: скрипт не найден: {script}", file=sys.stderr)
            return 2
        sys.argv = [str(script), *argv[2:]]
        if str(script.parent) not in sys.path:
            sys.path.insert(0, str(script.parent))
        runpy.run_path(str(script), run_name="__main__")
        return 0

    # Установка/удаление/управление менеджером как службой ОС (Windows/Linux).
    if len(argv) >= 1 and argv[0] == "service":
        from installer.cli import main as service_main

        return service_main(argv[1:])

    parser = argparse.ArgumentParser(
        description="Менеджер сервисов — единая точка запуска (FastAPI + AI Worker)"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--log-level", default="info")
    parser.add_argument(
        "--color",
        action="store_true",
        help="цветные логи uvicorn (по умолчанию выключены: в cmd ANSI-коды выглядят как ←[32m)",
    )
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="открыть веб-консоль в нативном окне (pywebview); если менеджер уже запущен — подключиться к нему",
    )
    parser.add_argument(
        "--desktop-debug",
        action="store_true",
        help="режим --desktop с включёнными DevTools WebView",
    )
    args = parser.parse_args()
    desktop = bool(args.desktop or args.desktop_debug or default_desktop)

    # Логи FastAPI/uvicorn с ротацией в logs/manager.log (и дубль в консоль).
    log_path = setup_manager_logging(args.log_level, color=args.color)
    logging.getLogger("manager").info("Логи менеджера: %s", log_path)

    # Защита контура: наружу (не loopback) — только с явно заданным APP_TOKEN.
    if not is_loopback_host(args.host) and not _settings.get("APP_TOKEN", "").strip():
        print(
            "ERROR: запуск на не-loopback адресе "
            f"({args.host}) без токена запрещён. Задайте APP_TOKEN в .env/окружении "
            "или используйте --host 127.0.0.1.",
            file=sys.stderr,
        )
        return 2

    if desktop:
        from desktop.app import run_desktop

        return run_desktop(
            host=args.host,
            port=args.port,
            log_level=args.log_level,
            color=args.color,
            debug=bool(args.desktop_debug),
        )

    import asyncio

    import uvicorn

    # Windows: ProactorEventLoop при единичной ошибке accept (WinError 64/10054,
    # клиент сбросил соединение до accept) закрывает слушающий сокет и сервер
    # перестаёт принимать новые подключения. Для веб-процесса используем
    # SelectorEventLoop (subprocess-ы в вебе не используются, только sync
    # Popen в потоках).
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    uvicorn.run(
        "web.app:app",
        host=args.host,
        port=args.port,
        log_level=args.log_level,
        use_colors=args.color,
        log_config=None,
        loop="none",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
