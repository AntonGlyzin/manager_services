# Настройки и `.env`

Все редактируемые параметры хранятся в файле `.env` в корне проекта
(в `.gitignore`). Файл можно править вручную или через страницу `/settings`;
`app_config.py` загружает его при импорте в `os.environ` (не перезатирая уже
заданные переменные окружения) и умеет атомарно перезаписывать при сохранении
из интерфейса.

## Как читается и сохраняется

- `load_env()` — читает `.env`, для каждой пары `KEY=VALUE` делает
  `os.environ.setdefault(KEY, VALUE)`. Вызывается при импорте `app_config`
  (и, соответственно, `ai/config.py`, `rag/config.py`, `run.py`).
- `store.py::SettingsStore` (и совместимый фасад `app_config.py`) —
  `save_settings(updates)` объединяет текущий `.env` с изменениями, обновляет
  `os.environ` в текущем процессе, пишет файл атомарно (`.env.tmp` →
  `os.replace`). Возвращает список ключей, значения которых изменились.
- Значения с пробелами/кавычками/`#`/обратными слэшами записываются в
  JSON-строке; при чтении такие строки декодируются.
- `settings/schema.py` — единый источник `DEFAULTS`, групп UI и типов
  (`SettingSpec`); `settings/env.py` — служебные env процесса
  (`DB_PATH`, `APP_ENV`/`APP_TESTING`, `SENTRY_*`).
- `get_setting(key)` — `os.environ` → `DEFAULTS`; `env_flag(key, default)` —
  булево (`1/true/yes/on`).

## Секреты

- Ключ внешней LLM (`oc_sk_...`) читается так: `LLM_EXTERNAL_API_KEY` из
  `.env`/окружения; если пусто — файл `~/.opencode-token` в домашнем каталоге
  пользователя. Ключ DeepSeek: `LLM_DEEPSEEK_API_KEY`/`DEEPSEEK_API_KEY` или
  `~/.deepseek-token`.
- На `/settings` поле ключа отображается как пароль; при установленном ключе
  поле пустое с подсказкой. В `GET /api/settings` сам ключ **не возвращается**
  — только `llm_api_key_set` (bool) и `llm_api_key_source`
  (`env` / `token_file` / `none`).
- В `PUT /api/settings` можно передать `llm_api_key` (непустая строка —
  сохранить в `.env`) или `clear_api_key: true` (удалить из `.env`, снова
  использовать файл токена).

## Настройки LLM

| Ключ | По умолчанию | Описание |
|---|---|---|
| `LLM_PROVIDER` | `external` | `external` (OpenCode Go), `deepseek` (DeepSeek API) или `local` (llama-server) |
| `LLM_EXTERNAL_BASE_URL` | `https://opencode.ai/inference/openai/v1` | OpenAI-совместимый шлюз (только `.env`) |
| `LLM_EXTERNAL_MODEL` | `opencode-go/deepseek-v4.1-flash` | Активная модель OpenCode Go |
| `LLM_EXTERNAL_API_KEY` | пусто | Ключ OpenCode Go (иначе `~/.opencode-token`) |
| `LLM_DEEPSEEK_BASE_URL` | `https://api.deepseek.com/v1` | Base URL DeepSeek API (только `.env`) |
| `LLM_DEEPSEEK_MODEL` | `deepseek-chat` | Модель DeepSeek (`deepseek-chat`/`deepseek-reasoner`) |
| `LLM_DEEPSEEK_API_KEY` | пусто | Ключ DeepSeek API |
| `LLM_MODELS` | `["opencode-go/deepseek-v4.1-flash"]` | Устаревший JSON-список моделей (блок «Модели LLM» из UI удалён) |
| `LLM_LOCAL_BASE_URL` | `http://127.0.0.1:8080/v1` | Локальный llama-server |
| `LLM_LOCAL_MODEL` | `qwen2.5-3b-instruct` | Локальная модель |
| `LLM_LOCAL_API_KEY` | `sk-no-key-required` | Заглушка ключа для OpenAI-клиента |
| `LLAMA_SERVER_BIN` | `tools/llama.cpp/llama-server.exe` | Бинарь локальной LLM (относительно корня приложения; ставится `scripts/install_tools.py`) |
| `LLAMA_MODEL_PATH` | `models/qwen2.5-3b-instruct-q4_k_m.gguf` | Файл модели (относительно корня приложения) |
| `LLAMA_PORT` | `8080` | Порт |
| `LLAMA_GPU_LAYERS` | `99` | `-ngl` |
| `LLAMA_CONTEXT` | `4096` | `-c` |

Список моделей на `/settings` редактируется в UI: добавление, переименование
(если переименована активная модель — поля «Модель» обновляются), удаление,
кнопка «В поле „Модель“». При сохранении список уходит как `llm_models` и
хранится в `LLM_MODELS` JSON-строкой.

## Настройки агента и воркера

| Ключ | По умолчанию | Описание |
|---|---|---|
| `LLM_TIMEOUT` | `120` | Таймаут запроса к LLM, с |
| `LLM_TEMPERATURE` | `0.1` | Температура |
| `LLM_MAX_STEPS` | `6` | Максимум шагов агентного цикла |
| `LLM_CIRCUIT_THRESHOLD` | `3` | Сколько ошибок подряд открывает breaker |
| `LLM_CIRCUIT_COOLDOWN` | `30` | Пауза breaker, с |
| `LLM_POLL_INTERVAL` | `2` | Интервал опроса очереди воркером, с |
| `ALLOW_RESTART` | `0` | Разрешить инструменту `restart_service` реальный `pm2 restart` |
| `AUTO_REINDEX_AFTER_INCIDENT` | `0` | Авто-знания из инцидентов: писать `knowledge/<service>/incidents.md` и отложенно переиндексировать RAG (по умолчанию выключено из-за риска prompt injection) |
| `INCIDENT_KNOWLEDGE_DEBOUNCE_SECONDS` | `120` | Задержка/окно коалесcинга переиндексации после серии инцидентов, с |
| `AUTOSTART_WORKER` | `1` | Запускать AI Worker вместе с вебом (если нет в pm2) |
| `AUTOSTART_LLM` | `1` | Запускать llama-server при `LLM_PROVIDER=local` |
| `AGENT_TOOL_LANGUAGE` | `ru` | Язык описаний инструментов для LLM (`ru`/`en`) |
| `AGENT_SYSTEM_PROMPT` | встроенный текст | Системный промпт агента; можно переписать на другом языке. Плейсхолдеры `{tools}` (каталог доступных инструментов с количеством), `{tool_count}`. Если `{tools}` не указан — каталог добавляется в конец автоматически. Пусто — значение по умолчанию |
| `AGENT_INCIDENT_PROMPT` | встроенный текст | Сообщение об инциденте; плейсхолдеры `{id}`, `{service}`, `{summary}`, `{created_at}`. Пусто — значение по умолчанию |
| `AI_REQUESTS_LOG` | `<root>/data/ai_requests.jsonl` | Журнал запросов LLM |
| `LOGS_DIR` | `<root>/logs` | Каталог логов для `get_recent_logs` |

Многострочные текстовые поля (`AGENT_*_PROMPT`, `TELEGRAM_TEMPLATE_*`)
хранятся в `.env` как JSON-строки (переносы строк экранируются) и
редактируются на `/settings` в виде `textarea`. Кнопка «Сбросить по
умолчанию» подставляет значение из схемы, после чего нужно сохранить форму.

## Настройки RAG

| Ключ | По умолчанию |
|---|---|
| `RAG_KNOWLEDGE_DIR` | `<root>/knowledge` |
| `RAG_INDEX_DIR` | `<root>/data/index` |
| `RAG_CHUNK_SIZE` | `400` |
| `RAG_CHUNK_OVERLAP` | `80` |
| `RAG_EMBED_MODEL` | `intfloat/multilingual-e5-small` |
| `RAG_RERANK_MODEL` | `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` |
| `RAG_DEVICE` | `cpu` |
| `RAG_CPU_THREADS` | `2` | Потоки CPU для моделей RAG (torch/OpenMP; `0` — авто: половина ядер, не больше 4) |
| `RAG_BM25_TOPK` | `10` |
| `RAG_VECTOR_TOPK` | `10` |
| `RAG_RERANK_CANDIDATES` | `10` |
| `RAG_FINAL_TOPK` | `3` |
| `RAG_RRF_K` | `60` |

`INDEX_AFFECTING_KEYS = (RAG_EMBED_MODEL, RAG_CHUNK_SIZE, RAG_CHUNK_OVERLAP,
RAG_KNOWLEDGE_DIR, RAG_INDEX_DIR)` — при изменении любого из них через
`/settings` индекс требует пересборки, и она запускается автоматически.

## Мониторинг сервисов и авто-инциденты (режимы external/push)

| Ключ | По умолчанию | Описание |
|---|---|---|
| `SERVICE_HEALTH_INTERVAL` | `15` | Интервал опроса health-check и проверки heartbeat, с |
| `SERVICE_HEALTH_TIMEOUT` | `3` | Таймаут HTTP health-check, с |
| `SERVICE_HEALTH_FAILURES` | `3` | Сколько неудач подряд до перевода external в `offline` |
| `SERVICE_HEARTBEAT_TTL` | `60` | Сколько секунд без heartbeat до offline для push |
| `SERVICE_CONTROL_GRACE` | `120` | Окно тишины после ручного start/restart push-сервиса (не считать offline по TTL heartbeat), с |
| `PID_LAUNCH_LOG_MODE` | `push_errors` | Логи Python-сервиса, запущенного через `control_type=pid`: `push_errors` — только ERROR/CRITICAL в `err.log` + снимок контекста при инциденте; `all_jsonl` — все stdout/stderr JSONL через `sitecustomize` в `out.log`/`err.log` |
| `PID_STDIO_LOG_MAX_BYTES` | `5242880` | Максимальный размер raw-лога `logs/<service>.stdio.out.log`/`.stdio.err.log` до ротации (байт; `0` — без ротации) |
| `PID_STDIO_LOG_BACKUP_COUNT` | `2` | Число архивных копий raw-лога PID-запуска (`.1…N`; `0` — только текущий файл) |
| `AUTO_INCIDENT_ENABLED` | `1` | Создавать pending-инцидент автоматически (падение/offline/heartbeat/лог) |
| `AUTO_INCIDENT_COOLDOWN` | `300` | Антидубль авто-инцидентов по одному сервису, с |
| `LOG_INCIDENT_ENABLED` | `1` | Авто-инцидент по ERROR/CRITICAL в `logs/<service>.err.log` |
| `LOG_INCIDENT_WINDOW_SECONDS` | `60` | Окно объединения ошибок из лога в один инцидент, с |
| `MANAGER_LOG_MAX_BYTES` | `10485760` | Ротация `logs/manager.log`: размер файла в байтах (`0` — без ротации) |
| `MANAGER_LOG_BACKUP_COUNT` | `5` | Ротация `logs/manager.log`: число архивных файлов `.1…N` |
| `TELEGRAM_ENABLED` | `0` | Включить Telegram-уведомления |
| `TELEGRAM_CHAT_ID` | пусто | Чат/канал получателя |
| `TELEGRAM_PARSE_MODE` | `plain` | Формат сообщений: `plain`, `HTML` или `MarkdownV2` |
| `TELEGRAM_TEMPLATE_INCIDENT_CREATED` | `🚨 Инцидент #{incident_id} создан...` | Шаблон события «инцидент создан»; `{incident_id}`, `{service_name}`, `{summary}` |
| `TELEGRAM_TEMPLATE_INCIDENT_DONE` | `✅ Инцидент #{incident_id} разобран...` | Шаблон «инцидент разобран»; `{incident_id}`, `{service_name}`, `{icon}`, `{status}` |
| `TELEGRAM_TEMPLATE_INCIDENT_FAILED` | `⚠️ Инцидент #{incident_id} не разобран...` | Шаблон «инцидент не разобран»; `{incident_id}`, `{service_name}`, `{error}`, `{icon}`, `{status}` |
| `TELEGRAM_TEMPLATE_SERVICE_STATUS` | `{icon} Сервис {service_name}: {old_status} → {new_status}` | Шаблон смены статуса сервиса; `{service_name}`, `{old_status}`, `{new_status}`, `{icon}` |
| `TELEGRAM_BOT_TOKEN` | пусто | Токен бота (секрет; задаётся в `/settings` или `.env`) |

Шаблоны Telegram настраиваются на `/settings` (кнопка «Сбросить по
умолчанию» возвращает исходный текст). Подставленные значения экранируются
для выбранного `parse_mode` (HTML-сущности / `MarkdownV2`), чтобы символы
`_`, `<`, `&` в именах сервисов и сводках не ломали разметку. Пустой шаблон
использует значение по умолчанию.

## Что происходит при сохранении из `/settings`

`PUT /api/settings`:
1. Валидирует значения: `LLM_PROVIDER` ∈ {`external`, `deepseek`, `local`};
   целочисленные и дробные ключи должны быть числами (> 0, кроме `RAG_CHUNK_OVERLAP`);
   булевы (`ALLOW_RESTART`, `AUTOSTART_WORKER`, `AUTOSTART_LLM`) приводятся к
   `1`/`0`; `llm_models` очищается от пустых и дубликатов.
2. `save_settings(updates)` — пишет `.env`, обновляет `os.environ`.
3. `rag.cache.invalidate_cache()` — сброс загруженного RAG-конвейера.
4. `ProcessManager._refresh_llm_process()` — пересобирает команду
   `llama_server` из новых путей/порта (если процесс не запущен).
5. `ProcessManager.restart_ai_worker()` — перезапуск AI Worker, чтобы он
   перечитал `.env` (managed-процесс или `pm2 restart ai_worker`).
6. Если среди изменённых ключей есть `INDEX_AFFECTING_KEYS` — в фоне
   запускается плагин `rag_index`; в ответе возвращается `reindex_job`
   (или активная задача при 409).
7. Ответ: `changed`, `settings` (новый снимок без секрета), `restart_worker`,
   `reindex_job`, `embed_model_changed`.

Веб-приложение читает большинство настроек динамически (через `get_setting`
или новые экземпляры `AiConfig`/`RagConfig`), поэтому изменения применяются
в текущем процессе сразу; воркер получает их после перезапуска.

## Безопасность веб-консоли

| Ключ | По умолчанию | Описание |
|---|---|---|
| `APP_TOKEN` | пусто | Токен доступа к веб-консоли. Пусто + loopback = без пароля; задан — требуется на все страницы/API (кроме `/health`, `/login`). Меняется только вручную в `.env`/окружении (не через UI) |
| `APP_ALLOWED_HOSTS` | пусто | Дополнительные разрешённые значения `Host` через запятую (loopback добавляется всегда) |

- Заголовок `Host` проверяется всегда: принимаются только loopback (`127.0.0.1`,
  `localhost`, `::1`), `testserver` и `APP_ALLOWED_HOSTS` — защита от DNS rebinding.
- Для изменяющих запросов проверяются `Origin` и `Sec-Fetch-Site` (только
  same-origin) — защита от CSRF.
- Токен принимается как `Authorization: Bearer`, `Authorization: Basic`
  (пароль/логин = токен), `X-API-Token` или cookie `app_token` (ставится формой
  `/login`, `HttpOnly; SameSite=Strict`). Выход — `/logout`.
- Запуск `run.py --host <не-loopback>` без `APP_TOKEN` запрещён (код выхода 2).
- `LLM_EXTERNAL_BASE_URL`, `APP_TOKEN`, `APP_ALLOWED_HOSTS` нельзя изменить через
  `PUT /api/settings` (400) — только вручную в `.env`: смена base URL отправила
  бы Bearer-ключ на произвольный хост.
- Смена путей `LLAMA_SERVER_BIN`, `LLAMA_MODEL_PATH`, `RAG_KNOWLEDGE_DIR`,
  `RAG_INDEX_DIR` в UI требует подтверждения и пишется в аудит.
- Аудит действий — `data/audit.jsonl` (append-only): вход/выход, изменения
  настроек (список ключей, без значений), CRUD сервисов, start/stop/restart.

## Очередь и ретраи AI Worker

| Ключ | По умолчанию | Описание |
|---|---|---|
| `LLM_LEASE_SECONDS` | `300` | Lease инцидента в `analyzing`; heartbeat продлевает `claimed_at` |
| `LLM_MAX_ATTEMPTS` | `3` | Максимум попыток разбора до терминального `failed` |
| `LLM_RETRY_BACKOFF` | `10` | Базовая пауза перед повтором, с (экспоненциально: base·2^(attempt-1)) |
| `LLM_MAX_RETRIES` | `2` | Ретраи временных ошибок LLM внутри шага (408/409/425/429/5xx, таймауты) |
| `LLM_CONNECT_TIMEOUT` | `5` | Таймаут подключения к LLM, с |
| `LLM_MAX_OUTPUT_TOKENS` | `1024` | `max_tokens` на ответ LLM |
| `LLM_MAX_PROMPT_TOKENS` | `0` | Бюджет контекста (≈4 символа/токен); `0` — авто: для `local` = `LLAMA_CONTEXT - LLM_MAX_OUTPUT_TOKENS - 512`, для внешних — 12000. Для `local` значения больше окна отклоняются при сохранении |
| `LLM_TOTAL_TIMEOUT` | `600` | Общий дедлайн агентного цикла на инцидент, с |
| `LLM_PROBE_CACHE_TTL` | `15` | TTL кэша проверки доступности LLM (`/ready`, `probe_llm`) |
| `AI_REQUESTS_LOG_MAX_BYTES` | `5242880` | Ротация `data/ai_requests.jsonl` (→ `.1`) |
| `ALLOW_RESTART_SERVICES` | пусто | Allowlist сервисов для `restart_service` через запятую; пусто — все зарегистрированные (при `ALLOW_RESTART=1`) |

## Прочие переменные окружения

- `SENTRY_DSN`, `SENTRY_ENVIRONMENT`, `SENTRY_RELEASE`,
  `SENTRY_TRACES_SAMPLE_RATE` — Sentry (без DSN выключен);
- `DB_PATH` — путь к SQLite (по умолчанию `data/app.db`);
- `PYTHON_BIN` / `DUMP_INTERVAL` — опциональный pm2/sitecustomize-супервизор;
- `PROMETHEUS_BIN` — путь к бинарю Prometheus;
- `LLM_PROVIDER` можно задать и переменной окружения — она имеет приоритет над
  `.env` (как и любые переменные, уже присутствующие в окружении при старте).
