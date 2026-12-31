"""Тесты прикладного сервиса настроек (валидация и побочные эффекты)."""

from __future__ import annotations

from pathlib import Path

import pytest

from application.settings_service import SettingsService
from settings.schema import DEFAULTS, SettingsValidationError
from settings.store import SettingsStore


class FakeProcessManager:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def refresh_llm_process(self):
        self.calls.append("refresh_llm_process")

    def restart_ai_worker(self):
        self.calls.append("restart_ai_worker")
        return {"ok": True, "status": "online", "method": "test"}


class FakeJobManager:
    def __init__(self) -> None:
        self.submitted: list[tuple] = []

    def submit(self, kind, title, func, *, lock_key=None):
        self.submitted.append((kind, title, lock_key))
        return {"id": "job-1", "kind": kind, "lock_key": lock_key, "status": "queued"}


def _service(tmp_path: Path, environ: dict[str, str] | None = None):
    env = {} if environ is None else environ
    store = SettingsStore(lambda: tmp_path / ".env", defaults=DEFAULTS, environ=env)
    pm = FakeProcessManager()
    jobs = FakeJobManager()
    events: list[tuple] = []
    invalidated: list[bool] = []

    service = SettingsService(
        store=store,
        process_manager=pm,
        job_manager=jobs,
        audit=lambda action, /, **fields: events.append((action, fields)),
        invalidate_rag=lambda: invalidated.append(True),
        read_api_key_fn=lambda: store.get("LLM_EXTERNAL_API_KEY").strip(),
        read_deepseek_api_key_fn=lambda: store.get("LLM_DEEPSEEK_API_KEY").strip(),
        saved_models_fn=lambda: ["m1"],
    )
    return service, store, pm, jobs, events, invalidated


def test_payload_hides_secrets_and_reports_auth(tmp_path: Path):
    service, store, *_ = _service(tmp_path)
    store.save({"APP_TOKEN": "tok", "LLM_EXTERNAL_API_KEY": "sk-secret"})
    payload = service.payload()
    flat = payload["settings"]
    assert "APP_TOKEN" not in flat
    assert "LLM_EXTERNAL_API_KEY" not in flat
    assert "LLM_MODELS" not in flat
    assert payload["auth_enabled"] is True
    assert payload["llm_api_key_set"] is True
    assert payload["llm_api_key_source"] == "env"
    assert payload["llm_models"] == ["m1"]
    assert service.auth_token == "tok"
    assert "sk-secret" not in str(payload)


def test_groups_generated_from_schema(tmp_path: Path):
    service, *_ = _service(tmp_path)
    groups = service.groups()
    titles = [g["title"] for g in groups]
    assert "LLM — провайдер" in titles
    assert "Агент и воркер" in titles
    keys = {f["key"] for g in groups for f in g["fields"]}
    assert "LLM_MAX_STEPS" in keys
    assert "RAG_EMBED_MODEL" in keys
    assert "APP_TOKEN" not in keys


async def test_update_applies_settings_restarts_and_audits(tmp_path: Path):
    service, store, pm, jobs, events, invalidated = _service(tmp_path)
    result = await service.update(
        settings={"LLM_MAX_RETRIES": "1", "LLM_MAX_STEPS": "5"},
    )
    assert result["changed"] == ["LLM_MAX_RETRIES", "LLM_MAX_STEPS"]
    assert store.get("LLM_MAX_STEPS") == "5"
    assert invalidated == [True]
    assert pm.calls == ["refresh_llm_process", "restart_ai_worker"]
    assert result["restart_worker"]["ok"] is True
    assert result["reindex_job"] is None
    assert events[-1][0] == "settings.update"
    assert events[-1][1]["changed"] == ["LLM_MAX_RETRIES", "LLM_MAX_STEPS"]
    assert events[-1][1]["restart_ok"] is True


async def test_update_submits_reindex_on_index_affecting_change(tmp_path: Path):
    service, store, pm, jobs, events, invalidated = _service(tmp_path)
    result = await service.update(settings={"RAG_CHUNK_SIZE": "500"})
    assert result["changed"] == ["RAG_CHUNK_SIZE"]
    assert result["reindex_job"]["id"] == "job-1"
    assert jobs.submitted and jobs.submitted[0][0] == "rag_index"
    assert events[-1][1]["reindex_job_id"] == "job-1"


async def test_update_api_keys_and_models(tmp_path: Path):
    service, store, pm, jobs, events, invalidated = _service(tmp_path)
    result = await service.update(
        settings={"LLM_PROVIDER": "deepseek"},
        llm_models=["m1", "m1", " m2 ", ""],
        llm_deepseek_api_key="  sk-ds  ",
    )
    assert result["changed"] == ["LLM_PROVIDER", "LLM_MODELS", "LLM_DEEPSEEK_API_KEY"]
    assert store.get("LLM_MODELS") == '["m1", "m2"]'
    assert store.get("LLM_DEEPSEEK_API_KEY") == "sk-ds"
    assert result["settings"]["llm_deepseek_api_key_set"] is True
    assert events[-1][1]["api_key"] == "deepseek:set"
    assert events[-1][1]["llm_models_changed"] is True

    result = await service.update(settings={}, clear_deepseek_api_key=True)
    assert store.get("LLM_DEEPSEEK_API_KEY") == ""
    assert result["changed"] == ["LLM_DEEPSEEK_API_KEY"]
    assert events[-1][1]["api_key"] == "deepseek:clear"

    # Telegram-токен: секрет, не отдаётся в payload, меняется отдельным полем
    result = await service.update(settings={}, telegram_bot_token="123:secret-token")
    assert store.get("TELEGRAM_BOT_TOKEN") == "123:secret-token"
    assert result["changed"] == ["TELEGRAM_BOT_TOKEN"]
    assert result["settings"]["telegram_bot_token_set"] is True
    assert "123:secret-token" not in str(result["settings"])
    assert events[-1][1]["api_key"] == "telegram:set"
    result = await service.update(settings={}, clear_telegram_bot_token=True)
    assert store.get("TELEGRAM_BOT_TOKEN") == ""
    assert result["changed"] == ["TELEGRAM_BOT_TOKEN"]
    assert events[-1][1]["api_key"] == "telegram:clear"


async def test_update_validation_errors_do_not_save(tmp_path: Path):
    service, store, pm, jobs, events, invalidated = _service(tmp_path)
    with pytest.raises(SettingsValidationError, match="меняется только вручную"):
        await service.update(settings={"APP_TOKEN": "hacked"})
    with pytest.raises(SettingsValidationError, match="нужно целое число"):
        await service.update(settings={"LLM_MAX_STEPS": "many"})
    with pytest.raises(SettingsValidationError, match="должен быть меньше"):
        await service.update(
            settings={
                "LLM_PROVIDER": "local",
                "LLAMA_CONTEXT": "4096",
                "LLM_MAX_OUTPUT_TOKENS": "4096",
            }
        )
    assert store.get("LLM_MAX_STEPS") == "6"
    assert pm.calls == []
    assert events == []
    assert invalidated == []
