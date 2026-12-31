"""Тесты безопасности веб-консоли: Host/Origin/токен, настройки, валидация."""

from __future__ import annotations

from conftest import unique_name

from ai.config import AiConfig
from ai.llm import build_headers


def test_host_origin_and_validation(client):
    r = client.get("/api/services", headers={"Host": "evil.example:8000"})
    assert r.status_code == 400
    r = client.post("/api/services", json={"name": "../evil"})
    assert r.status_code == 400
    r = client.get("/api/logs/bad%20name")
    assert r.status_code in (400, 404)
    # Origin / Sec-Fetch-Site для изменяющих методов
    r = client.post(
        "/api/services",
        json={"name": unique_name()},
        headers={"Origin": "http://evil.example"},
    )
    assert r.status_code == 403
    r = client.post(
        "/api/services",
        json={"name": unique_name()},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert r.status_code == 403
    # создание с корректным Origin
    name = unique_name()
    r = client.post(
        "/api/services",
        json={"name": name, "logging_type": "python_logging"},
        headers={"Origin": "http://127.0.0.1:8000"},
    )
    assert r.status_code == 201
    assert client.delete(f"/api/services/{r.json()['id']}").status_code == 200


def test_token_auth_and_login_flow(client, monkeypatch):
    monkeypatch.setenv("APP_TOKEN", "secret-test-token")
    client.cookies.clear()
    assert client.get("/api/settings").status_code == 401
    assert client.get("/health").status_code == 200
    assert client.get("/metrics", headers={"X-API-Token": "wrong"}).status_code == 401
    assert client.get("/api/settings", headers={"X-API-Token": "secret-test-token"}).status_code == 200
    assert client.get(
        "/api/settings", headers={"Authorization": "Bearer secret-test-token"}
    ).status_code == 200
    assert client.get(
        "/api/settings",
        headers={"Authorization": "Basic c2VjcmV0LXRlc3QtdG9rZW46"},
    ).status_code == 200
    r = client.get("/", headers={"Accept": "text/html"}, follow_redirects=False)
    assert r.status_code == 303 and "/login" in r.headers["location"]
    assert client.get("/login").status_code == 200
    assert client.post("/login", data={"token": "wrong"}).status_code == 401
    r = client.post(
        "/login",
        data={"token": "secret-test-token", "next": "/plugins"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/plugins"
    assert client.get("/api/settings").status_code == 200
    r = client.get("/logout", follow_redirects=False)
    assert r.status_code == 303
    client.cookies.clear()
    assert client.get("/api/settings").status_code == 401


def test_protected_settings_and_deepseek(client, monkeypatch):
    monkeypatch.setenv("APP_TOKEN", "")
    monkeypatch.setenv("LLM_PROVIDER", "external")
    client.cookies.clear()
    data = client.get("/api/settings").json()
    flat = data["settings"]
    assert "APP_TOKEN" not in flat
    assert "LLM_EXTERNAL_API_KEY" not in flat
    assert "LLM_DEEPSEEK_API_KEY" not in flat

    base_url = flat["LLM_EXTERNAL_BASE_URL"]
    r = client.put(
        "/api/settings",
        json={"settings": {"LLM_EXTERNAL_BASE_URL": "https://evil.example/v1"}},
    )
    assert r.status_code == 400
    r = client.put("/api/settings", json={"settings": {"APP_TOKEN": "hacked"}})
    assert r.status_code == 400
    # неизменённый protected-ключ допустим
    r = client.put(
        "/api/settings",
        json={"settings": {"LLM_EXTERNAL_BASE_URL": base_url, "LLM_MAX_RETRIES": "1"}},
    )
    assert r.status_code == 200
    assert r.json()["changed"] == ["LLM_MAX_RETRIES"]

    # DeepSeek-провайдер: ключ не раскрывается, конфиг подхватывает значения
    r = client.put(
        "/api/settings",
        json={
            "settings": {
                "LLM_PROVIDER": "deepseek",
                "LLM_DEEPSEEK_MODEL": "deepseek-reasoner",
            },
            "llm_deepseek_api_key": "sk-test-deepseek",
            "clear_deepseek_api_key": False,
        },
    )
    assert r.status_code == 200
    assert r.json()["settings"]["llm_deepseek_api_key_set"] is True
    assert "sk-test-deepseek" not in client.get("/api/settings").text
    cfg = AiConfig()
    assert cfg.llm_provider == "deepseek"
    assert cfg.llm_base_url == "https://api.deepseek.com/v1"
    assert cfg.llm_model == "deepseek-reasoner"
    assert cfg.llm_api_key == "sk-test-deepseek"
    assert build_headers(cfg) == {}


def test_local_budget_validation(client, monkeypatch):
    monkeypatch.setenv("APP_TOKEN", "")
    monkeypatch.setenv("LLM_PROVIDER", "local")
    monkeypatch.setenv("LLAMA_CONTEXT", "4096")
    monkeypatch.setenv("LLM_MAX_OUTPUT_TOKENS", "1024")
    monkeypatch.setenv("LLM_MAX_PROMPT_TOKENS", "0")
    r = client.put(
        "/api/settings",
        json={"settings": {"LLM_PROVIDER": "local", "LLM_MAX_PROMPT_TOKENS": "10000"}},
    )
    assert r.status_code == 400
    r = client.put(
        "/api/settings",
        json={"settings": {"LLM_PROVIDER": "local", "LLM_MAX_PROMPT_TOKENS": "0"}},
    )
    assert r.status_code == 200
