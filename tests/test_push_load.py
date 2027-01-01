"""Проверка push-режима: несколько сервисов шлют heartbeat одновременно."""

from __future__ import annotations

import asyncio

from application.heartbeat_service import HeartbeatService
from conftest import unique_name
from db.models import Service
from db.repositories import ServiceRepository
from db.session import SessionLocal, init_db


async def test_nine_push_services_heartbeat_concurrently():
    await init_db()
    names = [unique_name("pushload") for _ in range(9)]
    async with SessionLocal() as session:
        for idx, name in enumerate(names):
            session.add(Service(name=name, mode="push", status="offline"))
        await session.commit()

    async def beat(idx: int, name: str) -> dict:
        async with SessionLocal() as session:
            return await HeartbeatService(session).record(
                name, {"cpu": idx, "threads": 2 + idx, "memory_mb": 10 + idx}
            )

    try:
        results = await asyncio.gather(
            *(beat(idx, name) for idx, name in enumerate(names))
        )
        assert all(r["ok"] and r["status"] == "online" for r in results)
        async with SessionLocal() as session:
            repo = ServiceRepository(session)
            for idx, name in enumerate(names):
                svc = await repo.get_by_name(name)
                assert svc is not None and svc.status == "online"
                assert svc.last_heartbeat_at is not None
                assert f'"cpu": {idx}' in (svc.heartbeat_payload or "")
    finally:
        async with SessionLocal() as session:
            repo = ServiceRepository(session)
            for name in names:
                svc = await repo.get_by_name(name)
                if svc is not None:
                    await repo.delete_with_related(svc)
