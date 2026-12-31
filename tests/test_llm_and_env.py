"""Тесты модулей LLM (типы, breaker, журнал) и env-хелперов/наблюдаемости."""

from __future__ import annotations

import json
import time
from pathlib import Path

from ai.config import AiConfig
from ai.llm import (
    ChatModel,
    ChatResult,
    CircuitBreaker,
    LlmClient,
    LlmClientError,
    LlmRequestJournal,
    LlmUnavailable,
    _CircuitBreaker,
    _classify_error,
    build_headers,
    cached_llm_status,
    probe_llm,
)
from app_validation import allowed_host_names
from observability import SentryConfig, init_sentry, sentry_enabled
from settings.env import env_truthy, get_env, is_testing_mode


def test_llm_package_exports_and_error_classification():
    assert _CircuitBreaker is CircuitBreaker
    assert issubclass(LlmClientError, RuntimeError)
    assert issubclass(LlmUnavailable, RuntimeError)
    assert LlmClient is not None and ChatModel is not None
    assert callable(probe_llm) and callable(cached_llm_status) and callable(build_headers)

    class Err(Exception):
        def __init__(self, status_code):
            super().__init__("err")
            self.status_code = status_code

    assert _classify_error(Err(500)) == "retryable"
    assert _classify_error(Err(429)) == "retryable"
    assert _classify_error(Err(401)) == "client"
    assert _classify_error(TimeoutError("slow")) == "retryable"

    cfg = AiConfig()
    assert cached_llm_status(cfg) in (None, True, False)


def test_llm_request_journal_redacts_and_rotates(tmp_path: Path):
    cfg = AiConfig()
    cfg.llm_provider = "external"
    cfg.llm_model = "test-model"
    cfg.llm_api_key = "sk-super-secret-key"
    cfg.requests_log = tmp_path / "ai_requests.jsonl"
    cfg.requests_log_max_bytes = 120
    journal = LlmRequestJournal(cfg)
    result = ChatResult("answer", [], 2, 3, 5)
    journal.write(
        [{"role": "user", "content": "key sk-super-secret-key"}],
        result,
        time.monotonic() - 0.01,
        {"incident_id": 7},
        None,
    )
    text = cfg.requests_log.read_text(encoding="utf-8")
    record = json.loads(text.strip().splitlines()[-1])
    assert record["provider"] == "external" and record["model"] == "test-model"
    assert record["meta"] == {"incident_id": 7}
    assert record["response"]["content"] == "answer"
    assert record["tokens"] == {"prompt": 2, "completion": 3, "total": 5}
    assert "sk-super-secret-key" not in text and "***" in text

    # файл уже больше лимита — следующая запись уходит в новый файл, старый ротируется
    journal.write(
        [{"role": "user", "content": "x" * 300}],
        None,
        time.monotonic(),
        None,
        "boom",
    )
    rotated = cfg.requests_log.with_suffix(cfg.requests_log.suffix + ".1")
    assert rotated.exists()
    current = json.loads(cfg.requests_log.read_text(encoding="utf-8").strip())
    assert current["error"] == "boom" and current["response"] is None


def test_settings_env_helpers(monkeypatch):
    monkeypatch.delenv("MS_TEST_ENV", raising=False)
    assert get_env("MS_TEST_ENV", "fallback") == "fallback"
    monkeypatch.setenv("MS_TEST_ENV", "value")
    assert get_env("MS_TEST_ENV", "fallback") == "value"
    monkeypatch.setenv("MS_TEST_FLAG", " YES ")
    assert env_truthy("MS_TEST_FLAG") is True
    monkeypatch.setenv("MS_TEST_FLAG", "0")
    assert env_truthy("MS_TEST_FLAG") is False
    monkeypatch.delenv("MS_TEST_FLAG", raising=False)
    assert env_truthy("MS_TEST_FLAG", True) is True

    monkeypatch.setenv("APP_ENV", "test")
    assert is_testing_mode() is True
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("APP_TESTING", raising=False)
    assert is_testing_mode() is False
    monkeypatch.setenv("APP_TESTING", "true")
    assert is_testing_mode() is True


def test_allowed_host_names_uses_settings_and_test_mode(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.delenv("APP_TESTING", raising=False)
    monkeypatch.setenv("APP_ALLOWED_HOSTS", "Example.COM, .internal")
    hosts = allowed_host_names()
    assert {"127.0.0.1", "localhost", "testserver", "example.com", ".internal"} <= hosts
    monkeypatch.setenv("APP_ENV", "production")
    hosts = allowed_host_names()
    assert "testserver" not in hosts and "example.com" in hosts


def test_sentry_config_from_env(monkeypatch):
    monkeypatch.setenv("SENTRY_DSN", " https://key@sentry.example/1 ")
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "staging")
    monkeypatch.setenv("SENTRY_RELEASE", "manager_services@9.9.9")
    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "0.25")
    cfg = SentryConfig.from_env()
    assert cfg.dsn == "https://key@sentry.example/1"
    assert cfg.environment == "staging"
    assert cfg.release == "manager_services@9.9.9"
    assert cfg.traces_sample_rate == 0.25
    assert cfg.enabled is True
    assert sentry_enabled(cfg) is True

    monkeypatch.setenv("SENTRY_DSN", "")
    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "not-a-number")
    cfg_off = SentryConfig.from_env()
    assert cfg_off.enabled is False
    assert cfg_off.traces_sample_rate == 0.0
    assert sentry_enabled(cfg_off) is False
    assert init_sentry("web", cfg_off) is False
