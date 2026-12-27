"""Конфигурация AI-слоя (Неделя 3).

Все параметры переопределяются переменными окружения.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class AiConfig:
    """Настройки LLM-клиента, агента и воркера."""

    # --- локальная LLM: OpenAI-совместимый API llama-server (п.8 решения) ---
    llm_base_url: str = os.environ.get("LLM_BASE_URL", "http://127.0.0.1:8080/v1")
    llm_model: str = os.environ.get("LLM_MODEL", "qwen2.5-3b-instruct")
    llm_api_key: str = os.environ.get("LLM_API_KEY", "sk-no-key-required")
    llm_timeout: float = float(os.environ.get("LLM_TIMEOUT", "120"))
    llm_temperature: float = float(os.environ.get("LLM_TEMPERATURE", "0.1"))

    # --- агентный цикл (п.7 решения) ---
    max_steps: int = int(os.environ.get("LLM_MAX_STEPS", "6"))

    # --- защита от зависания LLM: circuit breaker (п.3/п.8) ---
    circuit_threshold: int = int(os.environ.get("LLM_CIRCUIT_THRESHOLD", "3"))
    circuit_cooldown: float = float(os.environ.get("LLM_CIRCUIT_COOLDOWN", "30"))

    # --- воркер ---
    poll_interval: float = float(os.environ.get("LLM_POLL_INTERVAL", "2"))

    # --- безопасность: ИИ только рекомендует (п.3), restart_service выключен ---
    allow_restart: bool = _flag("ALLOW_RESTART", "0")

    # --- пути ---
    requests_log: Path = field(
        default_factory=lambda: Path(
            os.environ.get("AI_REQUESTS_LOG", str(ROOT / "data" / "ai_requests.jsonl"))
        )
    )
    logs_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("LOGS_DIR", str(ROOT / "logs")))
    )
