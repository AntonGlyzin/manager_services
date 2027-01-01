"""Конфигурация AI-слоя.

Параметры читаются через ``SettingsStore`` при создании ``AiConfig()``.
Провайдер LLM выбирается настройкой ``LLM_PROVIDER``:

- ``external`` — внешняя модель OpenCode Go (OpenAI-совместимый шлюз,
  ключ из ``LLM_EXTERNAL_API_KEY`` или ``~/.opencode-token``);
- ``deepseek`` — DeepSeek API;
- ``local`` — локальный ``llama-server``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app_config import get_settings_store, read_api_key, read_deepseek_api_key
from app_paths import APP_DIR, resolve_app_path
from settings.env import get_env

ROOT = APP_DIR
settings = get_settings_store()


@dataclass
class AiConfig:
    """Настройки LLM-клиента, агента и воркера."""

    # --- выбор провайдера: external (OpenCode Go), deepseek или local ---
    llm_provider: str = field(
        default_factory=lambda: (settings.get("LLM_PROVIDER", "external") or "external")
        .strip()
        .lower()
    )
    llm_local_base_url: str = field(
        default_factory=lambda: settings.get("LLM_LOCAL_BASE_URL", "http://127.0.0.1:8080/v1")
    )
    llm_local_model: str = field(
        default_factory=lambda: settings.get("LLM_LOCAL_MODEL", "qwen2.5-3b-instruct")
    )
    llm_local_api_key: str = field(
        default_factory=lambda: settings.get("LLM_LOCAL_API_KEY", "sk-no-key-required")
    )
    llm_external_base_url: str = field(
        default_factory=lambda: settings.get(
            "LLM_EXTERNAL_BASE_URL", "https://opencode.ai/inference/openai/v1"
        )
    )
    llm_external_model: str = field(
        default_factory=lambda: settings.get(
            "LLM_EXTERNAL_MODEL", "opencode-go/deepseek-v4.1-flash"
        )
    )
    llm_deepseek_base_url: str = field(
        default_factory=lambda: settings.get(
            "LLM_DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"
        )
    )
    llm_deepseek_model: str = field(
        default_factory=lambda: settings.get("LLM_DEEPSEEK_MODEL", "deepseek-chat")
    )
    llm_deepseek_api_key: str = field(
        default_factory=lambda: read_deepseek_api_key()
    )

    # --- общие параметры LLM ---
    llm_timeout: float = field(
        default_factory=lambda: settings.get_float("LLM_TIMEOUT", 120)
    )
    llm_connect_timeout: float = field(
        default_factory=lambda: settings.get_float("LLM_CONNECT_TIMEOUT", 5)
    )
    llm_temperature: float = field(
        default_factory=lambda: settings.get_float("LLM_TEMPERATURE", 0.1)
    )
    llm_max_retries: int = field(
        default_factory=lambda: settings.get_int("LLM_MAX_RETRIES", 2)
    )
    llm_max_output_tokens: int = field(
        default_factory=lambda: settings.get_int("LLM_MAX_OUTPUT_TOKENS", 1024)
    )
    llm_max_prompt_tokens: int = field(
        default_factory=lambda: settings.get_int("LLM_MAX_PROMPT_TOKENS", 0)
    )
    llama_context: int = field(
        default_factory=lambda: settings.get_int("LLAMA_CONTEXT", 4096)
    )
    llm_total_timeout: float = field(
        default_factory=lambda: settings.get_float("LLM_TOTAL_TIMEOUT", 600)
    )
    tool_call_timeout: float = field(
        default_factory=lambda: settings.get_float("TOOL_CALL_TIMEOUT", 60)
    )

    # --- агентный цикл ---
    max_steps: int = field(
        default_factory=lambda: settings.get_int("LLM_MAX_STEPS", 6)
    )

    # --- защита от зависания LLM: circuit breaker ---
    circuit_threshold: int = field(
        default_factory=lambda: settings.get_int("LLM_CIRCUIT_THRESHOLD", 3)
    )
    circuit_cooldown: float = field(
        default_factory=lambda: settings.get_float("LLM_CIRCUIT_COOLDOWN", 30)
    )

    # --- воркер: очередь с lease/retry ---
    poll_interval: float = field(
        default_factory=lambda: settings.get_float("LLM_POLL_INTERVAL", 2)
    )
    lease_seconds: int = field(
        default_factory=lambda: settings.get_int("LLM_LEASE_SECONDS", 300)
    )
    max_attempts: int = field(
        default_factory=lambda: settings.get_int("LLM_MAX_ATTEMPTS", 3)
    )
    retry_backoff_seconds: float = field(
        default_factory=lambda: settings.get_float("LLM_RETRY_BACKOFF", 10)
    )

    # --- безопасность: ИИ только рекомендует, restart_service выключен ---
    allow_restart: bool = field(
        default_factory=lambda: settings.get_bool("ALLOW_RESTART", False)
    )
    allow_restart_services: str = field(
        default_factory=lambda: settings.get("ALLOW_RESTART_SERVICES", "")
    )
    auto_reindex_after_incident: bool = field(
        default_factory=lambda: settings.get_bool("AUTO_REINDEX_AFTER_INCIDENT", False)
    )
    knowledge_debounce_seconds: float = field(
        default_factory=lambda: settings.get_float(
            "INCIDENT_KNOWLEDGE_DEBOUNCE_SECONDS", 120
        )
    )

    # --- пути ---
    requests_log: Path = field(
        default_factory=lambda: resolve_app_path(
            settings.get("AI_REQUESTS_LOG", ""), ROOT / "data" / "ai_requests.jsonl"
        )
    )
    requests_log_max_bytes: int = field(
        default_factory=lambda: settings.get_int("AI_REQUESTS_LOG_MAX_BYTES", 5242880)
    )
    logs_dir: Path = field(
        default_factory=lambda: resolve_app_path(
            settings.get("LOGS_DIR", ""), ROOT / "logs"
        )
    )

    # --- вычисляемые параметры активного провайдера ---
    llm_base_url: str = field(init=False, default="")
    llm_model: str = field(init=False, default="")
    llm_api_key: str = field(init=False, default="")

    def _effective_prompt_budget(self) -> int:
        """Бюджет контекста: явный или авто из LLAMA_CONTEXT для local."""
        configured = max(0, int(self.llm_max_prompt_tokens or 0))
        if configured > 0:
            return configured
        if self.llm_provider == "local":
            # оставляем запас на ответ и системную разметку
            return max(512, int(self.llama_context) - int(self.llm_max_output_tokens) - 512)
        return 12000

    def __post_init__(self) -> None:
        if self.llm_provider == "local":
            self.llm_base_url = self.llm_local_base_url
            self.llm_model = self.llm_local_model
            self.llm_api_key = self.llm_local_api_key
        elif self.llm_provider == "deepseek":
            self.llm_base_url = self.llm_deepseek_base_url
            self.llm_model = self.llm_deepseek_model
            self.llm_api_key = self.llm_deepseek_api_key.strip()
        else:
            self.llm_provider = "external"
            self.llm_base_url = self.llm_external_base_url
            self.llm_model = self.llm_external_model
            self.llm_api_key = read_api_key()
        # В agent.py читается именно llm_max_prompt_tokens — подставляем
        # эффективный бюджет с учётом контекста активного провайдера.
        self.llm_max_prompt_tokens = self._effective_prompt_budget()

    @property
    def is_local(self) -> bool:
        """Активен ли локальный llama-server."""
        return self.llm_provider == "local"
