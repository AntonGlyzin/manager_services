"""Тесты очереди инцидентов и прикладного разбора (репозиторий/очередь/воркер)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from application.incident_queue import IncidentQueue
from db.models import AiAnalysis, Incident
from db.repositories import IncidentRepository, ServiceRepository
from db.session import SessionLocal, init_db
from tests.test_worker_queue import _make_incident


async def test_queue_heartbeat_fenced_update_and_repository_queries():
    await init_db()
    svc_id, inc_id = await _make_incident("queue repo test")
    queue = IncidentQueue()
    assert await queue.claim_next("w-hb") == inc_id

    async with SessionLocal() as session:
        inc = await session.get(Incident, inc_id)
        inc.claimed_at = datetime.now(timezone.utc) - timedelta(seconds=120)
        await session.commit()
        old_claim = inc.claimed_at

    # heartbeat чужого воркера не продлевает lease, свой — продлевает
    assert await queue.heartbeat(inc_id, "other") is False
    assert await queue.heartbeat(inc_id, "w-hb") is True
    async with SessionLocal() as session:
        inc = await session.get(Incident, inc_id)
        new_claim = (
            inc.claimed_at.replace(tzinfo=timezone.utc)
            if inc.claimed_at.tzinfo is None
            else inc.claimed_at
        )
        old_claim_aware = (
            old_claim.replace(tzinfo=timezone.utc)
            if old_claim.tzinfo is None
            else old_claim
        )
        assert new_claim > old_claim_aware

    # get_claimed проверяет владельца
    async with SessionLocal() as session:
        repo = IncidentRepository(session)
        assert await repo.get_claimed(inc_id, "other") is None
        claimed = await repo.get_claimed(inc_id, "w-hb")
        assert claimed is not None
        incident, service = claimed
        assert incident.id == inc_id and service is not None and service.id == svc_id
        # fenced_update чужим воркером не проходит (rollback)
        assert await repo.fenced_update(inc_id, "other", {"last_error": "x"}) is False
        # своим — проходит; фиксируем анализ и коммитим (как IncidentProcessor)
        assert (
            await repo.fenced_update(
                inc_id, "w-hb", {"status": "done", "claimed_by": None}
            )
            is True
        )
        await repo.save_analysis(
            AiAnalysis(
                incident_id=inc_id,
                ai_status="done",
                root_cause="cause",
                recommendation="fix",
                tokens_used=3,
                steps=1,
            )
        )

    async with SessionLocal() as session:
        inc = await session.get(Incident, inc_id)
        assert inc.status == "done" and inc.claimed_by is None

        # запросы для инструментов агента
        repo = IncidentRepository(session)
        latest = await repo.latest_for_service(svc_id)
        assert latest is not None and latest.id == inc_id
        service = await ServiceRepository(session).get(svc_id)
        await ServiceRepository(session).record_restart(
            service, incident_id=inc_id, reason="manual check"
        )
        history = await repo.restart_history_for_service(svc_id, limit=5)
        assert len(history) == 1 and history[0].reason == "manual check"
        assert service.last_restart_at is not None
