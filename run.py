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

from app_paths import APP_DIR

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


def main() -> int:
    """Запустить uvicorn с веб-приложением."""
    # Скрытый режим для изолированных пользовательских AI-инструментов:
    # manager_services.exe --tool-runner (и python run.py --tool-runner).
    if len(sys.argv) >= 2 and sys.argv[1] == "--tool-runner":
        from ai.tool_runner import main as tool_runner_main

        return tool_runner_main(sys.argv[2:])

    # Установка/удаление/управление менеджером как службой ОС (Windows/Linux).
    if len(sys.argv) >= 2 and sys.argv[1] == "service":
        from installer.cli import main as service_main

        return service_main(sys.argv[2:])

    import asyncio

    import uvicorn

    # Windows: ProactorEventLoop при единичной ошибке accept (WinError 64/10054,
    # клиент сбросил соединение до accept) закрывает слушающий сокет и сервер
    # перестаёт принимать новые подключения. Для веб-процесса используем
    # SelectorEventLoop (subprocess-ы в вебе не используются, только sync
    # Popen в потоках).
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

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
    args = parser.parse_args()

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
