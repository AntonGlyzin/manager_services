"""Тесты прикладного слоя: каталог сервисов, процессы, инциденты."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from application.incident_service import IncidentService
from application.process_service import ProcessService
from application.service_catalog import ServiceCatalog
from db.models import AiAnalysis, Incident, RestartHistory, Service
from db.repositories import ServiceRepository
from db.session import SessionLocal, init_db
from domain.errors import ConflictError, NotFoundError, ValidationError
from tests.test_app_factory import FakeManager as _BaseFake


def unique_name(prefix: str = "svc") -> str:
    import uuid

    return f"{prefix}_{uuid.uuid4().hex[:8]}"


class FakeProcessManager(_BaseFake):
    """Фейковый менеджер процессов с записью вызовов и статусами действий."""

    def __init__(self) -> None:
        super().__init__()
        self.managed: set[str] = set()
        self.action_status = "online"

    def register_service(self, name, source_path, start_command="", autostart=False):
        self.managed.add(name)
        self.calls.append(
            ("register_service", name, source_path, start_command, autostart)
        )

    def unregister_service(self, name):
        self.managed.discard(name)
        self.calls.append(("unregister_service", name))

    def get(self, name):
        return object() if name in self.managed else None

    def _action(self, action, name):
        self.calls.append((action, name))
        status = self.action_status if action != "stop" else "stopped"
        return {"name": name, "status": status, "ok": True}

    def start(self, name):
        return self._action("start", name)

    def stop(self, name):
        return self._action("stop", name)

    def restart(self, name):
        return self._action("restart", name)


@pytest.fixture
def audit_events():
    events: list[tuple] = []

    def audit(action, /, **fields):
        events.append((action, fields))

    return events, audit


async def test_service_catalog_crud_validation_and_process_sync(audit_events):
    await init_db()
    events, audit = audit_events
    pm = FakeProcessManager()
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm, audit=audit)
        name = unique_name("cat")
        svc = await catalog.create(
            name=name,
            source_path=" C:/tmp/app ",
            logging_type="python_logging",
            start_command=" python main.py ",
            autostart=True,
        )
        assert svc.name == name
        assert svc.source_path == "C:/tmp/app"
        assert svc.start_command == "python main.py"
        assert svc.status == "unknown" and svc.autostart is True
        assert ("register_service", name, "C:/tmp/app", "python main.py", True) in pm.calls
        assert events[-1][0] == "service.create"

        with pytest.raises(ConflictError, match="уже существует"):
            await catalog.create(name=name)
        with pytest.raises(ValidationError, match="имя сервиса"):
            await catalog.create(name="../evil")
        with pytest.raises(ValidationError, match="не может быть пустым"):
            await catalog.create(name="   ")
        with pytest.raises(ValidationError, match="зарезервировано"):
            await catalog.create(name="ai_worker")
        with pytest.raises(ValidationError, match="неизвестный тип логирования"):
            await catalog.create(name=unique_name(), logging_type="nope")

        new_name = unique_name("cat")
        updated = await catalog.update(
            svc.id,
            name=new_name,
            source_path="",
            logging_type="sitecustomize",
            start_command="",
            autostart=False,
        )
        assert updated.name == new_name
        assert updated.logging_type == "sitecustomize"
        assert ("unregister_service", name) in pm.calls
        assert ("register_service", new_name, "", "", False) in pm.calls
        assert events[-1][0] == "service.update"
        assert events[-1][1]["old_name"] == name

        # Конфликт имени при переименовании в занятое.
        other = await catalog.create(name=unique_name("cat2"))
        with pytest.raises(ConflictError):
            await catalog.update(other.id, name=new_name)

        with pytest.raises(NotFoundError, match="service not found"):
            await catalog.get(999_999)

        deleted = await catalog.delete(updated.id)
        assert deleted == {"deleted": updated.id, "name": new_name}
        assert ("unregister_service", new_name) in pm.calls
        assert events[-1][0] == "service.delete"
        with pytest.raises(NotFoundError):
            await catalog.get(updated.id)
        await catalog.delete(other.id)


async def test_service_delete_cascades_related_rows():
    await init_db()
    pm = FakeProcessManager()
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(name=unique_name("cascade"))
        incident = Incident(service_id=svc.id, summary="boom", status="done")
        session.add(incident)
        await session.flush()
        session.add(
            AiAnalysis(
                incident_id=incident.id,
                ai_status="done",
                root_cause="cause",
                recommendation="fix",
                tokens_used=10,
            )
        )
        session.add(
            RestartHistory(
                service_id=svc.id,
                restarted_at=datetime.now(timezone.utc),
                reason="test",
            )
        )
        await session.commit()
        service_id, incident_id = svc.id, incident.id

        await catalog.delete(service_id)

        assert await session.scalar(
            select(func.count()).select_from(Incident).where(Incident.id == incident_id)
        ) == 0
        assert await session.scalar(
            select(func.count()).select_from(AiAnalysis).where(
                AiAnalysis.incident_id == incident_id
            )
        ) == 0
        assert await session.scalar(
            select(func.count()).select_from(RestartHistory).where(
                RestartHistory.service_id == service_id
            )
        ) == 0
        assert await session.get(Service, service_id) is None


async def test_process_service_syncs_status_and_restart_history(audit_events, tmp_path):
    await init_db()
    events, audit = audit_events
    pm = FakeProcessManager()
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm, audit=audit)
        svc = await catalog.create(name=unique_name("proc"))
        service = ProcessService(session, pm, audit=audit, logs_dir=tmp_path)

        with pytest.raises(ValidationError, match="действие"):
            await service.perform_action(svc.name, "bounce")
        with pytest.raises(ValidationError, match="некорректное имя"):
            await service.perform_action("bad name", "start")
        with pytest.raises(NotFoundError, match="не управляется вебом"):
            await service.perform_action(unique_name("ghost"), "start")

        result = await service.perform_action(svc.name, "restart")
        assert result["status"] == "online"
        await session.refresh(svc)
        assert svc.status == "online"
        assert svc.last_restart_at is not None
        history = list(
            (
                await session.scalars(
                    select(RestartHistory).where(RestartHistory.service_id == svc.id)
                )
            ).all()
        )
        assert len(history) == 1
        assert history[0].reason == "web console restart"
        assert events[-1][0] == "process.action"

        await service.perform_action(svc.name, "stop")
        await session.refresh(svc)
        assert svc.status == "stopped"
        await catalog.delete(svc.id)


async def test_incident_service_create_get_and_suggestions():
    await init_db()
    pm = FakeProcessManager()
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(name=unique_name("inc"))
        incidents = IncidentService(session)

        with pytest.raises(NotFoundError, match="service 'missing' not found"):
            await incidents.create("missing", "summary text")
        incident, returned = await incidents.create(svc.name, "В логах ошибки")
        assert returned.name == svc.name
        assert incident.status == "pending"

        loaded = await incidents.get(incident.id)
        assert loaded.id == incident.id and loaded.service.name == svc.name
        listed = await incidents.list(status="pending", limit=10)
        assert any(i.id == incident.id for i in listed)
        with pytest.raises(NotFoundError, match="incident not found"):
            await incidents.get(999_999)

        name, suggestions = await incidents.suggestions(svc.id)
        assert name == svc.name and suggestions
        with pytest.raises(NotFoundError, match="service not found"):
            await incidents.suggestions(999_999)

        await catalog.delete(svc.id)
