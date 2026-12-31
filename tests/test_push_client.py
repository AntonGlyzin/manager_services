"""Тесты ManagerClient / push-heartbeat / приёма логов / путей."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

from app_paths import APP_DIR, resolve_app_path
from manager_client import ManagerClient, process_memory_mb
from settings.schema import DEFAULTS
from settings.store import SettingsStore


def test_manager_client_heartbeat_and_logs_with_fake_transport():
    calls: list[tuple[str, dict, dict]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        return True, "ok"

    client = ManagerClient(
        "svc_push",
        "http://127.0.0.1:8000/",
        "secret-token",
        transport=transport,
    )
    assert client.send_heartbeat({"queue": 4}) is True
    url, payload, headers = calls[-1]
    assert url == "http://127.0.0.1:8000/api/heartbeat"
    assert payload["service_name"] == "svc_push"
    assert isinstance(payload["threads"], int) and payload["threads"] >= 1
    assert "memory_mb" in payload and payload["queue"] == 4
    assert headers["X-API-Token"] == "secret-token"

    assert client.send_log("error", "boom", stream="stderr") is True
    url, payload, _ = calls[-1]
    assert url == "http://127.0.0.1:8000/api/services/svc_push/logs"
    assert payload["level"] == "ERROR" and payload["stream"] == "stderr"
    assert payload["msg"] == "boom"


def test_manager_client_from_env_and_stderr_redirect(monkeypatch):
    calls: list[tuple[str, dict, dict]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        return True, "ok"

    monkeypatch.setenv("SERVICE_NAME", "svc_env")
    monkeypatch.setenv("MANAGER_URL", "http://127.0.0.1:9999")
    monkeypatch.setenv("APP_TOKEN", "tok")
    client = ManagerClient.from_env(transport=transport)
    assert client.service_name == "svc_env"
    assert client.manager_url == "http://127.0.0.1:9999"
    assert client.token == "tok"
    assert client.send_heartbeat() is True
    assert calls[-1][0].startswith("http://127.0.0.1:9999/api/heartbeat")

    old_stderr = sys.stderr
    buf = io.StringIO()
    sys.stderr = buf
    try:
        client.redirect_stderr(tee=True)
        print("ERROR something failed", file=sys.stderr)
        sys.stderr.flush()
        client.stop(restore_stderr=True)
        assert sys.stderr is buf
    finally:
        sys.stderr = old_stderr
    assert "something failed" in buf.getvalue()
    log_calls = [c for c in calls if c[0].endswith("/logs")]
    assert log_calls and log_calls[-1][1]["level"] == "ERROR"
    assert "something failed" in log_calls[-1][1]["msg"]


def test_process_memory_mb():
    value = process_memory_mb()
    assert isinstance(value, float) and value >= 0.0


def test_relative_paths_and_rag_config_fallback(monkeypatch, tmp_path):
    assert resolve_app_path("knowledge") == APP_DIR / "knowledge"
    assert resolve_app_path(str(tmp_path / "abs")) == tmp_path / "abs"

    # Относительный путь из настроек разрешается от APP_DIR
    monkeypatch.setenv("RAG_KNOWLEDGE_DIR", "knowledge")
    from rag.config import RagConfig

    assert RagConfig().knowledge_dir == APP_DIR / "knowledge"


def test_deepseek_api_key_from_token_file(monkeypatch, tmp_path):
    import app_config

    token_file = tmp_path / ".deepseek-token"
    token_file.write_text("  sk-ds-file  \n", encoding="utf-8")
    monkeypatch.setenv("LLM_DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setattr(app_config, "DEEPSEEK_TOKEN_PATH", token_file)
    assert app_config.read_deepseek_api_key() == "sk-ds-file"

    monkeypatch.setenv("LLM_DEEPSEEK_API_KEY", "sk-env")
    assert app_config.read_deepseek_api_key() == "sk-env"
