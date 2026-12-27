"""CLI: создать инцидент (статус pending) для проверки AI Worker.

Примеры:
  python scripts/simulate_incident.py --preset gateway_timeout
  python scripts/simulate_incident.py --service svc_auth --summary "..."

После создания инцидент лежит в очереди (incidents.status = pending),
его заберёт AI Worker: `python scripts/run_worker.py --once`.
"""

from __future__ import annotations

import argparse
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

from ai.presets import INCIDENT_PRESETS  # noqa: E402
from db.models import Incident, Service  # noqa: E402
from db.session import SessionLocal, init_db  # noqa: E402

PRESETS = INCIDENT_PRESETS


async def _create(service_name: str, summary: str) -> int:
    await init_db()
    async with SessionLocal() as session:
        service = await session.scalar(select(Service).where(Service.name == service_name))
        if service is None:
            service = Service(name=service_name, status="online")
            session.add(service)
            await session.flush()
        incident = Incident(service_id=service.id, summary=summary, status="pending")
        session.add(incident)
        await session.commit()
        return incident.id


def main() -> int:
    parser = argparse.ArgumentParser(description="Создать инцидент для AI Worker")
    parser.add_argument("--preset", choices=sorted(PRESETS), help="готовый сценарий инцидента")
    parser.add_argument("--service", help="имя сервиса, например svc_auth")
    parser.add_argument("--summary", help="текст инцидента")
    args = parser.parse_args()

    if args.preset:
        service_name, summary = PRESETS[args.preset]
    elif args.service and args.summary:
        service_name, summary = args.service, args.summary
    else:
        parser.error("укажите --preset или одновременно --service и --summary")

    incident_id = asyncio.run(_create(service_name, summary))
    print(f"Инцидент #{incident_id} создан: {service_name} — status=pending")
    print("Запустите воркер: python scripts/run_worker.py --once")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
