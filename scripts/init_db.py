"""CLI: создать таблицы БД и заполнить справочник сервисов (Неделя 3).

Запуск:  python scripts/init_db.py
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

from sqlalchemy import func, select  # noqa: E402

from db.models import RestartHistory, Service  # noqa: E402
from db.session import DB_PATH, SessionLocal, init_db  # noqa: E402

SERVICES = ["svc_auth", "svc_orders", "svc_payments", "svc_notifications", "svc_reports"]


async def main() -> int:
    await init_db()
    async with SessionLocal() as session:
        for name in SERVICES:
            existing = await session.scalar(select(Service).where(Service.name == name))
            if existing is None:
                session.add(Service(name=name, status="online"))
        await session.commit()

        # немного истории рестартов, чтобы инструменту get_restart_history было что показать
        total_restarts = await session.scalar(select(func.count(RestartHistory.id)))
        if not total_restarts:
            reports = await session.scalar(
                select(Service).where(Service.name == "svc_reports")
            )
            if reports is not None:
                now = datetime.now(timezone.utc)
                for i in range(3):
                    session.add(
                        RestartHistory(
                            service_id=reports.id,
                            restarted_at=now - timedelta(minutes=15 * (i + 1)),
                            reason="pm2 autorestart after crash: report worker out of memory",
                        )
                    )
                reports.last_restart_at = now - timedelta(minutes=15)
                await session.commit()

        services = (
            await session.scalars(select(Service).order_by(Service.id))
        ).all()
        print(f"БД готова: {DB_PATH}")
        print("Сервисы: " + ", ".join(s.name for s in services))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
