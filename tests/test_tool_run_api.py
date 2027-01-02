"""Тесты ручного запуска инструментов агента через /api/tools/{name}/run."""

from __future__ import annotations

from tests.conftest import unique_name


def test_run_tool_success_and_param_coercion(client):
    name = unique_name("svc_tool")
    created = client.post("/api/services", json={"name": name, "mode": "push"})
    assert created.status_code in (200, 201), created.text

    status = client.post(
        "/api/tools/get_service_status/run",
        json={"params": {"service_name": name}},
    )
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["ok"] is True
    assert body["result"]["service"] == name
    assert body["result"]["status"] in ("online", "unknown", "stopped", "offline")
    assert "duration_ms" in body

    logs = client.post(
        "/api/tools/get_recent_logs/run",
        json={"params": {"service_name": name, "limit": "5", "min_level": "INFO"}},
    )
    assert logs.status_code == 200, logs.text
    data = logs.json()
    assert data["ok"] is True
    assert data["result"]["service"] == name
    assert data["result"]["min_level"] == "INFO"


def test_run_tool_validation_and_errors(client):
    missing = client.post(
        "/api/tools/get_service_status/run",
        json={"params": {}},
    )
    assert missing.status_code == 400
    assert "service_name" in missing.json()["detail"]

    unknown = client.post(
        "/api/tools/no_such_tool/run",
        json={"params": {}},
    )
    assert unknown.status_code == 404

    extra = client.post(
        "/api/tools/get_service_status/run",
        json={"params": {"service_name": "x", "bogus": 1}},
    )
    assert extra.status_code == 400
    assert "bogus" in extra.json()["detail"]

    bad_type = client.post(
        "/api/tools/get_recent_logs/run",
        json={"params": {"service_name": "x", "limit": "abc"}},
    )
    assert bad_type.status_code == 400

    disabled = client.post(
        "/api/tools/restart_service/run",
        json={"params": {"service_name": "x", "reason": "test"}},
    )
    assert disabled.status_code == 400
    assert "выключен" in disabled.json()["detail"]


def test_tools_page_contains_runner_form(client):
    html = client.get("/tools").text
    assert 'id="tool-runner"' in html
    assert 'id="tool-select"' in html
    assert "/run" in html  # JS обращается к /api/tools/<name>/run
