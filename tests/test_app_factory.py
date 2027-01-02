"""Тесты фабрики приложения, DI-контейнера и HTML-страниц."""

from __future__ import annotations

from fastapi.testclient import TestClient

from application.jobs import JobManager
from web.container import build_container
from web.factory import create_app


class FakeManager:
    """Заглушка ProcessManager для тестов фабрики/жизненного цикла."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def sync_services(self, payload):
        self.calls.append(("sync_services", payload))
        return len(payload)

    def autostart(self):
        self.calls.append(("autostart",))

    def shutdown(self):
        self.calls.append(("shutdown",))

    def refresh_llm_process(self):
        self.calls.append(("refresh_llm_process",))

    def restart_ai_worker(self):
        self.calls.append(("restart_ai_worker",))
        return {"ok": True, "status": "online"}

    def status(self):
        return []

    def get(self, name):
        return None


def test_create_app_uses_container_and_lifespan():
    pm = FakeManager()
    container = build_container(process_manager=pm, job_manager=JobManager())
    app = create_app(container=container)
    assert app.state.container is container
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/tools").status_code == 200
    names = [call[0] for call in pm.calls]
    assert names[0] == "sync_services"
    assert "autostart" in names
    assert names[-1] == "shutdown"


def test_openapi_contains_public_contract():
    from web.app import app

    paths = app.openapi()["paths"]
    for path in (
        "/health",
        "/ready",
        "/stats",
        "/metrics",
        "/login",
        "/logout",
        "/",
        "/incidents/{incident_id}",
        "/reports",
        "/plugins",
        "/settings",
        "/tools",
        "/api/services",
        "/api/incidents",
        "/api/processes",
        "/api/plugins",
        "/api/jobs",
        "/api/settings",
        "/api/tools",
        "/api/tools/{name}/run",
    ):
        assert path in paths, path
    assert "get" in paths["/api/services"]
    assert "post" in paths["/api/services"]
    assert "patch" in paths["/api/services/{service_id}"]
    assert "delete" in paths["/api/services/{service_id}"]
    assert "post" in paths["/api/processes/{name}/{action}"]
    assert "put" in paths["/api/settings"]


def test_language_switch_cookie(client):
    response = client.get("/lang/en?next=/", follow_redirects=False)
    assert response.status_code == 303
    assert "lang=en" in response.headers.get("set-cookie", "")
    page = client.get("/", headers={"Accept": "text/html"})
    assert page.status_code == 200
    assert "Services" in page.text and "Plugins" in page.text
    client.get("/lang/ru?next=/", follow_redirects=False)
    page_ru = client.get("/", headers={"Accept": "text/html"})
    assert "Сервисы" in page_ru.text


def test_pages_and_meta_endpoints_render(client):
    assert client.get("/health").json() == {"status": "ok"}
    for path in ("/", "/reports", "/plugins", "/settings", "/tools", "/login", "/documentation"):
        response = client.get(path, headers={"Accept": "text/html"})
        assert response.status_code == 200, path
        assert "text/html" in response.headers["content-type"]
    doc = client.get("/documentation/01-architecture.md", headers={"Accept": "text/html"})
    assert doc.status_code == 200 and "Архитектура" in doc.text
    assert client.get("/documentation/nope.md").status_code == 404

    html = client.get("/settings").text
    assert "Провайдер LLM" in html
    assert "LLM_PROVIDER" in html
    assert "data-setting" in html

    tools = client.get("/tools").text
    assert "restart_service" in tools
    api_tools = client.get("/api/tools").json()
    assert any(t["name"] == "restart_service" for t in api_tools)

    jobs = client.get("/api/jobs").json()
    assert isinstance(jobs, list)
    plugins = client.get("/api/plugins").json()
    assert isinstance(plugins, list) and plugins
