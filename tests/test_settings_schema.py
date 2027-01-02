"""Тесты единой схемы настроек и хранилища .env."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from settings.schema import (
    BOOL_KEYS,
    DEFAULTS,
    FLOAT_KEYS,
    GROUPS,
    HIDDEN_FROM_PAYLOAD_KEYS,
    INDEX_AFFECTING_KEYS,
    INT_KEYS,
    PROTECTED_SETTING_KEYS,
    SETTINGS,
    SKIP_SETTING_KEYS,
    SettingsValidationError,
    build_settings_groups,
    coerce_setting_value,
    normalize_updates,
    validate_context_budget,
)
from settings.store import SettingsStore


def test_schema_covers_all_settings_and_derived_sets():
    assert list(DEFAULTS) == [
        "LLM_PROVIDER",
        "LLM_EXTERNAL_BASE_URL",
        "LLM_EXTERNAL_MODEL",
        "LLM_EXTERNAL_API_KEY",
        "LLM_MODELS",
        "LLM_DEEPSEEK_BASE_URL",
        "LLM_DEEPSEEK_MODEL",
        "LLM_DEEPSEEK_API_KEY",
        "LLM_LOCAL_BASE_URL",
        "LLM_LOCAL_MODEL",
        "LLM_LOCAL_API_KEY",
        "AI_REQUESTS_LOG_MAX_BYTES",
        "LLAMA_SERVER_BIN",
        "LLAMA_MODEL_PATH",
        "LLAMA_PORT",
        "LLAMA_GPU_LAYERS",
        "LLAMA_CONTEXT",
        "LLM_TIMEOUT",
        "LLM_CONNECT_TIMEOUT",
        "LLM_TEMPERATURE",
        "LLM_MAX_STEPS",
        "LLM_MAX_RETRIES",
        "LLM_MAX_OUTPUT_TOKENS",
        "LLM_MAX_PROMPT_TOKENS",
        "LLM_TOTAL_TIMEOUT",
        "TOOL_CALL_TIMEOUT",
        "LLM_CIRCUIT_THRESHOLD",
        "LLM_CIRCUIT_COOLDOWN",
        "LLM_POLL_INTERVAL",
        "LLM_LEASE_SECONDS",
        "LLM_MAX_ATTEMPTS",
        "LLM_RETRY_BACKOFF",
        "ALLOW_RESTART",
        "ALLOW_RESTART_SERVICES",
        "AUTO_REINDEX_AFTER_INCIDENT",
        "INCIDENT_KNOWLEDGE_DEBOUNCE_SECONDS",
        "AUTOSTART_WORKER",
        "AUTOSTART_LLM",
        "AGENT_TOOL_LANGUAGE",
        "AGENT_SYSTEM_PROMPT",
        "AGENT_INCIDENT_PROMPT",
        "AUTO_INCIDENT_ENABLED",
        "AUTO_INCIDENT_COOLDOWN",
        "SERVICE_HEALTH_INTERVAL",
        "SERVICE_HEALTH_TIMEOUT",
        "SERVICE_HEALTH_FAILURES",
        "SERVICE_HEARTBEAT_TTL",
        "SERVICE_CONTROL_GRACE",
        "PID_LAUNCH_LOG_MODE",
        "PID_STDIO_LOG_MAX_BYTES",
        "PID_STDIO_LOG_BACKUP_COUNT",
        "PUSH_LOG_MIN_LEVEL",
        "LOG_INCIDENT_ENABLED",
        "LOG_INCIDENT_WINDOW_SECONDS",
        "MANAGER_LOG_MAX_BYTES",
        "MANAGER_LOG_BACKUP_COUNT",
        "TELEGRAM_ENABLED",
        "TELEGRAM_CHAT_ID",
        "TELEGRAM_PARSE_MODE",
        "TELEGRAM_TEMPLATE_INCIDENT_CREATED",
        "TELEGRAM_TEMPLATE_INCIDENT_DONE",
        "TELEGRAM_TEMPLATE_INCIDENT_FAILED",
        "TELEGRAM_TEMPLATE_SERVICE_STATUS",
        "TELEGRAM_BOT_TOKEN",
        "APP_TOKEN",
        "APP_ALLOWED_HOSTS",
        "RAG_KNOWLEDGE_DIR",
        "RAG_INDEX_DIR",
        "RAG_CHUNK_SIZE",
        "RAG_CHUNK_OVERLAP",
        "RAG_EMBED_MODEL",
        "RAG_RERANK_MODEL",
        "RAG_DEVICE",
        "RAG_CPU_THREADS",
        "RAG_BM25_TOPK",
        "RAG_VECTOR_TOPK",
        "RAG_RERANK_CANDIDATES",
        "RAG_FINAL_TOPK",
        "RAG_RRF_K",
    ]
    assert INT_KEYS == {
        "RAG_CHUNK_SIZE", "RAG_CHUNK_OVERLAP", "RAG_BM25_TOPK", "RAG_VECTOR_TOPK",
        "RAG_RERANK_CANDIDATES", "RAG_FINAL_TOPK", "RAG_RRF_K", "LLM_MAX_STEPS",
        "LLM_CIRCUIT_THRESHOLD", "LLAMA_PORT", "LLAMA_GPU_LAYERS", "LLAMA_CONTEXT",
        "LLM_MAX_RETRIES", "LLM_MAX_OUTPUT_TOKENS", "LLM_MAX_PROMPT_TOKENS",
        "LLM_LEASE_SECONDS", "LLM_MAX_ATTEMPTS", "AI_REQUESTS_LOG_MAX_BYTES",
        "SERVICE_HEALTH_FAILURES", "MANAGER_LOG_MAX_BYTES", "MANAGER_LOG_BACKUP_COUNT",
        "PID_STDIO_LOG_MAX_BYTES", "PID_STDIO_LOG_BACKUP_COUNT", "RAG_CPU_THREADS",
    }
    assert FLOAT_KEYS == {
        "LLM_TIMEOUT", "LLM_TEMPERATURE", "LLM_CIRCUIT_COOLDOWN", "LLM_POLL_INTERVAL",
        "LLM_CONNECT_TIMEOUT", "LLM_TOTAL_TIMEOUT", "TOOL_CALL_TIMEOUT",
        "LLM_RETRY_BACKOFF",
        "INCIDENT_KNOWLEDGE_DEBOUNCE_SECONDS", "AUTO_INCIDENT_COOLDOWN",
        "SERVICE_HEALTH_INTERVAL", "SERVICE_HEALTH_TIMEOUT", "SERVICE_HEARTBEAT_TTL",
        "SERVICE_CONTROL_GRACE", "LOG_INCIDENT_WINDOW_SECONDS",
    }
    assert BOOL_KEYS == {
        "ALLOW_RESTART", "AUTOSTART_WORKER", "AUTOSTART_LLM",
        "AUTO_REINDEX_AFTER_INCIDENT", "AUTO_INCIDENT_ENABLED", "TELEGRAM_ENABLED",
        "LOG_INCIDENT_ENABLED",
    }
    assert PROTECTED_SETTING_KEYS == {
        "LLM_EXTERNAL_BASE_URL", "LLM_DEEPSEEK_BASE_URL",
        "APP_TOKEN", "APP_ALLOWED_HOSTS",
    }
    assert SKIP_SETTING_KEYS == {
        "LLM_EXTERNAL_API_KEY", "LLM_DEEPSEEK_API_KEY", "LLM_MODELS",
        "TELEGRAM_BOT_TOKEN",
    }
    assert HIDDEN_FROM_PAYLOAD_KEYS == {
        "LLM_EXTERNAL_API_KEY", "LLM_DEEPSEEK_API_KEY", "LLM_MODELS", "APP_TOKEN",
        "TELEGRAM_BOT_TOKEN",
    }
    assert INDEX_AFFECTING_KEYS == (
        "RAG_EMBED_MODEL",
        "RAG_CHUNK_SIZE",
        "RAG_CHUNK_OVERLAP",
        "RAG_KNOWLEDGE_DIR",
        "RAG_INDEX_DIR",
    )
    assert SETTINGS["RAG_KNOWLEDGE_DIR"].default == "knowledge"
    assert SETTINGS["RAG_INDEX_DIR"].default == "data/index"
    # Никаких абсолютных/пользовательских путей в дефолтах (чужой репозиторий на диске)
    assert SETTINGS["LLAMA_SERVER_BIN"].default == "tools/llama.cpp/llama-server.exe"
    assert (
        SETTINGS["LLAMA_MODEL_PATH"].default
        == "models/qwen2.5-3b-instruct-q4_k_m.gguf"
    )
    for key in ("LLAMA_SERVER_BIN", "LLAMA_MODEL_PATH"):
        default = SETTINGS[key].default
        assert "ai-engineering" not in default
        assert "C:\\Users\\" not in default and ":\\" not in default
    assert DEFAULTS["LLM_PROVIDER"] == "external"
    assert DEFAULTS["LLM_MODELS"] == json.dumps(
        ["opencode-go/deepseek-v4.1-flash"], ensure_ascii=False
    )
    assert "{tools}" in DEFAULTS["AGENT_SYSTEM_PROMPT"]
    assert "{id}" in DEFAULTS["AGENT_INCIDENT_PROMPT"]
    assert "{incident_id}" in DEFAULTS["TELEGRAM_TEMPLATE_INCIDENT_CREATED"]


def test_generated_ui_groups_keep_contract():
    values = {key: spec.default for key, spec in SETTINGS.items()}
    groups = build_settings_groups(lambda key: values.get(key, ""))
    assert [g["title"] for g in groups] == [
        "LLM — провайдер",
        "OpenCode Go",
        "DeepSeek API",
        "Локальная LLM (llama-server)",
        "Агент и воркер",
        "Мониторинг и инциденты",
        "Telegram",
        "RAG — корпус и чанкинг",
        "RAG — модели и поиск",
    ]
    by_title = {g["title"]: g for g in groups}
    assert "provider" not in by_title["LLM — провайдер"]
    assert by_title["OpenCode Go"]["provider"] == "external"
    assert by_title["DeepSeek API"]["provider"] == "deepseek"
    assert by_title["Локальная LLM (llama-server)"]["provider"] == "local"
    assert [f["key"] for f in by_title["Агент и воркер"]["fields"]] == [
        "LLM_TIMEOUT", "LLM_CONNECT_TIMEOUT", "LLM_TEMPERATURE", "LLM_MAX_STEPS",
        "LLM_MAX_RETRIES", "LLM_MAX_OUTPUT_TOKENS", "LLM_MAX_PROMPT_TOKENS",
        "LLM_TOTAL_TIMEOUT", "TOOL_CALL_TIMEOUT", "LLM_CIRCUIT_THRESHOLD",
        "LLM_CIRCUIT_COOLDOWN", "LLM_POLL_INTERVAL", "LLM_LEASE_SECONDS", "LLM_MAX_ATTEMPTS",
        "LLM_RETRY_BACKOFF", "ALLOW_RESTART", "ALLOW_RESTART_SERVICES",
        "AUTO_REINDEX_AFTER_INCIDENT", "INCIDENT_KNOWLEDGE_DEBOUNCE_SECONDS",
        "AUTOSTART_WORKER", "AUTOSTART_LLM",
        "AGENT_TOOL_LANGUAGE", "AGENT_SYSTEM_PROMPT", "AGENT_INCIDENT_PROMPT",
    ]
    provider_field = by_title["LLM — провайдер"]["fields"][0]
    assert provider_field["type"] == "select"
    assert [o["value"] for o in provider_field["options"]] == [
        "external", "deepseek", "local",
    ]
    bool_field = next(
        f for f in by_title["Агент и воркер"]["fields"] if f["key"] == "ALLOW_RESTART"
    )
    assert bool_field["value"] is False
    assert bool_field["type"] == "bool"
    # Секреты, служебные и скрытые поля в форму не попадают.
    shown = {f["key"] for g in groups for f in g["fields"]}
    assert "LLM_EXTERNAL_API_KEY" not in shown
    assert "LLM_MODELS" not in shown
    assert "APP_TOKEN" not in shown
    assert "LLM_EXTERNAL_BASE_URL" not in shown
    assert shown == {key for key, spec in SETTINGS.items() if spec.ui}
    assert {g.title for g in GROUPS} >= {g["title"] for g in groups}


@pytest.mark.parametrize(
    "key,raw,expected",
    [
        ("LLM_MAX_STEPS", "7", "7"),
        ("LLM_MAX_PROMPT_TOKENS", "0", "0"),
        ("RAG_CHUNK_OVERLAP", 0, "0"),
        ("LLM_TIMEOUT", "12.5", "12.5"),
        ("ALLOW_RESTART", "YES", "1"),
        ("ALLOW_RESTART", "false", "0"),
        ("LLM_PROVIDER", " LOCAL ", "local"),
        ("RAG_DEVICE", " cpu ", "cpu"),
        ("PUSH_LOG_MIN_LEVEL", "error", "ERROR"),
        ("PUSH_LOG_MIN_LEVEL", " DEBUG ", "DEBUG"),
        ("AGENT_TOOL_LANGUAGE", " EN ", "en"),
        ("TELEGRAM_PARSE_MODE", "html", "HTML"),
    ],
)
def test_coerce_setting_value_ok(key, raw, expected):
    assert coerce_setting_value(SETTINGS[key], raw) == expected


@pytest.mark.parametrize(
    "key,raw,message",
    [
        ("LLM_MAX_STEPS", "abc", "нужно целое число"),
        ("LLM_MAX_STEPS", "-1", "должно быть >= 0"),
        ("LLM_MAX_STEPS", "0", "должно быть > 0"),
        ("LLM_TIMEOUT", "abc", "нужно число"),
        ("LLM_TIMEOUT", "0", "должно быть > 0"),
        ("LLM_PROVIDER", "openai", "external | deepseek | local"),
    ],
)
def test_coerce_setting_value_errors(key, raw, message):
    with pytest.raises(SettingsValidationError) as exc:
        coerce_setting_value(SETTINGS[key], raw)
    assert key in str(exc.value)
    assert message in str(exc.value)


def test_normalize_updates_handles_protected_and_managed():
    current = {"APP_TOKEN": "secret", "LLM_EXTERNAL_BASE_URL": "https://example.test/v1"}
    get_current = lambda key: current.get(key, DEFAULTS.get(key, ""))  # noqa: E731
    updates = normalize_updates(
        {
            "LLM_MAX_STEPS": "4",
            "LLM_EXTERNAL_API_KEY": "ignored",
            "LLM_MODELS": "[]",
            "UNKNOWN": "x",
            "APP_TOKEN": "secret",
            "LLM_EXTERNAL_BASE_URL": "https://example.test/v1",
        },
        get_current,
    )
    assert updates == {"LLM_MAX_STEPS": "4"}
    with pytest.raises(SettingsValidationError, match="меняется только вручную"):
        normalize_updates({"APP_TOKEN": "other"}, get_current)
    with pytest.raises(SettingsValidationError, match="меняется только вручную"):
        normalize_updates({"LLM_EXTERNAL_BASE_URL": "https://evil.test/v1"}, get_current)


def test_validate_context_budget():
    validate_context_budget("external", 4096, 1024, 99999)
    validate_context_budget("local", 4096, 1024, 0)
    validate_context_budget("local", 4096, 1024, 2816)
    with pytest.raises(SettingsValidationError, match="должен быть меньше"):
        validate_context_budget("local", 4096, 4096, 0)
    with pytest.raises(SettingsValidationError, match="больше доступного окна"):
        validate_context_budget("local", 4096, 1024, 2817)


def test_settings_store_typed_getters(tmp_path: Path):
    store = SettingsStore(
        lambda: tmp_path / ".env",
        defaults={},
        environ={
            "A_INT": " 5 ",
            "A_FLOAT": "1.5",
            "A_BOOL": "yes",
            "BAD": "oops",
            "EMPTY": "",
        },
    )
    assert store.get_int("A_INT", 0) == 5
    assert store.get_int("BAD", 7) == 7
    assert store.get_int("EMPTY", 7) == 7
    assert store.get_int("MISSING", 7) == 7
    assert store.get_float("A_FLOAT", 0.0) == 1.5
    assert store.get_float("BAD", 2.5) == 2.5
    assert store.get_float("EMPTY", 2.5) == 2.5
    assert store.get_bool("A_BOOL", False) is True
    assert store.get_bool("MISSING", True) is True
    assert store.get_bool("MISSING", False) is False


def test_settings_store_ensure_file_creates_defaults(tmp_path: Path):
    env_path = tmp_path / "sub" / ".env"
    environ: dict[str, str] = {}
    store = SettingsStore(lambda: env_path, defaults=DEFAULTS, environ=environ)
    assert store.ensure_file() is True
    assert env_path.exists()
    text = env_path.read_text(encoding="utf-8")
    assert "LLM_PROVIDER=external" in text
    assert "TELEGRAM_ENABLED=0" in text
    assert environ["LLM_PROVIDER"] == "external"
    assert store.ensure_file() is False


def test_settings_store_save_load_and_env_precedence(tmp_path: Path):
    env_path = tmp_path / ".env"
    environ: dict[str, str] = {}
    store = SettingsStore(lambda: env_path, defaults=DEFAULTS, environ=environ)
    assert store.get("LLM_MAX_STEPS") == "6"
    assert store.flag("AUTOSTART_WORKER", "0") is False
    assert store.flag("AUTOSTART_WORKER", "1") is True

    changed = store.save(
        {"LLM_MAX_STEPS": "8", "NEW_KEY": "with space", "LLM_PROVIDER": "local"}
    )
    assert changed == ["LLM_MAX_STEPS", "NEW_KEY", "LLM_PROVIDER"]
    assert environ["LLM_MAX_STEPS"] == "8"
    assert store.get("LLM_MAX_STEPS") == "8"
    assert store.get("NEW_KEY") == "with space"
    text = env_path.read_text(encoding="utf-8")
    assert "NEW_KEY=\"with space\"" in text
    assert text.index("LLM_PROVIDER=") < text.index("NEW_KEY=")

    assert store.save({"LLM_MAX_STEPS": "8"}) == []
    environ["LLM_MAX_STEPS"] = "99"
    loaded: dict[str, str] = {"LLM_MAX_STEPS": "1"}
    store2 = SettingsStore(lambda: env_path, defaults=DEFAULTS, environ=loaded)
    store2.load()
    assert loaded["LLM_MAX_STEPS"] == "1"  # существующие env не перезатираются
    assert loaded["LLM_PROVIDER"] == "local"

    # Чтение .env с кавычками, export и комментариями.
    env_path.write_text(
        "# comment\nexport A=1\nB=\"two words\"\nC='three'\nbad line\n", encoding="utf-8"
    )
    assert store.read() == {"A": "1", "B": "two words", "C": "three"}
