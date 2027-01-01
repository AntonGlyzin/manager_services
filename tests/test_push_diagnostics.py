"""Тесты запроса диагностического снимка логов у push-клиента."""

from __future__ import annotations

import json

from ai.tools.get_recent_logs import _read_logs
from application.diagnostics import DiagnosticsBroker, diagnostics_broker
from application.heartbeat_service import HeartbeatService
from application.log_ingest import LogIngestService
from conftest import unique_name
from db.models import Service
from db.repositories import ServiceRepository
from db.session import SessionLocal, init_db
from manager_client import ManagerClient


def test_client_sends_recent_log_snapshot_on_error_response():
    calls: list[tuple[str, dict, dict]] = []
    snapshot_payloads: list[dict] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        if url.endswith("/api/services/svc_diag/logs"):
            assert payload["level"] == "ERROR"
            return True, json.dumps(
                {"ok": True, "diagnostics": {"id": "req-1", "lines": 50}}
            )
        if url.endswith("/api/services/svc_diag/diagnostics"):
            snapshot_payloads.append(payload)
            return True, json.dumps({"ok": True, "count": len(payload["logs"])})
        if url.endswith("/api/heartbeat"):
            return True, json.dumps({"ok": True})
        return True, "ok"

    client = ManagerClient("svc_diag", transport=transport)
    # INFO/WARNING фильтруются при отправке, но остаются в локальном буфере
    assert client.send_log("INFO", "request started") is True
    assert client.send_log("WARNING", "slow query") is True
    assert not calls  # ниже порога — HTTP-запросов нет
    assert client.send_log("ERROR", "boom") is True

    assert len(snapshot_payloads) == 1
    snap = snapshot_payloads[0]
    assert snap["request_id"] == "req-1"
    messages = [entry["msg"] for entry in snap["logs"]]
    assert messages == ["request started", "slow query", "boom"]
    levels = [entry["level"] for entry in snap["logs"]]
    assert levels == ["INFO", "WARNING", "ERROR"]


def test_client_handles_diagnostics_request_in_heartbeat_response():
    calls: list[tuple[str, dict, dict]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        if url.endswith("/api/heartbeat"):
            return True, json.dumps(
                {"ok": True, "diagnostics": {"id": "req-hb", "lines": 10}}
            )
        if url.endswith("/diagnostics"):
            return True, json.dumps({"ok": True})
        return True, "ok"

    client = ManagerClient("svc_hb_diag", transport=transport)
    client.send_log("INFO", "before")
    assert client.send_heartbeat() is True
    diag_calls = [c for c in calls if c[0].endswith("/diagnostics")]
    assert len(diag_calls) == 1
    assert diag_calls[0][1]["request_id"] == "req-hb"
    assert [e["msg"] for e in diag_calls[0][1]["logs"]] == ["before"]


def test_log_ingest_requests_snapshot_on_error_and_tool_reads_it(tmp_path):
    logs = LogIngestService(logs_dir=tmp_path)
    name = unique_name("diaglog")
    try:
        assert logs.append(name, {"level": "INFO", "msg": "info skipped"}).get("skipped") is True
        assert logs.append(name, {"level": "WARNING", "msg": "warn skipped"}).get("skipped") is True
        res = logs.append(
            name,
            {
                "level": "ERROR",
                "msg": "boom",
                "ts": "2027-01-01T10:00:03.000+00:00",
            },
        )
        assert res["file"] == f"{name}.err.log"
        assert res["diagnostics"]["id"]
        request_id = res["diagnostics"]["id"]
        assert diagnostics_broker.peek(name)["id"] == request_id

        snapshot = logs.save_snapshot(
            name,
            [
                {"ts": "2027-01-01T10:00:01.000+00:00", "level": "INFO", "msg": "request started"},
                {"ts": "2027-01-01T10:00:02.000+00:00", "level": "WARNING", "msg": "slow query"},
                {"ts": "2027-01-01T10:00:03.000+00:00", "level": "ERROR", "msg": "boom"},
            ],
        )
        assert snapshot["count"] == 3 and snapshot["file"] == f"{name}.snapshot.log"
        diagnostics_broker.complete(name, request_id)
        assert diagnostics_broker.peek(name) is None

        records = _read_logs(tmp_path, name, 10, "INFO")
        # ERROR "boom" есть и в err.log, и в snapshot — должен остаться один,
        # записи отсортированы по времени (включая INFO/WARNING из snapshot).
        assert [r["msg"] for r in records] == [
            "request started",
            "slow query",
            "boom",
        ]
    finally:
        diagnostics_broker.complete(name)


async def test_heartbeat_without_and_with_diagnostics_request():
    await init_db()
    name = unique_name("diag_hb")
    broker = DiagnosticsBroker()
    async with SessionLocal() as session:
        session.add(Service(name=name, mode="push", status="ok"))
        await session.commit()
        heartbeat = HeartbeatService(session)
        result = await heartbeat.record(name, {"cpu": 1})
        assert "diagnostics" not in result
        broker.request(name)
        # HeartbeatService использует общий diagnostics_broker
        diagnostics_broker.request(name)
        try:
            result2 = await heartbeat.record(name, {"cpu": 2})
            assert result2["diagnostics"]["id"]
            assert result2["diagnostics"]["lines"] >= 1
        finally:
            diagnostics_broker.complete(name)
        try:
            svc = await ServiceRepository(session).get_by_name(name)
            if svc is not None:
                await ServiceRepository(session).delete_with_related(svc)
        finally:
            diagnostics_broker.complete(name)
