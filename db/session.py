"""Асинхронный доступ к БД: SQLite + SQLAlchemy 2.0 (async) + aiosqlite.

WAL-режим: читатели (дашборд) не блокируют писателя (воркер).
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app_paths import APP_DIR
from settings.env import get_env, is_testing_mode

from .models import Base

ROOT = APP_DIR
DB_PATH = Path(get_env("DB_PATH", str(ROOT / "data" / "app.db")))
DB_URL = f"sqlite+aiosqlite:///{DB_PATH}"

# В обычном запуске — пул соединений (каждое новое соединение к SQLite не
# дёшево и не должно каждый раз выполнять PRAGMA journal_mode). NullPool
# включаем только в тестах (APP_ENV=test/APP_TESTING=1), где соединения
# создаются из разных event loop.
_testing_mode = is_testing_mode()
if _testing_mode:
    engine = create_async_engine(DB_URL, echo=False, poolclass=NullPool)
else:
    engine = create_async_engine(DB_URL, echo=False)


@event.listens_for(engine.sync_engine, "connect")
def _set_sqlite_pragma(dbapi_conn, _record) -> None:
    """Настроить таймауты/внешние ключи; WAL включать только если ещё не включён.

    Важно: busy_timeout выставляется ПЕРВЫМ, чтобы последующие PRAGMA ждали
    освобождения блокировки, а не падали сразу с ``database is locked``.
    ``journal_mode=WAL`` — свойство файла БД, поэтому не выполняем его на
    каждом соединении: сначала проверяем текущий режим.
    """
    cur = dbapi_conn.cursor()
    try:
        cur.execute("PRAGMA busy_timeout=5000")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA foreign_keys=ON")
        try:
            # AsyncAdapt-курсор кэширует строки внутри и возвращает fetchone()
            # синхронно; fetchone() у результата execute() — это корутина
            # aiosqlite (её нельзя вызывать без await).
            cur.execute("PRAGMA journal_mode")
            row = cur.fetchone()
            current_mode = str(row[0]).lower() if row else ""
            if current_mode != "wal":
                cur.execute("PRAGMA journal_mode=WAL")
        except Exception:  # noqa: BLE001 — не блокируем создание соединения
            pass
    finally:
        cur.close()


SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


# Досоздание новых колонок в уже существующей SQLite-БД (create_all не умеет
# ALTER TABLE). Миграции Alembic — для чистой истории схемы; здесь — мягкая
# совместимость при запуске без ручного `alembic upgrade`.
_TABLE_COLUMNS = {
    "services": {
        "source_path": "TEXT",
        "logging_type": "VARCHAR(32) NOT NULL DEFAULT 'python_logging'",
        "start_command": "TEXT",
        "autostart": "BOOLEAN NOT NULL DEFAULT 0",
        "mode": "VARCHAR(16) NOT NULL DEFAULT 'managed'",
        "health_url": "TEXT",
        "last_heartbeat_at": "DATETIME",
        "heartbeat_payload": "TEXT",
        "control_type": "VARCHAR(32) NOT NULL DEFAULT 'none'",
        "control_target": "TEXT",
        "last_control_at": "DATETIME",
    },
    "incidents": {
        "claimed_by": "VARCHAR(64)",
        "claimed_at": "DATETIME",
        "attempts": "INTEGER NOT NULL DEFAULT 0",
        "next_retry_at": "DATETIME",
        "last_error": "TEXT",
    },
    "ai_analyses": {
        "steps": "INTEGER NOT NULL DEFAULT 0",
        "error": "TEXT",
    },
}


async def _ensure_columns(conn) -> None:
    """Добавить недостающие колонки в существующие таблицы."""
    from sqlalchemy import text

    for table, columns in _TABLE_COLUMNS.items():
        result = await conn.execute(text(f"PRAGMA table_info({table})"))
        existing = {row[1] for row in result.fetchall()}
        if not existing:
            continue
        for column, ddl in columns.items():
            if column not in existing:
                await conn.execute(
                    text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                )


async def init_db(create: bool = True) -> None:
    """Создать каталог БД, таблицы и недостающие колонки (если их ещё нет)."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if create:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await _ensure_columns(conn)
