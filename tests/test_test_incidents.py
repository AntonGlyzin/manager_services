"""Тесты базовых тестовых инцидентов, логов ошибок и форматов времени."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from conftest import unique_name


def test_fmt_dt_and_iso_treat_naive_as_utc():
    from web.serializers import fmt_dt, iso

    naive = datetime(2027, 1, 1, 10, 30, 0)
    aware = datetime(2027, 1, 1, 10, 30, 0, tzinfo=timezone.utc)
    assert iso(naive) == iso(aware) == "2027-01-01T10:30:00+00:00"
    expected = naive.replace(tzinfo=timezone.utc).astimezone().strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    assert fmt_dt(naive) == expected
    assert fmt_dt(aware) == expected
    assert fmt_dt("2027-01-01T10:30:00+00:00") == expected
    assert fmt_dt(None) == "—"


def test_base_test_scenarios_available_without_services(client):
    resp = client.get("/api/test-incidents")
    assert resp.status_code == 200
    presets = resp.json()["presets"]
    keys = {item["key"] for item in presets}
    assert {"gateway_timeout", "brute_force", "reports_oom", "smtp_outage", "db_timeout"} <= keys
    for item in presets:
        assert item["service"] and item["summary"] and item["log_message"]


def test_create_test_incident_writes_error_log(client):
    from app_paths import LOGS_DIR

    name = unique_name("tinc")
    log_path = LOGS_DIR / f"{name}.err.log"
    try:
        resp = client.post(
            "/api/incidents/test",
            json={"preset": "gateway_timeout", "service_name": name},
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["service"] == name
        assert data["status"] == "pending"
        assert data["preset"] == "gateway_timeout"
        assert data["log_file"] == f"{name}.err.log"
        assert "Таймаут платёжного шлюза" in data["summary"]

        assert log_path.exists()
        records = [
            json.loads(line)
            for line in log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert len(records) == 1
        rec = records[0]
        assert rec["level"] == "ERROR"
        assert rec["source"] == "test_incident"
        assert "payment gateway timeout on gw-1" in rec["msg"]

        incident = client.get(f"/api/incidents/{data['id']}")
        assert incident.status_code == 200
        body = incident.json()
        assert body["created_at"].endswith("+00:00")
        # Лог записан до создания инцидента — watcher не создаст дубль
        log_ts = datetime.fromisoformat(rec["ts"]).astimezone(timezone.utc)
        created = datetime.fromisoformat(body["created_at"])
        assert log_ts <= created
    finally:
        services = client.get("/api/services").json()
        row = next((s for s in services if s["name"] == name), None)
        if row is not None:
            client.delete(f"/api/services/{row['id']}")
        log_path.unlink(missing_ok=True)


def test_create_test_incident_autocreates_service(client):
    from app_paths import LOGS_DIR

    name = "svc_payments"
    # На случай, если сервис уже есть в общей тестовой БД — убираем перед тестом.
    services = client.get("/api/services").json()
    existing = next((s for s in services if s["name"] == name), None)
    if existing is not None:
        client.delete(f"/api/services/{existing['id']}")
    log_path = LOGS_DIR / f"{name}.err.log"
    try:
        resp = client.post("/api/incidents/test", json={"preset": "gateway_timeout"})
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["service"] == name
        services = client.get("/api/services").json()
        svc = next(s for s in services if s["name"] == name)
        assert svc["mode"] == "push"
        assert log_path.exists() and "payment gateway timeout" in log_path.read_text(
            encoding="utf-8"
        )
    finally:
        services = client.get("/api/services").json()
        row = next((s for s in services if s["name"] == name), None)
        if row is not None:
            client.delete(f"/api/services/{row['id']}")
        log_path.unlink(missing_ok=True)


def test_test_incident_validation_and_suggestions(client):
    assert (
        client.post("/api/incidents/test", json={"preset": "no_such_preset"}).status_code
        == 400
    )
    # Имя процесса консоли зарезервировано и для сервисов из БД
    assert (
        client.post("/api/services", json={"name": "plugin_worker"}).status_code == 400
    )

    name = unique_name("sugg")
    created = client.post("/api/services", json={"name": name, "mode": "push"})
    assert created.status_code == 201
    svc_id = created.json()["id"]
    try:
        sug = client.get(f"/api/services/{svc_id}/incident-suggestions")
        assert sug.status_code == 200
        items = sug.json()["suggestions"]
        preset = next(item for item in items if item.get("key") == "gateway_timeout")
        assert name in preset["summary"] or "payment gateway timeout" in preset["summary"]
    finally:
        client.delete(f"/api/services/{svc_id}")


def test_log_watcher_ignores_synthetic_test_logs():
    from application.log_incident_watcher import _parse_error_lines

    line = json.dumps(
        {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": "ERROR",
            "source": "test_incident",
            "msg": "synthetic test error",
        }
    )
    assert _parse_error_lines(line + "\n", "svc_test") == []
