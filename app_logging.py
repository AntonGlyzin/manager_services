"""Логирование FastAPI/uvicorn менеджера с ротацией в ``logs/manager.log``.

``run.py`` вызывает :func:`setup_manager_logging` до старта uvicorn (с
``log_config=None``), а ``web/app.py`` — при прямом запуске через uvicorn/ASGI.
Логи uvicorn (``uvicorn``, ``uvicorn.error``, ``uvicorn.access``) и сообщения
приложения пишутся в файл с ротацией ``RotatingFileHandler`` (размер и число
архивов настраиваются ``MANAGER_LOG_MAX_BYTES`` / ``MANAGER_LOG_BACKUP_COUNT``)
и дублируются в консоль.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional, Tuple

from app_config import get_settings_store
from app_paths import LOGS_DIR

LOG_FILE_NAME = "manager.log"
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_BACKUP_COUNT = 5

_FILE_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
_ANSI_COLORS = {
    logging.DEBUG: "\033[36m",
    logging.INFO: "\033[32m",
    logging.WARNING: "\033[33m",
    logging.ERROR: "\033[31m",
    logging.CRITICAL: "\033[1;31m",
}

_configured = False
_log_path: Optional[Path] = None
_handlers: list[logging.Handler] = []


class _ColorFormatter(logging.Formatter):
    """Формат для консоли с ANSI-цветом уровня (если ``--color``)."""

    def format(self, record: logging.LogRecord) -> str:
        color = _ANSI_COLORS.get(record.levelno, "")
        original = record.levelname
        if color:
            record.levelname = f"{color}{original}\033[0m"
        try:
            return super().format(record)
        finally:
            record.levelname = original


def _resolve_level(level: object) -> int:
    if isinstance(level, int):
        return level
    name = str(level or "INFO").strip().upper()
    if name == "TRACE":
        name = "DEBUG"
    value = getattr(logging, name, None)
    return value if isinstance(value, int) else logging.INFO


def _mark(handler: logging.Handler) -> logging.Handler:
    handler._ms_manager = True  # type: ignore[attr-defined]
    return handler


def _is_ours(handler: logging.Handler) -> bool:
    return bool(getattr(handler, "_ms_manager", False))


def resolve_log_settings() -> Tuple[int, int]:
    """Вернуть ``(max_bytes, backup_count)`` из настроек (с безопасными дефолтами)."""
    store = get_settings_store()
    max_bytes = store.get_int("MANAGER_LOG_MAX_BYTES", DEFAULT_MAX_BYTES)
    backup_count = store.get_int("MANAGER_LOG_BACKUP_COUNT", DEFAULT_BACKUP_COUNT)
    return max(0, int(max_bytes)), max(0, int(backup_count))


def is_manager_logging_configured() -> bool:
    """Настроено ли уже логирование менеджера в этом процессе."""
    return _configured


def get_manager_log_path() -> Path:
    """Текущий путь файла логов менеджера."""
    return _log_path or (LOGS_DIR / LOG_FILE_NAME)


def teardown_manager_logging() -> None:
    """Убрать обработчики логирования менеджера (для переконфигурации/тестов)."""
    global _configured, _log_path
    targets = [logging.getLogger(), *(logging.getLogger(n) for n in _UVICORN_LOGGERS)]
    seen: set[int] = set()
    for logger in targets:
        for handler in list(logger.handlers):
            if _is_ours(handler):
                logger.removeHandler(handler)
                if id(handler) not in seen:
                    seen.add(id(handler))
                    try:
                        handler.close()
                    except Exception:  # noqa: BLE001
                        pass
    _handlers.clear()
    _configured = False
    _log_path = None


def setup_manager_logging(
    level: object = "INFO",
    *,
    log_path: Optional[Path] = None,
    max_bytes: Optional[int] = None,
    backup_count: Optional[int] = None,
    console: bool = True,
    color: bool = False,
    force: bool = False,
) -> Path:
    """Настроить ротацию логов менеджера (идемпотентно)."""
    global _configured, _log_path
    if _configured and not force:
        return get_manager_log_path()

    if max_bytes is None or backup_count is None:
        cfg_max, cfg_backups = resolve_log_settings()
        if max_bytes is None:
            max_bytes = cfg_max
        if backup_count is None:
            backup_count = cfg_backups

    if force or _configured:
        teardown_manager_logging()

    log_level = _resolve_level(level)
    path = Path(log_path) if log_path is not None else (LOGS_DIR / LOG_FILE_NAME)
    path.parent.mkdir(parents=True, exist_ok=True)

    file_handler = _mark(
        RotatingFileHandler(
            path,
            maxBytes=max(0, int(max_bytes)),
            backupCount=max(0, int(backup_count)),
            encoding="utf-8",
        )
    )
    file_handler.setFormatter(logging.Formatter(_FILE_FORMAT, datefmt=_DATE_FORMAT))
    _handlers.append(file_handler)

    console_handler: Optional[logging.Handler] = None
    if console and sys.stderr is not None:
        formatter_cls = _ColorFormatter if color else logging.Formatter
        console_handler = _mark(logging.StreamHandler())
        console_handler.setFormatter(formatter_cls(_FILE_FORMAT, datefmt=_DATE_FORMAT))
        _handlers.append(console_handler)

    root = logging.getLogger()
    root.setLevel(log_level)
    root.addHandler(file_handler)
    if console_handler is not None:
        root.addHandler(console_handler)

    # Uvicorn-логгеры: если внешний конфиг уже повесил на них консольные
    # обработчики (запуск `uvicorn web.app:app`), добавляем файл напрямую;
    # иначе пусть пишут через root (run.py запускает uvicorn с log_config=None).
    for name in _UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        logger.setLevel(log_level)
        non_ours = [h for h in logger.handlers if not _is_ours(h)]
        if non_ours:
            logger.addHandler(file_handler)
            logger.propagate = False
        else:
            logger.propagate = True

    _configured = True
    _log_path = path
    return path


__all__ = [
    "DEFAULT_BACKUP_COUNT",
    "DEFAULT_MAX_BYTES",
    "LOG_FILE_NAME",
    "get_manager_log_path",
    "is_manager_logging_configured",
    "resolve_log_settings",
    "setup_manager_logging",
    "teardown_manager_logging",
]
