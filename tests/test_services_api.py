"""Интеграционные тесты REST API после декомпозиции web/app.py."""

from __future__ import annotations

from conftest import unique_name


def test_services_incidents_processes_api_flow(client, monkeypatch):
    name = unique_name("api")
    response = client.post("/api/services", json={"name": name, "source_path": ""})
    assert response.status_code == 201, response.text
    svc = response.json()
    service_id = svc["id"]
    assert svc["name"] == name and svc["status"] == "unknown"
    assert svc["logging_type"] == "python_logging"
    assert "knowledge_files" in svc

    # дубликат и некорректные данные
    assert client.post("/api/services", json={"name": name}).status_code == 409
    assert client.post("/api/services", json={"name": "../evil"}).status_code == 400
    assert (
        client.post(
            "/api/services", json={"name": unique_name(), "logging_type": "nope"}
        ).status_code
        == 400
    )

    response = client.patch(
        f"/api/services/{service_id}",
        json={"autostart": True, "logging_type": "sitecustomize"},
    )
    assert response.status_code == 200
    assert response.json()["autostart"] is True
    assert response.json()["logging_type"] == "sitecustomize"

    suggestions = client.get(f"/api/services/{service_id}/incident-suggestions")
    assert suggestions.status_code == 200
    assert suggestions.json()["service"] == name
    assert suggestions.json()["suggestions"]

    # сбор логов без source_path — доменная валидация → 400
    assert client.post(f"/api/services/{service_id}/collect-logs").status_code == 400
    assert client.post("/api/services/999999/collect-logs").status_code == 404

    # внешний сервис (health_url) и его валидация
    ext_name = unique_name("extapi")
    bad_ext = client.post(
        "/api/services",
        json={"name": ext_name, "mode": "external"},
    )
    assert bad_ext.status_code == 400
    ext = client.post(
        "/api/services",
        json={
            "name": ext_name,
            "mode": "external",
            "health_url": "http://127.0.0.1:8101/health",
        },
    )
    assert ext.status_code == 201, ext.text
    ext_id = ext.json()["id"]
    assert ext.json()["mode"] == "external"
    assert ext.json()["health_url"] == "http://127.0.0.1:8101/health"
    assert client.post(f"/api/processes/{ext_name}/start").status_code == 400
    assert client.delete(f"/api/services/{ext_id}").status_code == 200

    # push-сервис шлёт heartbeat в менеджер (без своего health-порта)
    push_name = unique_name("push")
    push = client.post("/api/services", json={"name": push_name, "mode": "push"})
    assert push.status_code == 201, push.text
    push_id = push.json()["id"]
    assert push.json()["mode"] == "push" and push.json()["source_path"] == ""
    hb = client.post(
        f"/api/services/{push_name}/heartbeat", json={"cpu": 5, "rps": 100}
    )
    assert hb.status_code == 200 and hb.json()["status"] == "online"
    hb2 = client.post(
        "/api/heartbeat", json={"service_name": push_name, "queue": 7}
    )
    assert hb2.status_code == 200 and hb2.json()["status"] == "online"
    # статистика из heartbeat видна в общей таблице процессов
    hb3 = client.post(
        f"/api/services/{push_name}/heartbeat",
        json={"cpu": 7, "threads": 4, "memory_mb": 12.5, "pid": 4321},
    )
    assert hb3.status_code == 200
    processes = client.get("/api/processes").json()["processes"]
    push_row = next(p for p in processes if p["name"] == push_name)
    assert push_row["mode"] == "push" and push_row["pid"] == 4321
    assert push_row["cpu"] == 7.0 and abs(push_row["memory"] - 12.5 * 1024 * 1024) < 1
    assert "threads: 4" in push_row["note"]
    assert client.post("/api/heartbeat", json={}).status_code == 400
    assert client.post("/api/services/ghost_heartbeat/heartbeat", json={}).status_code == 404
    log_resp = client.post(
        f"/api/services/{push_name}/logs",
        json={"level": "ERROR", "stream": "stderr", "msg": "push error test"},
    )
    assert log_resp.status_code == 200 and log_resp.json()["file"].endswith(".err.log")
    # По умолчанию push-логи ниже ERROR отбрасываются (PUSH_LOG_MIN_LEVEL=ERROR)
    warn_resp = client.post(
        f"/api/services/{push_name}/logs",
        json={"level": "WARNING", "stream": "stderr", "msg": "push warn test"},
    )
    assert warn_resp.status_code == 200
    assert warn_resp.json()["skipped"] is True and warn_resp.json()["file"] is None
    from app_paths import LOGS_DIR

    err_path = LOGS_DIR / f"{push_name}.err.log"
    out_path = LOGS_DIR / f"{push_name}.out.log"
    try:
        assert "push error test" in err_path.read_text(encoding="utf-8")
        assert not out_path.exists()
        # Если порог понизить в настройках — WARNING снова принимается
        monkeypatch.setenv("PUSH_LOG_MIN_LEVEL", "WARNING")
        warn_resp2 = client.post(
            f"/api/services/{push_name}/logs",
            json={"level": "WARNING", "stream": "stderr", "msg": "push warn test"},
        )
        assert warn_resp2.status_code == 200
        assert warn_resp2.json()["file"].endswith(".out.log")
        assert "push warn test" in out_path.read_text(encoding="utf-8")
    finally:
        for path in (err_path, out_path):
            path.unlink(missing_ok=True)
    assert client.post("/api/services/bad%20name/logs", json={}).status_code == 400
    services = client.get("/api/services").json()
    row = next(s for s in services if s["name"] == push_name)
    assert row["last_heartbeat_at"] is not None
    assert client.delete(f"/api/services/{push_id}").status_code == 200

    # инциденты
    created = client.post(
        "/api/incidents",
        json={"service_name": name, "summary": "ERROR: test incident"},
    )
    assert created.status_code == 201, created.text
    incident_id = created.json()["id"]
    assert created.json()["status"] == "pending"

    incident = client.get(f"/api/incidents/{incident_id}")
    assert incident.status_code == 200
    assert incident.json()["service"] == name
    assert incident.json()["analyses"] == []

    listed = client.get("/api/incidents", params={"status": "pending", "limit": 5})
    assert listed.status_code == 200
    assert any(item["id"] == incident_id for item in listed.json())

    assert (
        client.post(
            "/api/incidents", json={"service_name": "missing_svc", "summary": "boom"}
        ).status_code
        == 404
    )
    assert client.get("/api/incidents/999999").status_code == 404
    page = client.get(f"/incidents/{incident_id}", headers={"Accept": "text/html"})
    assert page.status_code == 200

    # процессы и логи
    action = client.post(f"/api/processes/{name}/start")
    assert action.status_code == 200, action.text
    assert action.json()["ok"] is False  # нет команды/пути запуска
    assert client.post(f"/api/processes/{name}/bounce").status_code == 400
    assert client.post("/api/processes/bad%20name/start").status_code == 400
    assert client.post("/api/processes/ghost_svc_xyz/start").status_code == 404
    logs = client.get(f"/api/logs/{name}")
    assert logs.status_code == 200

    # плагины/задачи
    assert client.post("/api/plugins/no_such/run", json={"params": {}}).status_code == 404
    assert client.get("/api/jobs/no_such").status_code == 404

    # отчёты/агрегаты
    assert client.get("/api/reports").status_code == 200
    assert client.get("/api/stats").status_code == 200

    deleted = client.delete(f"/api/services/{service_id}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": service_id, "name": name}
    assert client.get(f"/api/incidents/{incident_id}").status_code == 404
    assert client.get(f"/api/services").status_code == 200
