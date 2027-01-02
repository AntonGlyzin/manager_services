"""Единая схема настроек: единственный источник истины.

Из описания ``SETTINGS`` выводятся:

- значения по умолчанию (``DEFAULTS``) и порядок записи в ``.env``;
- наборы типов ключей для валидации обновлений;
- секретные/защищённые/управляемые отдельно ключи;
- параметры, влияющие на RAG-индекс;
- описание групп и полей для веб-формы ``/settings``.

Чтобы добавить настройку, достаточно описать ``SettingSpec`` в одном месте.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from app_paths import APP_DIR
from domain.errors import ValidationError
from .prompt_defaults import DEFAULT_INCIDENT_PROMPT, DEFAULT_SYSTEM_PROMPT
from .telegram_defaults import (
    DEFAULT_TG_INCIDENT_CREATED,
    DEFAULT_TG_INCIDENT_DONE,
    DEFAULT_TG_INCIDENT_FAILED,
    DEFAULT_TG_SERVICE_STATUS,
)

ROOT = APP_DIR
DEFAULT_EXTERNAL_MODEL = "opencode-go/deepseek-v4.1-flash"


@dataclass(frozen=True)
class SettingsGroup:
    """Группа настроек в интерфейсе (может быть привязана к провайдеру LLM)."""

    id: str
    title: str
    provider: Optional[str] = None


@dataclass(frozen=True)
class SettingSpec:
    """Описание одного параметра настроек."""

    key: str
    type: str  # str | text | int | float | bool | select
    default: str
    group: str
    label: str = ""
    help: str = ""
    options: Tuple[Tuple[str, str], ...] = ()  # (value, label) для select
    ui: bool = True  # показывать в форме /settings
    secret: bool = False  # не отдавать в payload и не менять через общий update
    protected: bool = False  # меняется только вручную в .env
    managed: bool = False  # изменяется отдельными полями (API-ключи, LLM_MODELS)
    allow_zero: bool = False  # для int: 0 допустим
    affects_index: bool = False  # после изменения нужна переиндексация RAG

    def option_values(self) -> Tuple[str, ...]:
        """Допустимые значения ``select``."""
        return tuple(value for value, _label in self.options)

    def options_payload(self) -> List[dict]:
        """Опции для веб-формы."""
        return [{"value": value, "label": label} for value, label in self.options]


GROUPS: Tuple[SettingsGroup, ...] = (
    SettingsGroup("llm_provider", "LLM — провайдер"),
    SettingsGroup("external", "OpenCode Go", provider="external"),
    SettingsGroup("deepseek", "DeepSeek API", provider="deepseek"),
    SettingsGroup("local", "Локальная LLM (llama-server)", provider="local"),
    SettingsGroup("agent", "Агент и воркер"),
    SettingsGroup("monitoring", "Мониторинг и инциденты"),
    SettingsGroup("telegram", "Telegram"),
    SettingsGroup("rag_corpus", "RAG — корпус и чанкинг"),
    SettingsGroup("rag_search", "RAG — модели и поиск"),
    SettingsGroup("security", "Безопасность"),
)

_LLM_PROVIDER_SPEC = SettingSpec(
    key="LLM_PROVIDER",
    type="select",
    default="external",
    group="llm_provider",
    label="Провайдер LLM",
    options=(
        ("external", "OpenCode Go (внешняя)"),
        ("deepseek", "DeepSeek API"),
        ("local", "Локальная (llama-server)"),
    ),
    help=(
        "Поля ниже показываются для выбранного провайдера. При сохранении "
        "AI Worker перезапускается и применяет выбор."
    ),
)

# Порядок описаний совпадает с прежним порядком DEFAULTS / записью в .env.
_SPECS: Tuple[SettingSpec, ...] = (
    # --- LLM: выбор провайдера ---
    _LLM_PROVIDER_SPEC,
    # --- внешняя LLM (OpenCode Go) ---
    SettingSpec(
        key="LLM_EXTERNAL_BASE_URL",
        type="str",
        default="https://opencode.ai/inference/openai/v1",
        group="external",
        label="Base URL",
        ui=False,
        protected=True,
    ),
    SettingSpec(
        key="LLM_EXTERNAL_MODEL",
        type="str",
        default=DEFAULT_EXTERNAL_MODEL,
        group="external",
        label="Модель",
        help=(
            "Например, opencode-go/deepseek-v4.1-flash. Base URL задаётся "
            "только вручную в .env (LLM_EXTERNAL_BASE_URL)"
        ),
    ),
    SettingSpec(
        key="LLM_EXTERNAL_API_KEY",
        type="str",
        default="",
        group="external",
        label="API-ключ OpenCode Go",
        ui=False,
        secret=True,
        managed=True,
    ),
    SettingSpec(
        key="LLM_MODELS",
        type="str",
        default=json.dumps([DEFAULT_EXTERNAL_MODEL], ensure_ascii=False),
        group="external",
        label="Сохранённые модели",
        ui=False,
        managed=True,
    ),
    # --- внешняя LLM: DeepSeek API (OpenAI-совместимый) ---
    SettingSpec(
        key="LLM_DEEPSEEK_BASE_URL",
        type="str",
        default="https://api.deepseek.com/v1",
        group="deepseek",
        label="Base URL",
        ui=False,
        protected=True,
    ),
    SettingSpec(
        key="LLM_DEEPSEEK_MODEL",
        type="str",
        default="deepseek-chat",
        group="deepseek",
        label="Модель",
        help=(
            "Например, deepseek-chat или deepseek-reasoner. Base URL "
            "(https://api.deepseek.com/v1) задаётся в .env (LLM_DEEPSEEK_BASE_URL)"
        ),
    ),
    SettingSpec(
        key="LLM_DEEPSEEK_API_KEY",
        type="str",
        default="",
        group="deepseek",
        label="API-ключ DeepSeek",
        ui=False,
        secret=True,
        managed=True,
    ),
    # --- локальная LLM (llama-server) ---
    SettingSpec(
        key="LLM_LOCAL_BASE_URL",
        type="str",
        default="http://127.0.0.1:8080/v1",
        group="local",
        label="Base URL",
    ),
    SettingSpec(
        key="LLM_LOCAL_MODEL",
        type="str",
        default="qwen2.5-3b-instruct",
        group="local",
        label="Модель локальной LLM",
        ui=False,
    ),
    SettingSpec(
        key="LLM_LOCAL_API_KEY",
        type="str",
        default="sk-no-key-required",
        group="local",
        label="Ключ локальной LLM",
        ui=False,
    ),
    SettingSpec(
        key="AI_REQUESTS_LOG_MAX_BYTES",
        type="int",
        default="5242880",
        group="agent",
        label="Максимальный размер журнала запросов ИИ, байт",
        ui=False,
        allow_zero=True,
    ),
    SettingSpec(
        key="LLAMA_SERVER_BIN",
        type="str",
        default="tools/llama.cpp/llama-server.exe",
        group="local",
        label="Путь к llama-server.exe",
        help="Относительный путь считается от корня приложения (рядом с run.py/exe).",
    ),
    SettingSpec(
        key="LLAMA_MODEL_PATH",
        type="str",
        default="models/qwen2.5-3b-instruct-q4_k_m.gguf",
        group="local",
        label="Путь к .gguf модели",
        help="Относительный путь считается от корня приложения (каталог models/).",
    ),
    SettingSpec(
        key="LLAMA_PORT",
        type="int",
        default="8080",
        group="local",
        label="Порт",
    ),
    SettingSpec(
        key="LLAMA_GPU_LAYERS",
        type="int",
        default="99",
        group="local",
        label="Слоёв на GPU (-ngl)",
    ),
    SettingSpec(
        key="LLAMA_CONTEXT",
        type="int",
        default="4096",
        group="local",
        label="Контекст (-c)",
    ),
    # --- агент / воркер ---
    SettingSpec(
        key="LLM_TIMEOUT",
        type="float",
        default="120",
        group="agent",
        label="Таймаут LLM, с",
    ),
    SettingSpec(
        key="LLM_CONNECT_TIMEOUT",
        type="float",
        default="5",
        group="agent",
        label="Таймаут подключения, с",
    ),
    SettingSpec(
        key="LLM_TEMPERATURE",
        type="float",
        default="0.1",
        group="agent",
        label="Температура",
    ),
    SettingSpec(
        key="LLM_MAX_STEPS",
        type="int",
        default="6",
        group="agent",
        label="Максимум шагов агента",
    ),
    SettingSpec(
        key="LLM_MAX_RETRIES",
        type="int",
        default="2",
        group="agent",
        label="Ретраи временных ошибок LLM",
        allow_zero=True,
    ),
    SettingSpec(
        key="LLM_MAX_OUTPUT_TOKENS",
        type="int",
        default="1024",
        group="agent",
        label="Лимит ответа LLM (max_tokens)",
    ),
    SettingSpec(
        key="LLM_MAX_PROMPT_TOKENS",
        type="int",
        default="0",
        group="agent",
        label="Бюджет контекста, токенов (0 — авто)",
        help=(
            "0 — авто: для локальной LLM = LLAMA_CONTEXT - лимит ответа - 512, "
            "для внешних — 12000"
        ),
        allow_zero=True,
    ),
    SettingSpec(
        key="LLM_TOTAL_TIMEOUT",
        type="float",
        default="600",
        group="agent",
        label="Общий таймаут агента, с",
    ),
    SettingSpec(
        key="TOOL_CALL_TIMEOUT",
        type="float",
        default="60",
        group="agent",
        label="Таймаут вызова инструмента, с",
        help=(
            "Сколько ждать один вызов инструмента агента. По истечении модель "
            "получает ошибку таймаута; внешние инструменты (ai_tools/) "
            "выполняются в отдельном процессе и при таймауте завершаются."
        ),
    ),
    SettingSpec(
        key="LLM_CIRCUIT_THRESHOLD",
        type="int",
        default="3",
        group="agent",
        label="Circuit breaker: порог ошибок",
    ),
    SettingSpec(
        key="LLM_CIRCUIT_COOLDOWN",
        type="float",
        default="30",
        group="agent",
        label="Circuit breaker: пауза, с",
    ),
    SettingSpec(
        key="LLM_POLL_INTERVAL",
        type="float",
        default="2",
        group="agent",
        label="Интервал опроса очереди, с",
    ),
    SettingSpec(
        key="LLM_LEASE_SECONDS",
        type="int",
        default="300",
        group="agent",
        label="Lease инцидента, с",
    ),
    SettingSpec(
        key="LLM_MAX_ATTEMPTS",
        type="int",
        default="3",
        group="agent",
        label="Максимум попыток разбора",
    ),
    SettingSpec(
        key="LLM_RETRY_BACKOFF",
        type="float",
        default="10",
        group="agent",
        label="Пауза перед повтором, с",
    ),
    SettingSpec(
        key="ALLOW_RESTART",
        type="bool",
        default="0",
        group="agent",
        label="Разрешить ИИ перезапуск сервисов",
        help="MVP: ИИ только рекомендует; выключено по умолчанию",
    ),
    SettingSpec(
        key="ALLOW_RESTART_SERVICES",
        type="str",
        default="",
        group="agent",
        label="Allowlist сервисов для restart_service",
        help=(
            "Через запятую; пусто — разрешены все зарегистрированные сервисы "
            "(при ALLOW_RESTART=1)"
        ),
    ),
    SettingSpec(
        key="AUTO_REINDEX_AFTER_INCIDENT",
        type="bool",
        default="0",
        group="agent",
        label="Авто-знания из инцидентов (knowledge/ + переиндексация RAG)",
        help=(
            "По умолчанию выключено: вывод LLM может содержать prompt injection; "
            "включайте осознанно. Индекс пересобирается отложенно (debounce)"
        ),
    ),
    SettingSpec(
        key="INCIDENT_KNOWLEDGE_DEBOUNCE_SECONDS",
        type="float",
        default="120",
        group="agent",
        label="Задержка переиндексации знаний, с",
        help=(
            "Пачка инцидентов коалесcируется в одну пересборку индекса не чаще "
            "раза в N секунд"
        ),
    ),
    SettingSpec(
        key="AUTOSTART_WORKER",
        type="bool",
        default="1",
        group="agent",
        label="Автозапуск AI Worker и Plugin Worker вместе с вебом",
    ),
    SettingSpec(
        key="AUTOSTART_LLM",
        type="bool",
        default="1",
        group="agent",
        label="Автозапуск локальной LLM (если local)",
    ),
    SettingSpec(
        key="AGENT_TOOL_LANGUAGE",
        type="select",
        default="ru",
        group="agent",
        label="Язык описаний инструментов для LLM",
        options=(("ru", "Русский"), ("en", "English")),
        help=(
            "Язык описаний и параметров инструментов в запросе к модели и в "
            "динамическом списке доступных инструментов. Системный промпт "
            "можно переписать на любом языке отдельно."
        ),
    ),
    SettingSpec(
        key="AGENT_SYSTEM_PROMPT",
        type="text",
        default=DEFAULT_SYSTEM_PROMPT,
        group="agent",
        label="Системный промпт агента",
        help=(
            "Можно переписать на другом языке без правки кода. Плейсхолдеры: "
            "{tools} — список доступных инструментов (количество и описания), "
            "{tool_count} — количество. Если {tools} не указан, список "
            "добавляется в конец автоматически. Пустое значение — промпт по "
            "умолчанию."
        ),
    ),
    SettingSpec(
        key="AGENT_INCIDENT_PROMPT",
        type="text",
        default=DEFAULT_INCIDENT_PROMPT,
        group="agent",
        label="Промпт сообщения об инциденте",
        help=(
            "Пользовательское сообщение, которое агент получает вместе с "
            "системным промптом. Плейсхолдеры: {id}, {service}, {summary}, "
            "{created_at}. Можно перевести на другой язык."
        ),
    ),
    # --- мониторинг сервисов и авто-инциденты ---
    SettingSpec(
        key="AUTO_INCIDENT_ENABLED",
        type="bool",
        default="1",
        group="monitoring",
        label="Авто-инциденты при падении/недоступности сервиса",
        help="Создавать pending-инцидент автоматически при падении managed-процесса или неудачном health-check.",
    ),
    SettingSpec(
        key="AUTO_INCIDENT_COOLDOWN",
        type="float",
        default="300",
        group="monitoring",
        label="Пауза между авто-инцидентами по сервису, с",
    ),
    SettingSpec(
        key="SERVICE_HEALTH_INTERVAL",
        type="float",
        default="15",
        group="monitoring",
        label="Интервал health-check внешних сервисов, с",
    ),
    SettingSpec(
        key="SERVICE_HEALTH_TIMEOUT",
        type="float",
        default="3",
        group="monitoring",
        label="Таймаут health-check, с",
    ),
    SettingSpec(
        key="SERVICE_HEALTH_FAILURES",
        type="int",
        default="3",
        group="monitoring",
        label="Неудачных проверок подряд до статуса offline",
    ),
    SettingSpec(
        key="SERVICE_HEARTBEAT_TTL",
        type="float",
        default="60",
        group="monitoring",
        label="TTL heartbeat для push-сервисов, с",
        help="Если сервис не присылает POST /api/services/<name>/heartbeat дольше TTL — он считается offline.",
    ),
    SettingSpec(
        key="SERVICE_CONTROL_GRACE",
        type="float",
        default="120",
        group="monitoring",
        label="Окно тишины после ручного управления push-сервисом, с",
        help=(
            "После start/restart через windows_service/systemd/pm2 health-монитор "
            "не переводит push-сервис в offline и не создаёт инцидент по TTL "
            "heartbeat в течение этого времени. Остановленный вручную сервис "
            "(статус stopped) не считается offline."
        ),
    ),
    SettingSpec(
        key="PID_LAUNCH_LOG_MODE",
        type="select",
        default="push_errors",
        group="monitoring",
        label="Логи локального PID-adopt запуска (push)",
        options=(
            (
                "push_errors",
                "Только ошибки через push (err.log + снимок контекста при инциденте)",
            ),
            (
                "all_jsonl",
                "Все stdout/stderr JSONL через sitecustomize (out.log/err.log)",
            ),
        ),
        help=(
            "Для Python-сервисов, запущенных менеджером через control_type=pid. "
            "push_errors (по умолчанию): manager-client перехватывает stderr, "
            "в logs/<name>.err.log уходят только ERROR/CRITICAL (по ним создаются "
            "инциденты), INFO/WARNING остаются в кольцевом буфере клиента и "
            "приходят снимком при инциденте; сырые потоки — в logs/<name>.stdio.*. "
            "all_jsonl: sitecustomize пишет все stdout/stderr JSONL в out/err.log "
            "(больше диска и CPU при большом объёме логов)."
        ),
    ),
    SettingSpec(
        key="PID_STDIO_LOG_MAX_BYTES",
        type="int",
        default="5242880",
        group="monitoring",
        label="Размер raw stdio-лога PID-запуска, байт (0 — без ротации)",
        help=(
            "Ограничение размера logs/<service>.stdio.out.log и .stdio.err.log "
            "для Python-сервисов, запущенных через control_type=pid в режиме "
            "push_errors: файл ротируется силами sitecustomize (без участия "
            "менеджера), старые копии — .1, .2, ..."
        ),
        allow_zero=True,
    ),
    SettingSpec(
        key="PID_STDIO_LOG_BACKUP_COUNT",
        type="int",
        default="2",
        group="monitoring",
        label="Число архивных копий raw stdio-лога PID-запуска",
        help=(
            "Сколько ротированных копий (.1…N) хранить для "
            "logs/<service>.stdio.out.log/.stdio.err.log; 0 — хранить только "
            "текущий файл (перезаписывается при достижении лимита)."
        ),
        allow_zero=True,
    ),
    SettingSpec(
        key="PUSH_LOG_MIN_LEVEL",
        type="select",
        default="ERROR",
        group="monitoring",
        label="Минимальный уровень логов push-сервисов",
        options=(
            ("DEBUG", "DEBUG (все логи)"),
            ("INFO", "INFO и выше"),
            ("WARNING", "WARNING и выше"),
            ("ERROR", "только ERROR/CRITICAL"),
            ("CRITICAL", "только CRITICAL"),
        ),
        help=(
            "Логи push-сервисов ниже выбранного уровня отбрасываются при приёме "
            "(по умолчанию только ошибки — по ним создаются инциденты). "
            "Managed-сервисы пишут все уровни как раньше."
        ),
    ),
    SettingSpec(
        key="LOG_INCIDENT_ENABLED",
        type="bool",
        default="1",
        group="monitoring",
        label="Авто-инциденты по ошибкам в err.log",
        help="Собирать ERROR/CRITICAL из logs/<service>.err.log за окно и создавать один pending-инцидент.",
    ),
    SettingSpec(
        key="LOG_INCIDENT_WINDOW_SECONDS",
        type="float",
        default="60",
        group="monitoring",
        label="Окно объединения ошибок err.log, с",
    ),
    SettingSpec(
        key="MANAGER_LOG_MAX_BYTES",
        type="int",
        default="10485760",
        group="monitoring",
        label="Ротация logs/manager.log: размер файла, байт (0 — без ротации)",
        allow_zero=True,
    ),
    SettingSpec(
        key="MANAGER_LOG_BACKUP_COUNT",
        type="int",
        default="5",
        group="monitoring",
        label="Ротация logs/manager.log: число архивных файлов (.1…N)",
        allow_zero=True,
    ),
    # --- Telegram-уведомления ---
    SettingSpec(
        key="TELEGRAM_ENABLED",
        type="bool",
        default="0",
        group="telegram",
        label="Отправлять уведомления в Telegram",
        help="Нужны токен бота и chat_id получателя; события: инциденты и сервис down/up.",
    ),
    SettingSpec(
        key="TELEGRAM_CHAT_ID",
        type="str",
        default="",
        group="telegram",
        label="Chat ID получателя",
    ),
    SettingSpec(
        key="TELEGRAM_PARSE_MODE",
        type="select",
        default="plain",
        group="telegram",
        label="Формат сообщений Telegram",
        options=(
            ("plain", "Обычный текст (plain)"),
            ("HTML", "HTML-разметка"),
            ("MarkdownV2", "MarkdownV2"),
        ),
        help=(
            "parse_mode для Telegram Bot API. Для HTML/MarkdownV2 значения "
            "плейсхолдеров в шаблонах экранируются автоматически."
        ),
    ),
    SettingSpec(
        key="TELEGRAM_TEMPLATE_INCIDENT_CREATED",
        type="text",
        default=DEFAULT_TG_INCIDENT_CREATED,
        group="telegram",
        label="Шаблон: инцидент создан",
        help=(
            "Плейсхолдеры: {incident_id}, {service_name}, {summary}. "
            "Можно оформить текст/разметку под свой чат."
        ),
    ),
    SettingSpec(
        key="TELEGRAM_TEMPLATE_INCIDENT_DONE",
        type="text",
        default=DEFAULT_TG_INCIDENT_DONE,
        group="telegram",
        label="Шаблон: инцидент разобран",
        help="Плейсхолдеры: {incident_id}, {service_name}, {icon}, {status}.",
    ),
    SettingSpec(
        key="TELEGRAM_TEMPLATE_INCIDENT_FAILED",
        type="text",
        default=DEFAULT_TG_INCIDENT_FAILED,
        group="telegram",
        label="Шаблон: инцидент не разобран",
        help=(
            "Плейсхолдеры: {incident_id}, {service_name}, {error}, {icon}, "
            "{status}."
        ),
    ),
    SettingSpec(
        key="TELEGRAM_TEMPLATE_SERVICE_STATUS",
        type="text",
        default=DEFAULT_TG_SERVICE_STATUS,
        group="telegram",
        label="Шаблон: смена статуса сервиса",
        help=(
            "Плейсхолдеры: {service_name}, {old_status}, {new_status}, {icon}."
        ),
    ),
    SettingSpec(
        key="TELEGRAM_BOT_TOKEN",
        type="str",
        default="",
        group="telegram",
        label="Токен Telegram-бота",
        ui=False,
        secret=True,
        managed=True,
    ),
    # --- безопасность веб-консоли ---
    SettingSpec(
        key="APP_TOKEN",
        type="str",
        default="",
        group="security",
        label="Токен доступа к веб-консоли",
        ui=False,
        secret=True,
        protected=True,
    ),
    SettingSpec(
        key="APP_ALLOWED_HOSTS",
        type="str",
        default="",
        group="security",
        label="Дополнительные разрешённые Host",
        ui=False,
        protected=True,
    ),
    # --- RAG ---
    SettingSpec(
        key="RAG_KNOWLEDGE_DIR",
        type="str",
        default="knowledge",
        group="rag_corpus",
        label="Каталог знаний (относительно папки приложения)",
        affects_index=True,
    ),
    SettingSpec(
        key="RAG_INDEX_DIR",
        type="str",
        default="data/index",
        group="rag_corpus",
        label="Каталог индекса (относительно папки приложения)",
        affects_index=True,
    ),
    SettingSpec(
        key="RAG_CHUNK_SIZE",
        type="int",
        default="400",
        group="rag_corpus",
        label="Размер чанка, символов",
        affects_index=True,
    ),
    SettingSpec(
        key="RAG_CHUNK_OVERLAP",
        type="int",
        default="80",
        group="rag_corpus",
        label="Перекрытие, символов",
        allow_zero=True,
        affects_index=True,
    ),
    SettingSpec(
        key="RAG_EMBED_MODEL",
        type="str",
        default="intfloat/multilingual-e5-small",
        group="rag_search",
        label="Модель эмбеддингов",
        help="Смена модели запустит переиндексацию автоматически",
        affects_index=True,
    ),
    SettingSpec(
        key="RAG_RERANK_MODEL",
        type="str",
        default="cross-encoder/mmarco-mMiniLMv2-L12-H384-v1",
        group="rag_search",
        label="Модель реранкера (cross-encoder)",
    ),
    SettingSpec(
        key="RAG_DEVICE",
        type="str",
        default="cpu",
        group="rag_search",
        label="Устройство (cpu/cuda)",
    ),
    SettingSpec(
        key="RAG_CPU_THREADS",
        type="int",
        default="2",
        group="rag_search",
        label="Потоки CPU для моделей RAG (torch/OpenMP; 0 — авто)",
        help="Ограничивает число потоков эмбеддингов и реранкера, чтобы не занимать все ядра и оставить CPU FastAPI.",
        allow_zero=True,
    ),
    SettingSpec(
        key="RAG_BM25_TOPK",
        type="int",
        default="10",
        group="rag_search",
        label="BM25 top-k",
    ),
    SettingSpec(
        key="RAG_VECTOR_TOPK",
        type="int",
        default="10",
        group="rag_search",
        label="Векторный top-k",
    ),
    SettingSpec(
        key="RAG_RERANK_CANDIDATES",
        type="int",
        default="10",
        group="rag_search",
        label="Кандидатов на реранкинг",
    ),
    SettingSpec(
        key="RAG_FINAL_TOPK",
        type="int",
        default="3",
        group="rag_search",
        label="Итоговых результатов",
    ),
    SettingSpec(
        key="RAG_RRF_K",
        type="int",
        default="60",
        group="rag_search",
        label="RRF k",
    ),
)


SETTINGS: Dict[str, SettingSpec] = {spec.key: spec for spec in _SPECS}

DEFAULTS: Dict[str, str] = {key: spec.default for key, spec in SETTINGS.items()}

INT_KEYS = frozenset(key for key, spec in SETTINGS.items() if spec.type == "int")
FLOAT_KEYS = frozenset(key for key, spec in SETTINGS.items() if spec.type == "float")
BOOL_KEYS = frozenset(key for key, spec in SETTINGS.items() if spec.type == "bool")
SKIP_SETTING_KEYS = frozenset(key for key, spec in SETTINGS.items() if spec.managed)
PROTECTED_SETTING_KEYS = frozenset(
    key for key, spec in SETTINGS.items() if spec.protected
)
SECRET_KEYS = frozenset(key for key, spec in SETTINGS.items() if spec.secret)
# Секреты и управляемые отдельно поля не попадают в плоский словарь payload.
HIDDEN_FROM_PAYLOAD_KEYS = frozenset(SECRET_KEYS | SKIP_SETTING_KEYS)
# Порядок ключей сохранён прежним (его отдаёт /api/settings в UI).
_INDEX_AFFECTING_ORDER = (
    "RAG_EMBED_MODEL",
    "RAG_CHUNK_SIZE",
    "RAG_CHUNK_OVERLAP",
    "RAG_KNOWLEDGE_DIR",
    "RAG_INDEX_DIR",
)
INDEX_AFFECTING_KEYS = tuple(
    key for key in _INDEX_AFFECTING_ORDER if SETTINGS[key].affects_index
)


class SettingsValidationError(ValidationError):
    """Ошибка валидации значения настройки (доменная, без привязки к HTTP)."""


def is_truthy(value: Any) -> bool:
    """Истинно ли значение флага (1/true/on/yes без учёта регистра)."""
    return str(value).strip().lower() in ("1", "true", "on", "yes")


def coerce_setting_value(spec: SettingSpec, raw: Any) -> str:
    """Проверить и привести значение настройки к строке для ``.env``.

    Правила совпадают с прежней валидацией веб-интерфейса: целые >= 0
    (0 допустим только при ``allow_zero``), числа с плавающей точкой > 0,
    булевы флаги нормализуются в ``0``/``1``, ``select`` — только из options.
    """
    if spec.type == "int":
        try:
            number = int(raw)
        except (TypeError, ValueError) as exc:
            raise SettingsValidationError(f"{spec.key}: нужно целое число") from exc
        if number < 0:
            raise SettingsValidationError(f"{spec.key}: должно быть >= 0")
        if number == 0 and not spec.allow_zero:
            raise SettingsValidationError(f"{spec.key}: должно быть > 0")
        return str(number)
    if spec.type == "float":
        try:
            number = float(raw)
        except (TypeError, ValueError) as exc:
            raise SettingsValidationError(f"{spec.key}: нужно число") from exc
        if number <= 0:
            raise SettingsValidationError(f"{spec.key}: должно быть > 0")
        return str(number)
    if spec.type == "bool":
        return "1" if is_truthy(raw) else "0"
    if spec.type == "select":
        value = str(raw).strip()
        allowed = spec.option_values()
        # Сравниваем без учёта регистра, но сохраняем каноническое значение
        # из options (например, PUSH_LOG_MIN_LEVEL хранится в верхнем регистре).
        for option in allowed:
            if option.lower() == value.lower():
                return option
        raise SettingsValidationError(f"{spec.key}: " + " | ".join(allowed))
    return str(raw).strip() if raw is not None else ""


def validate_context_budget(
    provider: str,
    llama_context: int,
    max_output_tokens: int,
    max_prompt_tokens: int,
) -> None:
    """Проверить, что бюджет контекста помещается в окно локальной LLM."""
    if str(provider).strip().lower() != "local":
        return
    if max_output_tokens >= llama_context:
        raise SettingsValidationError(
            "LLM_MAX_OUTPUT_TOKENS должен быть меньше LLAMA_CONTEXT"
        )
    max_prompt = max(256, llama_context - max_output_tokens - 256)
    if max_prompt_tokens > max_prompt:
        raise SettingsValidationError(
            f"LLM_MAX_PROMPT_TOKENS ({max_prompt_tokens}) больше доступного окна "
            f"локальной LLM ({max_prompt} = LLAMA_CONTEXT {llama_context} - "
            f"ответ {max_output_tokens} - запас 256). "
            "Укажите 0 (авто) или меньшее значение."
        )


def build_settings_groups(get_value: Callable[[str], Any]) -> List[dict]:
    """Собрать описание групп/полей для страницы ``/settings`` из схемы."""
    result: List[dict] = []
    for group in GROUPS:
        fields: List[dict] = []
        for spec in SETTINGS.values():
            if spec.group != group.id or not spec.ui:
                continue
            raw = get_value(spec.key)
            field: Dict[str, Any] = {
                "key": spec.key,
                "label": spec.label,
                "type": spec.type,
                "value": is_truthy(raw) if spec.type == "bool" else raw,
                "default": spec.default,
            }
            if spec.options:
                field["options"] = spec.options_payload()
            if spec.help:
                field["help"] = spec.help
            fields.append(field)
        if not fields:
            continue
        item: Dict[str, Any] = {"id": group.id, "title": group.title}
        if group.provider:
            item["provider"] = group.provider
        item["fields"] = fields
        result.append(item)
    return result


def normalize_updates(
    raw_updates: Mapping[str, Any],
    get_current: Callable[[str], str],
) -> Dict[str, str]:
    """Провалидировать и нормализовать обновления из API (без секретов/LLM_MODELS).

    Защищённые ключи: если значение не совпадает с текущим — ошибка;
    если совпадает — пропускаем (в ``updates`` не попадает). Управляемые
    отдельно ключи (API-ключи, ``LLM_MODELS``) игнорируются здесь.
    """
    updates: Dict[str, str] = {}
    for key, value in raw_updates.items():
        spec = SETTINGS.get(key)
        if spec is None or spec.managed:
            continue
        if spec.protected:
            current = str(get_current(key) or "")
            if str(value).strip() != current:
                raise SettingsValidationError(
                    f"{key}: меняется только вручную в .env"
                )
            continue
        updates[key] = coerce_setting_value(spec, value)
    return updates
