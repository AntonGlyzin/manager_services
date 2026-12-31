"""Общие фикстуры тестов: изолированная временная БД/знания/окружение."""

from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path

import pytest

# Важно: переменные окружения выставляются ДО импорта app_config/веб-приложения,
# чтобы тесты не трогали рабочие data/app.db и .env проекта.
_TMP = Path(tempfile.mkdtemp(prefix="ms_tests_"))
os.environ.update(
    {
        "DB_PATH": str(_TMP / "app.db"),
        "RAG_KNOWLEDGE_DIR": str(_TMP / "knowledge"),
        "RAG_INDEX_DIR": str(_TMP / "index"),
        "AUTOSTART_WORKER": "0",
        "AUTOSTART_LLM": "0",
        "APP_ENV": "test",
        "APP_TOKEN": "",
        "LLM_PROVIDER": "external",
        "LLM_MAX_ATTEMPTS": "3",
        "LLM_MAX_PROMPT_TOKENS": "0",
        "LLM_MAX_OUTPUT_TOKENS": "1024",
        "LLAMA_CONTEXT": "4096",
        "AUTO_REINDEX_AFTER_INCIDENT": "0",
        "ALLOW_RESTART": "0",
    }
)

import app_config  # noqa: E402
import audit_log  # noqa: E402

app_config.ENV_PATH = _TMP / ".env"
audit_log.AUDIT_PATH = _TMP / "audit.jsonl"


def unique_name(prefix: str = "svc") -> str:
    """Уникальное валидное имя сервиса для теста."""
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


@pytest.fixture(autouse=True)
def _env_guard():
    """Восстановить изменённые тестом env-переменные и временный .env."""
    keys = [
        "APP_TOKEN",
        "LLM_PROVIDER",
        "AUTO_REINDEX_AFTER_INCIDENT",
        "LLM_DEEPSEEK_MODEL",
        "LLM_DEEPSEEK_API_KEY",
        "LLM_DEEPSEEK_BASE_URL",
        "LLM_EXTERNAL_MODEL",
        "LLM_EXTERNAL_BASE_URL",
        "LLM_MAX_ATTEMPTS",
        "LLM_MAX_PROMPT_TOKENS",
        "LLM_MAX_OUTPUT_TOKENS",
        "LLAMA_CONTEXT",
        "LLM_MAX_RETRIES",
        "ALLOW_RESTART",
        "APP_TESTING",
        "APP_ENV",
    ]
    saved = {key: os.environ.get(key) for key in keys}
    try:
        app_config.ENV_PATH.unlink()
    except FileNotFoundError:
        pass
    yield
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        app_config.ENV_PATH.unlink()
    except FileNotFoundError:
        pass


@pytest.fixture(scope="session")
def client():
    """TestClient с общим приложением; воркер/LLM не запускаем."""
    from fastapi.testclient import TestClient

    from web.app import app, get_process_manager

    manager = get_process_manager()
    manager.restart_ai_worker = lambda: {
        "ok": True,
        "status": "online",
        "method": "test",
    }
    with TestClient(app) as test_client:
        yield test_client
