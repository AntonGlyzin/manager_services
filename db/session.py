"""Асинхронный доступ к БД: SQLite + SQLAlchemy 2.0 (async) + aiosqlite.

WAL-режим (п.9 решения): читатели (дашборд) не блокируют писателя (воркер).
"""

from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .models import Base

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("DB_PATH", str(ROOT / "data" / "app.db")))
DB_URL = f"sqlite+aiosqlite:///{DB_PATH}"

engine = create_async_engine(DB_URL, echo=False)


@event.listens_for(engine.sync_engine, "connect")
def _set_sqlite_pragma(dbapi_conn, _record) -> None:
    """Включить WAL и разумные таймауты на каждом новом соединении."""
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def init_db(create: bool = True) -> None:
    """Создать каталог БД и таблицы (если их ещё нет)."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if create:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
