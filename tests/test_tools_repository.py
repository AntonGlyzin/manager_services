"""Тесты инструментов агента: работа через репозитории и настройки."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from ai.tools import ToolContext, build_tools
from conftest import unique_name
from db.models import Incident, Service
from db.repositories import ServiceRepository
from db.session import SessionLocal, init_db


async def test_tools_use_repositories(monkeypatch):
    await init_db()
    async with SessionLocal() as session:
        service = Service(name=unique_name("tool"), status="online")
        session.add(service)
        await session.flush()
        incident = Incident(service_id=service.id, summary="tool test", status="done")
        session.add(incident)
        await session.commit()
        ctx = ToolContext(
            session=session,
            logs_dir=Path("logs"),
            rag=None,
            allow_restart=False,
            incident_id=incident.id,
        )
        tools = build_tools(ctx)

        status = json.loads(
            await tools["get_service_status"].run(service_name=service.name)
        )
        assert status["service"] == service.name
        assert status["status"] == "online"
        assert status["latest_incident_status"] == "done"

        missing = json.loads(
            await tools["get_service_status"].run(service_name="no_such_service")
        )
        assert "not found" in missing["error"]

        await ServiceRepository(session).record_restart(
            service, incident_id=incident.id, reason="manual check"
        )
        history = json.loads(
            await tools["get_restart_history"].run(service_name=service.name)
        )
        assert history["service"] == service.name
        assert len(history["restarts"]) == 1
        assert history["restarts"][0]["reason"] == "manual check"
        assert history["restarts"][0]["incident_id"] == incident.id

        # выключенный по умолчанию restart_service только рекомендует
        disabled = json.loads(
            await tools["restart_service"].run(
                service_name=service.name, reason="check"
            )
        )
        assert disabled["status"] == "disabled"

        # включённый restart_service пишет историю и время перезапуска
        ctx.allow_restart = True
        tools = build_tools(ctx)

        calls = []

        def fake_run(args, **kwargs):
            calls.append(args)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(subprocess, "run", fake_run)
        restarted = json.loads(
            await tools["restart_service"].run(
                service_name=service.name, reason="check"
            )
        )
        assert restarted["status"] == "restarted"
        assert calls == [["pm2", "restart", service.name]]

        rows = await ServiceRepository(session).get(service.id)
        assert rows is not None and rows.last_restart_at is not None
        history = json.loads(
            await tools["get_restart_history"].run(service_name=service.name)
        )
        assert len(history["restarts"]) == 2
