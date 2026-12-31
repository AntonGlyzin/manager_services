"""Тесты конфигурации провайдеров, бюджета контекста и RAG-заметок."""

from __future__ import annotations

from pathlib import Path

from ai.agent import estimate_messages_tokens, parse_report
from ai.config import AiConfig
from ai.llm import LlmClientError, LlmUnavailable, _CircuitBreaker, build_headers
from rag.incident_notes import append_incident_note


def test_parse_report_and_token_estimate():
    root, rec = parse_report("ROOT CAUSE: db timeout\nRECOMMENDATION: check db")
    assert root == "db timeout" and rec == "check db"
    root2, rec2 = parse_report("just text without sections")
    assert root2 is None and rec2 == "just text without sections"
    assert estimate_messages_tokens([{"role": "user", "content": "x" * 400}]) >= 100


def test_provider_configs_and_budget(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "local")
    monkeypatch.setenv("LLAMA_CONTEXT", "4096")
    monkeypatch.setenv("LLM_MAX_OUTPUT_TOKENS", "1024")
    monkeypatch.setenv("LLM_MAX_PROMPT_TOKENS", "0")
    cfg = AiConfig()
    assert cfg.llm_provider == "local"
    assert cfg.llm_max_prompt_tokens == 4096 - 1024 - 512
    assert build_headers(cfg) == {}

    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("LLM_DEEPSEEK_MODEL", "deepseek-chat")
    monkeypatch.setenv("LLM_DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_MAX_PROMPT_TOKENS", "5000")
    cfg = AiConfig()
    assert cfg.llm_base_url == "https://api.deepseek.com/v1"
    assert cfg.llm_model == "deepseek-chat" and cfg.llm_api_key == "sk-test"
    assert cfg.llm_max_prompt_tokens == 5000
    assert build_headers(cfg) == {}

    monkeypatch.setenv("LLM_PROVIDER", "external")
    monkeypatch.setenv("LLM_MAX_PROMPT_TOKENS", "0")
    monkeypatch.setenv("LLM_EXTERNAL_BASE_URL", "https://opencode.ai/inference/openai/v1")
    cfg = AiConfig()
    assert cfg.llm_provider == "external"
    assert cfg.llm_max_prompt_tokens == 12000
    assert "x-opencode-session" in build_headers(cfg)


def test_circuit_breaker_half_open_and_threadsafe_api():
    breaker = _CircuitBreaker(threshold=2, cooldown=0.05)
    breaker.check()
    breaker.failure()
    breaker.check()  # ещё закрыт
    breaker.failure()
    try:
        breaker.check()
        raise AssertionError("breaker должен быть открыт")
    except LlmUnavailable:
        pass
    import time

    time.sleep(0.06)
    breaker.check()  # half-open пропускает пробу
    breaker.success()
    assert breaker.snapshot()["state"] == "closed"
    assert issubclass(LlmClientError, RuntimeError)


def test_incident_note_sanitized_and_deduplicated(tmp_path: Path):
    kdir = tmp_path / "knowledge"
    args = dict(
        service_name="sAuth",
        incident_id=7,
        summary="line1\n## injected\nline2",
        root_cause="cause " + "x" * 3000,
        recommendation="rec\n\n## second fake",
        knowledge_dir=kdir,
    )
    path = append_incident_note(**args)
    append_incident_note(**args)
    text = path.read_text(encoding="utf-8")
    assert text.count("## INC-7") == 1
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert headings == ["## INC-7 sAuth"]
    assert "Cause" not in text or "untrusted" in text.lower()
    # длина root cause ограничена
    root_line = [line for line in text.splitlines() if line.startswith("- Root cause:")][0]
    assert len(root_line) < 2100
    assert "Origin: auto-generated" in text
