"""CLI: показать инциденты, их статусы и результаты ИИ (из SQLite).

Запуск:  python scripts/show_incidents.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import selectinload  # noqa: E402

from db.models import Incident, Service  # noqa: E402
from db.session import SessionLocal  # noqa: E402


async def main() -> int:
    async with SessionLocal() as session:
        incidents = (
            await session.scalars(
                select(Incident)
                .options(selectinload(Incident.analyses), selectinload(Incident.service))
                .order_by(Incident.id)
            )
        ).all()
        if not incidents:
            print("Инцидентов пока нет. Создайте: python scripts/simulate_incident.py --preset gateway_timeout")
            return 0
        for inc in incidents:
            svc = inc.service.name if inc.service else "?"
            print(f"\n#{inc.id} [{inc.status}] {svc}: {inc.summary}")
            for a in inc.analyses:
                print(f"   ai_status={a.ai_status} tokens={a.tokens_used}")
                if a.root_cause:
                    print(f"   ROOT CAUSE: {a.root_cause}")
                if a.recommendation:
                    print(f"   RECOMMENDATION: {a.recommendation}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
