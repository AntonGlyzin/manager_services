# Wiki log

## [2026-12-27] seed | Wiki создана (Задание 1: слой супервизора)
Созданы: index, entities/supervisor-layer, entities/demo-services,
concepts/log-injection-sitecustomize, concepts/process-supervision-pm2.

## [2026-12-27] ingest | Задание 1 реализовано и проверено
- pm2 7.1.4 + pm2-logrotate 3.0.1; 5 демо-сервисов online, JSONL-логи в `logs/`.
- sitecustomize: plain-text → JSONL, маркер внедрения, faulthandler-дамп (`DUMP_INTERVAL`).
- Исправлен баг определения уровня (ведущий токен важнее вхождения слова).
- Гоча: `pm2 install` под Windows падает на bun (`spawn bun ENOENT`) — обходной путь в памяти.

## [2026-12-27] ingest | Задание 2 — RAG-конвейер
- Пакет `rag/`: chunking → embeddings (e5) → hybrid (BM25+вектор, RRF) → reranker → evaluate.
- Корпус `knowledge/` (log_templates/incidents/deploys/runbook) + `data/golden_set.json` (15 запросов).
- CLI: `scripts/rag_index.py`, `rag_search.py`, `rag_eval.py`.
- Созданы: entities/rag-pipeline, concepts/hybrid-retrieval-reranking; обновлён index.
- Собрано 25 чанков; оценка на golden set (15 запросов): гибрид hit@1=0.93/hit@3=1.00/MRR=0.97,
  гибрид+реранкинг hit@1=1.00/hit@3=1.00/MRR=1.00 → реранкинг поднял точность top-1.
- Гочи (Windows): консоль Python по умолчанию cp1251 (нужен `stdout.reconfigure(utf-8)`);
  предупреждение HF Hub идёт в stderr и при `2>&1 | Tee` PowerShell даёт ложный exit 1.

## [2026-12-27] lint | 0 замечаний
Исправлено: dead sourceRef `решение.txt` → `README.md` (process-supervision-pm2);
orphan `entities/demo-services` — добавлена входящая ссылка из supervisor-layer.

## [2026-12-27] ingest | Смешанные языки (RU + EN) в логах и знаниях
- Сервисы `svc_*` пишут смесь RU/EN (уровень всегда английский); sitecustomize определяет уровень корректно.
- `knowledge/log_templates.md` — документированы оба варианта шаблонов; `golden_set.json` расширен до 22 (15 EN + 7 RU).
- Индекс: 30 чанков. Оценка: гибрид hit@1=0.86/MRR=0.92; +реранкинг hit@1=0.95/MRR=0.98 (hit@3=1.00 в обоих).
- Вывод: BM25 не кросс-язычный → корпус обязан содержать язык запроса (проверено `scripts/_lang_check.py`).

## [2026-12-27] ingest | Сохранены ответы (RAG с нуля) + заполнен AGENTS.md
- Новые страницы: `concepts/rag-basics` (RAG, артефакты, метрики), `concepts/rag-language-choice` (выбор языка).
- `concepts/hybrid-retrieval-reranking` дополнена разделом «что такое реранкер» (bi- vs cross-encoder, пример).
- Заполнен `AGENTS.md` (0 → инструкции для агентов: карта, соглашения, команды, гочи).

## [2026-12-27] ingest | Задание 3 — AI Worker + агентный цикл + локальная LLM
- `db/`: SQLite + SQLAlchemy 2.0 async + aiosqlite (WAL); таблицы services/incidents/ai_analyses/restart_history.
- `ai/`: LlmClient (llama-server /v1, таймаут, circuit breaker, журнал `data/ai_requests.jsonl`),
  5 инструментов (whitelist, без eval; `restart_service` отключён по умолчанию),
  ручной агентный цикл с `max_steps`, AI Worker (`--once` / `--loop`).
- Очередь: таблица `incidents` со статусами (Redis на Windows нет; см. решение).
- LLM: `llama-server` + Vulkan (RX 580), Qwen2.5-3B-Instruct Q4_K_M; `scripts/start_llm.ps1`.
- Проверено: инцидент #1 (svc_payments) → done; #2 (svc_reports) → done (4 tool-calls, точный OOM-ответ);
  fallback при недоступной LLM → `failed`. `ai_worker` в pm2 (online).
- Созданы: entities/ai-worker, concepts/agent-loop, concepts/local-llm-llama-server; обновлены index/README/AGENTS.

## [2026-12-27] ingest | Задание 4 — FastAPI-дашборд + SQLAdmin + наблюдаемость
- `web/`: FastAPI (порт 8000) — Jinja2-дашборд (`/`, `/incidents/{id}`, `/reports`), REST API
  (`/api/services`, `/api/incidents`, `POST /api/incidents`, `/api/stats`, `/api/reports`),
  SQLAdmin (`/admin`, 4 ModelView), `/health`, `/ready`, `/stats`, `/metrics` (Prometheus).
- `web/metrics.py`: свои HTTP-метрики + бизнес-метрики из БД; middleware с латентностью.
- Alembic: `alembic.ini`, `alembic/env.py`, `alembic/versions/0001_initial.py`; существующая БД — `stamp`, свежая — `upgrade head`.
- Фронт: `web/templates/` (тёмная тема, кнопка создания инцидента, автообновление 15 с); пресеты — `ai/presets.py`.
- pm2: добавлено приложение `web_api`. Сквозной сценарий проверен: POST /api/incidents → воркер → done, 4625 токенов.
- Созданы: entities/web-api, concepts/service-observability; обновлены index/README/AGENTS.

## [2026-12-27] ingest | Наблюдаемость: Sentry + Prometheus (п.5)
- Prometheus v3.17.0 (tools/prometheus/, в .gitignore): observability/prometheus.yml + alerts.yml
  (ManagerApiDown, LlmDown, HttpErrors), scripts/start_prometheus.ps1 / stop_prometheus.ps1.
- Sentry: sentry-sdk 3.1.0 (без экстры [fastapi], без send_default_pii); observability/__init__.py
  (init_sentry / capture_exception); подключено в web/app.py и ai/worker.py; без SENTRY_DSN — no-op.
- Проверки: scripts/check_sentry.py (локальный приёмник, envelope доставлен: endpoint/release/
  environment/service/exception — OK); Prometheus: target UP, PromQL, правила загружены.
- .gitignore: tools/, data/prometheus/; requirements: sentry-sdk; README/AGENTS/wiki обновлены.

## [2026-12-27] ingest | Архитектурное решение перенесено в вики + первый push на GitHub
- `.opencode/wiki/architecture.md` — полная копия `решение.txt` (frontmatter + примечание об источнике).
- Добавлена ссылка из index; .gitignore: рантайм-БД, журнал ИИ, .codeassistant/.
- git: первый коммит на `main`, push в `https://github.com/AntonGlyzin/manager_services.git`.

## [2026-12-27] feat | Корневой manager_services.bat (start/stop/restart/status)
- Один bat в корне: start (llama-server → Prometheus → init_db → pm2-стек), stop, restart, status; без аргумента — меню choice.
- Гоча: bat в чистом ASCII (cmd ломается на UTF-8 кириллице); `pm2` — это `pm2.cmd`, внутри .bat звать только `call pm2 ...`, иначе батч прерывается.
- Проверено: stop (порты закрыты, pm2 stopped) → start (всё online, /ready db+llm) → restart.

## [2026-12-28] feat | v0.5: единая веб-консоль, плагины, сбор логов из кода, внешняя LLM
- `run.py` — единая точка запуска (uvicorn + lifespan: init_db, автозапуск AI Worker и llama-server при local); `runtime/process_manager.py` (managed-процессы, pm2 jlist с кэшем 2 с, хвост логов).
- `app_config.py` — `.env` + умолчания (`LLM_PROVIDER=external|local`, `LLM_EXTERNAL_*`, `LLM_*`, `RAG_*`); ключ внешней LLM из `~/.opencode-token` или `.env`; `GET/PUT /api/settings` без утечки ключа; при сохранении — перезапуск воркера и авто-переиндексация при смене модели эмбеддингов.
- Внешняя LLM OpenCode Go: `https://opencode.ai/inference/openai/v1`, модель `opencode-go/deepseek-v4.1-flash`, заголовки `x-opencode-session`/`User-Agent`; проверено tool calling через `ai.llm.LlmClient`.
- `db.models.Service`: `source_path`, `logging_type`; миграция `0002_service_source`; `init_db` досоздаёт колонки; CRUD `/api/services`.
- `logscan/`: AST-парсеры `python_logging` (logging/logger/self.logger, литералы/f-string/%/format), `sitecustomize` (print/write/SCENARIOS), `custom`; запись `knowledge/<service>/<service>_logs.md` + `manual.md`; чанкинг рекурсивный. Проверка: sAuth — 51 файл, 68 шаблонов, 15 динамических пропущено; svc_auth — 8 шаблонов.
- `plugins/`: автоподключение классов `Plugin`; встроенные `collect_logs`, `rag_index`, `rag_search`, `rag_eval`, `llm_check`; `web/jobs.py` (прогресс, блокировки, 409 при дубле); `rag_index` перезапускает AI Worker; `rag/cache.py` перечитывает индекс по mtime.
- `ai/tools.py` переведён на ООП (`AgentTool`, `TOOL_CLASSES`), каталог на `/tools` и `GET /api/tools`.
- UI: `/` в стиле pm2 monit + CRUD сервисов + кнопки сбора/переиндексации; `/plugins`, `/settings` (список и редактирование названий моделей, ключ), `/tools`.
- Проверено: compileall; TestClient (страницы/API CRUD/сбор логов 202→409→done/настройки/удаление); RAG build/load/search с fake-embedder; внешний LLM chat+tools.
- Реальный прогон: `.venv` (Python 3.9 x64, `uv pip install -r requirements.txt` — torch 2.8.0 CPU);
  `scripts/rag_index.py` — 30 чанков; `rag_eval.py` — гибрид hit@1=0.86/MRR=0.92, +реранкинг hit@1=0.95/MRR=0.98.
  Модели e5-small и mmarco закэшированы в `~/.cache/huggingface`.
- Создана: entities/web-console; обновлены index, README, AGENTS.

## [2026-12-28] feat | Запуск сервисов из веб-консоли
- `services.start_command` (необязательная строка) + `services.autostart` (bool); миграция `0003_service_process`; `init_db` досоздаёт колонки.
- `runtime/process_manager.py`: `build_service_process` (явная команда → иначе `python main.py`/`app.py`/`__main__.py`/`run.py` в каталоге или `python <file>.py`; cwd — каталог исходников; env `PYTHONPATH=supervisor`, `SERVICE_NAME`, `PROJECT_ROOT`; логи `logs/<service>.out.log|err.log`), `register_service`/`unregister_service`/`sync_services`, общие start/stop/restart; ошибка запуска (нет пути/entrypoint) → статус `errored` с текстом.
- `web/app.py`: lifespan синхронизирует сервисы из БД и автозапускает `autostart`; CRUD сервисов регистрирует/снимает процессы; `POST /api/processes/{name}/{action}` работает для сервисов, обновляет `Service.status`/`last_restart_at` и пишет `RestartHistory` при рестарте; зарезервированы `ai_worker`/`llama_server`.
- UI: в модалке сервиса поля «Команда запуска» и «Автозапуск»; в таблице сервисов и процессов кнопки ▶/■/↻, показ ошибки процесса; логи сервисов — JSONL через sitecustomize.
- Проверено TestClient: создание сервиса с main.py → start (online, JSONL-логи) → restart → stop → удаление останавливает процесс; сервис без пути → errored с сообщением; зарезервированное имя → 400.

## [2026-12-28] fix | UI: прокрутка результатов плагинов, названия пресетов, тестовый инцидент из сервиса
- `/plugins` и `/settings`: блок результата задачи перерисовывается только при изменении сигнатуры задачи (иначе прокрутка `.result-json` сбрасывалась наверх каждые 0.9 с).
- `ai/presets.py`: добавлен `PRESET_TITLES` (русские названия сценариев), дашборд показывает их вместо машинных ключей.
- Тестовый инцидент: `GET /api/services/{id}/incident-suggestions` — подсказки по сервису из БД (встроенные пресеты + ERROR/WARNING/… шаблоны из `knowledge/<service>/*_logs.md`, fallback). На дашборде выбор сервиса → подсказка → редактируемая сводка → «Создать (в очередь)»; ошибки API показываются toast'ом.
- Проверено TestClient: sAuth без индекса даёт 8 подсказок из sAuth_logs.md, инцидент создаётся 201 pending; сервис без знаний получает fallback.

## [2026-12-28] docs | Создан каталог docs/
- `docs/README.md` (оглавление) + 10 страниц: архитектура и поток данных, быстрый старт, веб-консоль, сервисы/логи/`logscan`, RAG, AI Worker/агент/LLM, плагины, настройки `.env`, справочник REST API, эксплуатация и диагностика.
- Ссылки добавлены в корневой README.md и AGENTS.md.

## [2026-12-28] fix | Осиротевшие ai_worker и блокировка app.db / логов
- Причина: при аварийном закрытии консоли веба managed-процессы не завершались (Windows не убивает дочерние процессы), накопилось 5 пар `ai_worker`; они держали `data/app.db` и `logs/ai_worker.out.log`.
- `runtime/process_manager.py`: Windows Job Object с `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` (все ManagedProcess привязываются при старте; при смерти веба ОС убивает их), а `ManagedProcess.stop()` на Windows использует `taskkill /PID <pid> /T /F` (завершает и дочерний процесс venv-лаунчера).
- Проверено: остановка managed-процесса убивает дерево; при `os._exit(0)` родителя дочерний процесс умирает (Job Object). Осиротевшие процессы на машине остановлены, файлы свободны.
- Документация: раздел в docs/10-operations-and-troubleshooting.md, заметка в docs/01-architecture.md.

## [2026-12-29] feat | Безопасность контура, валидация, атомарная очередь, async LLM
- `app_validation.py`: `APP_TOKEN` (Bearer/Basic/X-API-Token/HttpOnly cookie `/login`, `/logout`), проверка `Host` (loopback + `APP_ALLOWED_HOSTS` + testserver) и `Origin`/`Sec-Fetch-Site` для небезопасных методов; `run.py` отказывается стартовать на не-loopback без токена; `audit_log.py` → `data/audit.jsonl` (вход, настройки, CRUD сервисов, процессы).
- Настройки: `LLM_EXTERNAL_BASE_URL`/`APP_TOKEN`/`APP_ALLOWED_HOSTS` нельзя менять через API (убирается из UI, 400 при изменении), секреты не отдаются в GET; подтверждение опасных путей в UI; добавлены новые параметры агента/воркера.
- Валидация: `Service.name` и `/api/logs/{name}` по regex, `safe_log_path` с `resolve()`/`relative_to(logs)`; `_read_logs` проверяет сервис в БД, читает хвост через `deque(maxlen=2000)` и режет длину сообщений.
- Очередь: миграция `0004_incident_lease` (`incidents.claimed_by/claimed_at/attempts/next_retry_at/last_error`, `ai_analyses.steps/error`); атомарный CAS-claim, heartbeat, requeue stale, retry с backoff, честные статусы (`finished=False`/нет ROOT CAUSE → failed), `incident_id` в `restart_history`, allowlist `ALLOW_RESTART_SERVICES`.
- LLM: `AsyncOpenAI`, `max_retries=0`, ретраи только 408/409/425/429/5xx/таймауты, `LlmClientError` для 4xx без breaker, потокобезопасный breaker с half-open, общий клиент на процесс воркера, таймаут цикла, бюджет контекста, `max_tokens`, ротация/редакция `ai_requests.jsonl`, TTL-кэш `probe_llm` (метрики без сети).
- Прочее: `_run_pm2` без shell, `PRAGMA foreign_keys=ON`, `service_reports` без N+1, `manager.refresh_llm_process()`, docs/AGENTS/README обновлены.
- Проверено смоук-тестами: claim/requeue/retry/успех/невалидный отчёт, auth+Host/Origin/login/logout, path traversal, защищённые настройки, аудит, async chat с внешней LLM, `run.py --host 0.0.0.0` без токена → код 2.

## [2026-12-29] feat | UI: провайдеры LLM, знания из инцидентов, бренд МС
- Настройки: блок «LLM — провайдер» объединён с блоками провайдеров; при выборе показываются только его поля; добавлен провайдер `deepseek` (DeepSeek API: `LLM_DEEPSEEK_BASE_URL/MODEL/API_KEY`, ключ вводится в UI, base URL только `.env`); блок «Модели LLM» удалён; у локальной LLM убрано поле «Модель».
- Новые знания из инцидентов: `rag/incident_notes.py` → `knowledge/<service>/incidents.md` (раздел `## INC-<id>`), AI Worker вызывает после успеха и при `AUTO_REINDEX_AFTER_INCIDENT=1` (default) пересобирает RAG-индекс; инструмент `search_similar_incidents` видит разобранные инциденты.
- UI: бренд/заголовок «МС», «Дашборд» → «Сервисы», убраны лишние кнопки «Плагины»/«Настройки» на главной, убрана ссылка «Назад к дашборду» в отчётах, абстрактный пример пути `C:\services\service-A\`, исправлено выравнивание чекбокса в модалке сервиса; SQLAdmin: свой `layout.html` со ссылкой «← К сервисам» (`web/admin_templates/`).
- Проверено TestClient: провайдеры/скрытие полей, DeepSeek-настройки и `AiConfig`, отсутствие утечки ключа, бренд/навигация, админка, генерация `incidents.md` (дедупликация + вызов из воркера).

## [2026-12-29] fix | Ревью нового кода: fencing, безопасность знаний, бюджет, SQLAdmin, тесты
- Fencing: `process_incident` проверяет `claimed_by == worker_id`; финальные статусы пишутся `UPDATE incidents ... WHERE id=? AND claimed_by=? AND status='analyzing'` (`_fenced_update`), при rowcount!=1 — rollback без AiAnalysis; heartbeat логирует ошибки.
- Знания из инцидентов: по умолчанию `AUTO_REINDEX_AFTER_INCIDENT=0`; санитизация полей (одна строка, лимиты, без markdown-заголовков, `Origin: ... untrusted`), в промпте агента и результате RAG явная пометка «данные, не инструкции»; вместо inline `rag.build()` — `DebouncedReindexer` (`INCIDENT_KNOWLEDGE_DEBOUNCE_SECONDS=120`); `rag/index_lock.py` (msvcrt/fcntl) для атомарной записи/чтения индекса; `LLM_MAX_PROMPT_TOKENS=0` — авто-бюджет (local: `LLAMA_CONTEXT - output - 512`), валидация при сохранении.
- SQLAdmin: валидаторы имени/типа логирования, `after_model_change/delete` синхронизируют ProcessManager и пишут аудит; у Incident/AiAnalysis editable только статус, create отключён; RestartHistory read-only.
- Тесты: `tests/` + `pytest.ini` + `requirements-dev.txt` (16 тестов: валидация, Host/Origin/токен, настройки, очередь/fencing/retry, знания, конфиг/бюджет/breaker); `testserver` разрешён только при `APP_ENV=test`/`APP_TESTING=1`; `db/session.py` — NullPool.
- Проверено: `pytest -q` → 16 passed; ручной TestClient SQLAdmin (валидная/невалидная форма, аудит, синхронизация сервиса).

## [2026-12-30] fix | `database is locked` в `PRAGMA journal_mode=WAL`
- Причина: `NullPool` в проде открывал новое соединение на каждый опрос воркера (2 с), а connect-hook выполнял `PRAGMA journal_mode=WAL` ДО `busy_timeout` и на каждом соединении.
- `db/session.py`: `NullPool` только при `APP_ENV=test`/`APP_TESTING=1`, в обычном запуске — пул; `busy_timeout=5000` первым, `synchronous=NORMAL`, `foreign_keys=ON`, а `journal_mode=WAL` — только если текущий режим не `wal` (ошибка не ломает соединение).
- `ai/worker.py`: `run_loop` ловит кратковременные `OperationalError` (locked/busy) и повторяет опрос, не падая.
- Проверено: `pytest -q` → 16 passed (14 с); docs/10 дополнен разделом про locked.

## [2026-12-31] refactor | Фундамент + декомпозиция web/app.py (этапы 1–2)
- `settings/`: единая схема настроек `schema.py` (SettingSpec, группы/поля UI, DEFAULTS, INT/FLOAT/BOOL/PROTECTED/SKIP/SECRET ключи, INDEX_AFFECTING_KEYS, `coerce_setting_value`, `normalize_updates`, `validate_context_budget`, `build_settings_groups`) и `store.py` (`SettingsStore`: окружение → умолчания → `.env`, атомарная запись). `app_config.py` оставлен совместимым фасадом (ENV_PATH, get_setting, env_flag, save_settings, read_api_key, saved_models).
- `domain/errors.py` (ValidationError/NotFoundError/ConflictError/DomainError) + `web/errors.py` (маппинг в 400/404/409/500, контракт `detail` сохранён); `SettingsValidationError` наследует доменный ValidationError.
- `application/`: `ServiceCatalog`, `IncidentService`, `ProcessService`, `SettingsService`, `PluginRunner`, `ToolCatalog`, `knowledge.py`, `plugin_context.py`, `jobs.py` (JobManager переехал из `web/jobs.py`, оставлен реэкспорт).
- `db/repositories/`: `ServiceRepository` (выборки, каскадное удаление, синхронизация статуса/истории рестартов), `IncidentRepository` (списки/создание).
- `web/`: `app.py` — тонкая обёртка (14 строк), `factory.py` (create_app + lifespan + middleware + роутеры), `container.py` (AppContainer/build_container), `deps.py` (DI), `security.py`, `schemas.py`, `serializers.py`, `templating.py`, `routers/` (auth, monitoring, services, incidents, processes, plugins, settings, tools, pages); `web/queries.py` — только read-агрегаты.
- Исправлен латентный баг аудита: `log_audit(action, /, **fields)` — позиционный `action`, чтобы поле `action` в `process.action` не конфликтовало с сигнатурой (теперь пишется `operation`).
- Тесты: +`test_settings_schema.py`, `test_settings_service.py`, `test_service_catalog.py`, `test_app_factory.py`, `test_services_api.py`; `pytest -q` → 49 passed.

## [2026-12-31] refactor | Runtime: ProcessSupervisor, бэкенды, State, реконсиляция статусов
- `runtime/` разделён по ответственностям: `supervisor.py` (`ProcessSupervisor` — политика, autostart, особые сценарии `ai_worker`/`llama_server`, сводный статус, `service_statuses()`), `process.py` (`ManagedProcess`, `build_service_process`, `split_command`), `lifecycle.py` (`ProcessState`, таблица переходов, `resolve_state`), `backends/` (`ProcessBackend`, `ManagedProcessBackend`, `Pm2Backend` с кэшем `jlist` и действиями), `platform/windows.py` (Job Object, `taskkill /T /F`, `CREATE_NO_WINDOW`), `logs.py` (`read_log_tail`).
- `runtime/process_manager.py` — совместимый фасад: `ProcessManager = ProcessSupervisor`, реэкспорт `get_process_manager`, `pm2_processes`, `read_log_tail`, `ManagedProcess`, `build_service_process`; `runtime/__init__.py` дополнен `ProcessSupervisor`/`ManagedProcess`/`build_service_process`.
- `ManagedProcess` ведёт явное состояние (`ProcessState`), переходы STARTING/ONLINE/STOPPING/STOPPED/ERRORED проверяются таблицей; `status()` по-прежнему определяет падение по коду выхода.
- Реконсиляция с БД: `ServiceRepository.sync_statuses(statuses)` обновляет только изменившиеся `Service.status`; `application/status_reconciler.py` (фоновая задача каждые 5 с, запускается в lifespan `web/factory.py`) + реконсиляция в `ProcessService.list_processes()` при опросе дашборда; `ProcessSupervisor.service_statuses()` учитывает и pm2-процессы.
- Тесты: +`test_runtime.py` (state machine, реальный запуск/остановка/падение managed-процесса, сборка команды, супервизор с фейковым pm2, реконсиляция статусов в БД, хвост логов); `pytest -q` → 58 passed.

## [2026-12-31] refactor | Данные и AI: очередь инцидентов, IncidentProcessor, typed settings
- `db/repositories/incidents.py`: очередь AI Worker перенесена из `ai/worker.py` — `claim_next` (CAS), `requeue_stale`, `fenced_update`, `heartbeat`, `get_claimed`, `save_analysis`, а также запросы для инструментов (`latest_for_service`, `restart_history_for_service`); `ServiceRepository.record_restart` и `sync_statuses`.
- `application/incident_queue.py` (`IncidentQueue` — сессия на операцию), `application/incident_processor.py` (`IncidentProcessor` + `WORKER_ID` + совместимая `process_incident`), `application/debounced_reindexer.py` (`DebouncedReindexer`, `rebuild_rag_index`), `application/worker_runner.py` (`run_once`/`run_loop`), `application/knowledge.py` (`save_incident_knowledge`).
- `ai/worker.py` разгружен до CLI-точки входа (argparse, Sentry, вызов run_once/run_loop) и совместимых реэкспортов для тестов/скриптов.
- `ai/tools.py` больше не содержит SQL: использует `ServiceRepository`/`IncidentRepository`, `ALLOW_RESTART_SERVICES` читает через `SettingsStore`.
- Типизированный доступ к настройкам: `SettingsStore.get_int/get_float/get_bool`; `ai/config.py`, `rag/config.py`, `ai/llm.py`, `runtime/supervisor.py` переведены на `SettingsStore` (runtime принимает store в конструктор для DI); `get_setting/env_flag` остаются совместимым фасадом `app_config`.
- Тесты: +`test_incident_queue.py`, `test_tools_repository.py`, +typed-getters в `test_settings_schema.py`; `pytest -q` → 61 passed.

## [2026-12-31] refactor | LLM-слой по модулям, infra-env в settings/env, SentryConfig
- `ai/llm.py` превращён в пакет `ai/llm/`: `types.py` (ChatResult/ChatModel/исключения), `breaker.py` (`CircuitBreaker`, alias `_CircuitBreaker`), `probe.py` (`build_headers`, `probe_llm`, `cached_llm_status`), `journal.py` (`LlmRequestJournal`: JSONL, редакция ключа, ротация), `client.py` (`LlmClient`: AsyncOpenAI, ретраи, breaker, внедряемый journal); `__init__.py` — совместимый фасад со всеми прежними именами.
- `settings/env.py`: хелперы служебных env (`get_env`, `env_truthy`, `is_testing_mode`) — для `DB_PATH`, `APP_ENV`/`APP_TESTING`, `SENTRY_*`; на них переведены `db/session.py`, `app_validation.py`, `alembic/env.py`, `ai/config.py` (DEEPSEEK_API_KEY fallback).
- `observability/config.py`: `SentryConfig` (`from_env`, `enabled`); `init_sentry(service, config=None)` и `sentry_enabled(config=None)` используют конфиг (DI для тестов).
- `web/security.py`, `run.py` читают `APP_TOKEN` через `SettingsStore` (без `get_setting`); оставшиеся `os.environ` — только инфраструктурные (PYTHONPATH, COMSPEC, протокол sitecustomize).
- Тесты: +`test_llm_and_env.py` (экспорт и классификация ошибок, журнал/ротация/редакция, env-хелперы, allowed hosts, SentryConfig); `pytest -q` → 66 passed.

## [2026-12-31] feat | Авто-инциденты, health-check, Telegram, расширения, Docker/EXE, i18n
- Авто-инциденты: `StatusReconciler` при переходе online→errored создаёт pending-инцидент (cooldown `AUTO_INCIDENT_COOLDOWN`) и уведомляет Telegram; `ServiceHealthMonitor` опрашивает `health_url` внешних сервисов (`mode=external`), после `SERVICE_HEALTH_FAILURES` неудач → `offline` + инцидент, при восстановлении → `online`.
- Внешние сервисы: `services.mode` (`managed|external`), `services.health_url`; миграция `0005_service_mode_health` + `_ensure_columns`; `ServiceCatalog` валидирует режим/URL, не регистрирует external в ProcessManager; `ProcessService` запрещает действия над external; UI-форма сервиса содержит режим и health URL.
- Telegram (`application/notifications.py`): `TELEGRAM_ENABLED/CHAT_ID/BOT_TOKEN` (токен секретный, отдельное поле/очистка как API-ключи), события: инцидент создан/разобран/ошибка, сервис down/up; `POST /api/telegram/test` + кнопка проверки в /settings.
- Расширения: `ai/tools.py` → пакет `ai/tools/` (один инструмент — один файл, `registry.py` с автопоиском встроенных + внешних каталогов `ai_tools/`/`ai/tools/`/`cwd/ai_tools`), `plugins/` также подхватывает внешние `plugins/` рядом с exe/cwd; `discover_tools(force=True)`/`discover_plugins(force=True)` в lifespan и worker.
- Пути/сборка: `app_paths.py` (`APP_DIR` рядом с exe / корень проекта, `RESOURCE_DIR`), `ensure_runtime_dirs()`, `.env` создаётся с умолчаниями при старте (`SettingsStore.ensure_file`), `PyInstaller` spec (onefile + icon), `Dockerfile`/`docker-compose.yml`/`.dockerignore`, `scripts/install_tools.py/.ps1`, CI/build/pages workflows, `mkdocs.yml`, `docs/index.md`, `assets/icon.ico` + `web/static/favicon.*`.
- Логи: `sitecustomize` маршрутизирует WARNING/INFO/DEBUG из stderr в out.log, ERROR/CRITICAL остаются в err.log; трейсбек наследует ERROR; UI логов — кнопка «Копировать», пауза перерисовки при выделении, хвост 200/100 строк с меткой.
- UI: RU/EN переключатель в шапке (`/lang/{ru|en}` cookie, `web/i18n.py`, `t()`/`tr()`), favicon; заготовки переводов основных страниц.
- Тесты: +`test_fake_services.py` (WARNING→out.log, crash-логи), `test_monitoring_and_telegram.py` (external/health/авто-инциденты/Telegram/внешние tool+plugin), +i18n/ensure_file/telegram-настройки; `pytest -q` → 75 passed. Восстановлены корневые `knowledge/*.md` под stable golden set; `tests/fake_services/` (3 сервиса).

## [2026-12-31] fix/feat | DeepSeek token, относительные пути, push-клиент, документация, логи
- DeepSeek: `read_deepseek_api_key()` — приоритет `LLM_DEEPSEEK_API_KEY`/`DEEPSEEK_API_KEY` → `~/.deepseek-token`; `AiConfig` и `/api/settings` используют его; при `LLM_PROVIDER=deepseek` применяются только `LLM_DEEPSEEK_*` (старые `LLM_EXTERNAL_*` не используются).
- Пути: `resolve_app_path()` (относительные от `APP_DIR`) для RAG-каталогов, `AI_REQUESTS_LOG`, `LOGS_DIR`, `LLAMA_*`; дефолты `RAG_KNOWLEDGE_DIR=knowledge`, `RAG_INDEX_DIR=data/index`; `RagConfig` при недоступном/старом абсолютном пути (PermissionError/нет родителя) откатывается на локальные каталоги (исправлены WinError 5 в RAG eval/search).
- Инциденты: промежуточные retry больше не создают дубли `ai_analyses` (только финальный failed/done), страница показывает последний отчёт; `POST /api/incidents/{id}/retry` + кнопка «Запустить анализ заново» (сброс failed→pending, очистка старых анализов).
- Документация: `/documentation` + `/documentation/{file}` (markdown-рендер `docs/`, CSS для код-блоков/таблиц), пункт меню «Документация», favicon.
- Push-сервисы: режим `mode=push` (`SERVICE_HEARTBEAT_TTL`), `HeartbeatService`, `POST /api/heartbeat` и `/api/services/<name>/heartbeat`; приём логов `POST /api/services/<name>/logs` (`LogIngestService`, ERROR/CRITICAL→err.log, остальное→out.log); единый `manager_client.py` (`ManagerClient.from_env().start()` — heartbeat с threads/memory + stderr→менеджер), тестовый `tests/fake_services/fake_push.py`.
- Прочее: логи managed-процесса обнуляются при старте (`open("w")`); SQLAdmin sidebar тёмный; `markdown` добавлен в requirements; тесты +`test_push_client.py`, retry/push/logs; `pytest -q` → 82 passed.

## [2026-12-31] feat | Авто-инциденты по err.log (окно 60 с, объединение, фильтр по времени)
- `application/log_incident_watcher.py`: фоновый watcher читает `logs/<service>.err.log` (JSONL), собирает ERROR/CRITICAL в окно `LOG_INCIDENT_WINDOW_SECONDS` (default 60 с), объединяет строки в один `pending`-инцидент (сводка: счётчик + первые 15 строк) и уведомляет Telegram.
- Фильтр дублей: перед созданием сравнивает время последней ошибки окна с `created_at` последнего инцидента сервиса; если ошибка старее/равна — инцидент не создаётся (offset файла при этом сохраняется).
- Настройки `LOG_INCIDENT_ENABLED` (default 1), `LOG_INCIDENT_WINDOW_SECONDS` (default 60); watcher стартует/останавливается в lifespan `web/factory.py`; `pytest -q` → 84 passed.
- Тесты: `tests/test_log_incident_watcher.py` (объединение окна, фильтр WARNING, stale/fresh по времени, disabled).

## [2026-12-31] fix/feat | UI режимов, push-статистика, RAG eval/отзывчивость, exe/MkDocs, документация
- Документация: убраны упоминания «Неделя»/учебного плана из README/AGENTS/docs/requirements/ecosystem; `.opencode/wiki/architecture.md` переписан под фактическую архитектуру (3 режима, плагины, AI Worker, RAG, наблюдаемость, exe/MkDocs).
- Иконки: `scripts/make_icons.py` и `favicon.svg` используют латинские `MC` (нет tofu «??» без кириллического шрифта), `assets/icon.ico/png` и `web/static/favicon.*` перегенерированы.
- Сервисы: форма зависит от режима (managed — путь/логирование/команда/автозапуск; external — только health_url; push — только имя); `ServiceCatalog` очищает неподходящие поля; у external/push нет кнопок процесса/сбора логов.
- Push-статистика: `ProcessService.list_processes()` добавляет виртуальные строки external/push, парсит `heartbeat_payload` (CPU, память, PID, потоки, время heartbeat) и отдаёт в `GET /api/processes`; UI показывает режим и статистику; заголовок «Процессы» без привязки к pm2.
- UI: поле сводки инцидента `resize:none`, таблица инцидентов в `.table-scroll` (прокрутка как у логов); SQLAdmin — своя `base.html` с `data-bs-theme=dark` и тёмными кнопками/карточками/синей боковой панелью в стиле консоли.
- RAG: `Embedder`/`Reranker` сначала грузят модели с `local_files_only=True` (устранён зависший старт оценки на 2% из-за HF 429/сети), `rag_eval` прогревает модели с прогрессом 3–4%, `evaluate` отдаёт GIL; `JobManager` запускает фоновые задачи с пониженным приоритетом (`runtime/priority.py`).
- `manager_client.py`: диагностика в исходный stderr (исправлена рекурсия через перехватчик), троттлинг повторных ошибок (60 с), backoff при недоступном менеджере, timeout 5 с.
- Упаковка/сайт: `scripts/build_exe.py`/`.ps1` (PyInstaller onefile + zip с docs/knowledge/manager_client, автоген иконок), `scripts/push_docs.py`/`.ps1` (MkDocs build/gh-deploy), `requirements-docs.txt`; workflow pages включает Pages (`enablement: true`), build-exe использует скрипт.
- Тесты: +проверка push-статистики в `/api/processes` и backoff клиента; `pytest -q` → 85 passed.

## [2026-12-31] fix | Push CPU/память, логи через logging, live-обновление инцидентов
- `manager_client.process_memory_mb()`: исправлены ctypes argtypes/restype для `GetProcessMemoryInfo` (64-битный pseudo-handle) — раньше возвращал 0.0; добавлен `process_cpu_times()` и расчёт `cpu` % в `collect_stats()` (heartbeat теперь несёт `cpu`, `memory_mb`, `threads`, `pid`).
- `manager_client.redirect_stderr()`: подключает уже существующие `logging.StreamHandler` (кроме FileHandler) с сохранением уровня `record.levelname` и восстановлением в `stop()`; раньше ConsoleHandler, созданный до `start()`, писал мимо менеджера. Копия `manager_client.py` обновлена в `C:\git\server\sAuth`.
- Дашборд: список инцидентов обновляется каждые 3 с через `/api/incidents?limit=20` без перезагрузки (сигнатура против лишних перерисовок).
- Тесты: +`test_manager_client_forwards_existing_logging_handlers`, `test_process_memory_and_cpu_helpers`; `pytest -q` → 87 passed.



## [2026-12-31] feat | manager-client как отдельный пакет (wheel)
- `manager_client.py` перенесён в `client/manager_client.py` + `client/pyproject.toml` (dist `manager-client`, zero-dependency, Python 3.9+); в heartbeat добавлен `client_version`.
- `scripts/build_exe.py` собирает wheel в `dist/client/` и кладёт его в `manager_services-windows.zip`; добавлен `scripts/build_client.bat`; автоустановка зависимостей сборки работает и в uv-venv без pip.
- CI (`build-exe.yml`): версия клиента синхронизируется с релизом (`vX.Y.Z` / `0.5.<run_number>`), wheel публикуется артефактом `manager-client` и прикладывается к GitHub Release рядом с zip; `ci.yml` собирает wheel и делает smoke-тест в чистом venv.
- sAuth переведён на wheel: пакет установлен в общий `server-venv-x64`, локальный `C:\git\server\sAuth\manager_client.py` удалён.
- Тесты: `pytest -q` → 87 passed; wheel установлен и импортирован на Python 3.9.


## [2026-12-31] chore | tools/ в отдельном релизе tools-v1
- scripts/publish_tools.py/.bat: упаковка 	ools/llama.cpp и 	ools/prometheus в zip и загрузка в GitHub Release 	ools-v1 (токен из env или git credential); llama.cpp.zip (28.8 МБ) и prometheus.zip (110.5 МБ) опубликованы.
- scripts/install_tools.py: RELEASE_BASE переведён на тег 	ools-v1; _extract разворачивает единственную верхнюю папку архива (llama.cpp/, prometheus/), чтобы бинарники ложились в 	ools/<name>/.
- 	ools/ остаётся в .gitignore; knowledge/sAuth/ исключена из git как производственные данные.


## [2026-12-31] feat | ротируемые логи FastAPI/uvicorn (logs/manager.log)
- pp_logging.py: RotatingFileHandler для logs/manager.log (10 МБ × 5 архивов по умолчанию; MANAGER_LOG_MAX_BYTES/MANAGER_LOG_BACKUP_COUNT) + консоль; подключает логгеры uvicorn/uvicorn.error/uvicorn.access и root, подавляет дубли, идемпотентно.
- 
un.py: setup_manager_logging(args.log_level, color=args.color) до старта, uvicorn.run(..., log_config=None); web/app.py настраивает логи и при прямом запуске через uvicorn (в тестах пропуск).
- Тесты: +	ests/test_app_logging.py (ротация, запись uvicorn/access и app-логов, идемпотентность); pytest -q → 89 passed.


## [2027-01-01] feat | тяжёлые плагины в отдельном plugin_worker + лимит CPU-потоков RAG
- Plugin.execution: 	hread (по умолчанию) / process (постоянный plugin_worker) / service (резерв); 
ag_index, 
ag_search, 
ag_eval переведены на process; metadata отдаёт execution, в UI бейдж.
- pplication/plugin_worker.py — managed-процесс супервизора (CORE_PROCESSES, логи logs/plugin_worker.*), локальный HTTP 127.0.0.1:8765: POST /jobs, GET /jobs/<id>, GET /health; очередь, прогресс, ошибки не роняют воркер; модели RAG кэшируются между запусками; актуальные настройки передаются в job payload.
- pplication/plugin_process.py — PluginProcessExecutor: ленивый старт воркера через супервизор, ожидание /health, поллинг прогресса в JobManager, ошибки/потеря задачи; PluginRunner для process-плагинов применяет invalidate_rag_after/
estart_worker_after в веб-процессе.
- 
ag/runtime.py + настройка RAG_CPU_THREADS (по умолчанию 2, 0 — авто): env OMP/MKL/OpenBLAS + 	orch.set_num_threads; вызывается в Embedder/Reranker, plugin_worker и ai_worker.
- SettingsService _start_reindex идёт через PluginRunner (переиндексация тоже в воркере).
- Тесты: +	ests/test_plugin_process.py (реальный воркер/прогресс/ошибки, маршрутизация runner, service-режим, лимит потоков); pytest -q → 93 passed.


## [2027-01-01] docs | инструкции и примеры для пользовательских плагинов и AI-инструментов
- plugins/README.md + _example_plugin.py (не автозагружается из-за _): как писать плагин, параметры/прогресс, execution=thread/process/service, ограничения и безопасность.
- i_tools/README.md + _example_tool.py (read-only пример AgentTool): контракт инструмента, ToolContext, безопасность, отладка.
- scripts/build_exe.py кладёт README и примеры в dist/manager_services-windows/plugins/ и i_tools/ рядом с exe (zip тоже).
- Тесты: +	ests/test_examples.py; pytest -q → 96 passed.


## [2027-01-01] feat | таймаут и изоляция AI-инструментов + устойчивость push-heartbeat
- `TOOL_CALL_TIMEOUT` (по умолчанию 60 с) + `asyncio.wait_for` на вызов инструмента в `ai/agent.py`; таймаут возвращается LLM как JSON-ошибка, общий `LLM_TOTAL_TIMEOUT` учитывается в остатке бюджета.
- Внешние инструменты из `ai_tools/` по умолчанию `isolation="process"`: запуск в отдельном процессе `ai/tool_runner.py` (в exe — `--tool-runner`), жёсткий kill по таймауту, собственный `AsyncSession`/ToolContext (`ctx.rag=None`); можно явно `isolation="inprocess"`. Синхронный блокирующий код внешнего tool больше не вешает event loop AI Worker.
- Push: приём логов `POST /api/services/<name>/logs` пишет файл через `asyncio.to_thread` (не блокирует event loop); `HeartbeatService` обновляет уже загруженный сервис (`ServiceRepository.apply_heartbeat`) — один SELECT вместо двух.
- Тесты: +`tests/test_tool_timeout.py` (async timeout, изолированный процесс, kill синхронного зависания), +`tests/test_push_load.py` (9 push-сервисов одновременно); `pytest -q` → 100 passed.


## [2027-01-01] feat | фильтр INFO-логов push и упрощённый запуск manager_client
- Настройка менеджера `PUSH_LOG_MIN_LEVEL` (select, по умолчанию `ERROR`): `LogIngestService` отбрасывает логи push-сервисов ниже порога и возвращает `{"skipped": true}`; managed-сервисы не затрагиваются. WARN/FATAL нормализуются.
- `manager_client`: `min_log_level` (по умолчанию `ERROR`, env `MANAGER_LOG_LEVEL`) — INFO/WARNING не отправляются, пока порог не понижен; фильтрация в `send_log` (штатно возвращает True). Новый `auto_install()` для `settings.py`: идемпотентный, no-op в тестах (`APP_ENV=test`/`PYTEST_CURRENT_TEST`) и при `MANAGER_CLIENT_DISABLED=1`/`MANAGER_CLIENT_ENABLED=0`; `install()` идемпотентен по ключу процесса/URL/сервиса и принимает `transport`/`min_log_level`/`forward_stderr`/`tee`.
- Документация: `client/README.md`, `docs/04-services-and-logs.md`, `README.md`; тесты обновлены (+фильтр уровней, `install`/`auto_install`, порог сервера через env); `pytest -q` → 102 passed.


## [2027-01-01] feat | расширенная статистика heartbeat push-сервисов
- `manager_client` в heartbeat добавляет `hostname`, `python_version`, `peak_memory_mb`, `uptime_seconds`, `handles` (Windows handles / Unix fd); `process_memory_stats()` отдаёт текущую и пиковую память; `process_uptime_seconds()`; `process_handle_count()`.
- `extra_provider` (в `ManagerClient`/`from_env`/`install`/`auto_install`) — функция без аргументов, возвращающая dict с доменными метриками (`queue`, `rps`, `active_requests`, ...), вызывается на каждом heartbeat; ошибки провайдера не ломают heartbeat; явный `extra` перекрывает поля провайдера.
- `ProcessService._virtual_process`: в note добавлены `host:` и `handles:`; `uptime_seconds` теперь реально приходит от клиента и отображается в таблице процессов.
- Документация: `client/README.md`, `docs/04-services-and-logs.md`; тесты: +проверки новых полей и `extra_provider`; `pytest -q` → 103 passed.


## [2027-01-01] feat | запрос снимка последних логов у push-клиента при ошибке/инциденте
- `application/diagnostics.py`: `DiagnosticsBroker` (in-memory, TTL 120 с) — запрос `{id, lines}` для сервиса; `LogIngestService.append` при ERROR/CRITICAL создаёт запрос и возвращает `diagnostics` в ответе `/logs`; `HeartbeatService.record` добавляет ожидающий `diagnostics` в ответ `/api/heartbeat`; `IncidentService.create` запрашивает снимок для push-сервиса.
- `manager_client`: кольцевой буфер последних логов (все уровни, включая отфильтрованные INFO/WARNING; `recent_log_lines` / `MANAGER_LOG_BUFFER_LINES`, по умолчанию 200); `send_log` и `send_heartbeat` обрабатывают `diagnostics` в ответе и автоматически отправляют `POST /api/services/<name>/diagnostics` со снимком; `send_log` передаёт `ts`, буфер содержит последние записи.
- Сервер: новый endpoint `POST /api/services/<name>/diagnostics`, `LogIngestService.save_snapshot` пишет `logs/<name>.snapshot.log` атомарно; `safe_log_path` поддерживает stream `snapshot`; `_read_logs` (`get_recent_logs`) читает out/err/snapshot, сортирует по ts и убирает дубли; default `min_level=INFO`, enum включает DEBUG.
- Тесты: +`tests/test_push_diagnostics.py` (снимок по ответу на ERROR и heartbeat, серверный снимок/дедуп/сортировка, heartbeat diagnostics); `pytest -q` → 107 passed.


## [2027-01-01] fix/feat | UTC→локальное время инцидентов, базовые тестовые инциденты с логом ошибки, plugin_worker по умолчанию
- Время инцидентов: SQLite отдаёт naive UTC из `DateTime(timezone=True)` → `web/serializers.py` (`_as_utc`, `iso` с `+00:00`, `fmt_dt` в локальном поясе) и JS `fmtIncidentDate` (`new Date(iso)`); теперь «Создан» совпадает с часами машины.
- `ai/presets.py`: `TEST_INCIDENTS` (сервис, сводка, `log_level`/`log_message`) + `list_test_scenarios`/`get_test_scenario`; `INCIDENT_PRESETS`/`PRESET_TITLES` сохранены. `application/test_incidents.py`: JSONL-запись ошибки в `logs/<service>.err.log` (`source: test_incident`). `IncidentService.create_test` + `POST /api/incidents/test`, `GET /api/test-incidents`; сервис создаётся автоматически (`push`), а `LogIncidentWatcher` пропускает синтетические записи. Подсказки сервиса всегда включают базовые сценарии; UI — выбор сценария + необязательный сервис.
- `plugin_worker`: автозапуск в `ProcessSupervisor.autostart` при `AUTOSTART_WORKER` (плюс ленивый старт остался), пометка в статусе; имя зарезервировано в `RESERVED_SERVICE_NAMES` и `ProcessService.CORE_PROCESSES`; кнопки start/stop/restart — ручное управление.
- Документация: `docs/03`, `docs/04`, `docs/07`, `docs/09`. Тесты: +`tests/test_test_incidents.py`; `pytest -q` → 113 passed.

## [2027-01-01] feat | локализация инструментов, динамический каталог инструментов в промпте, промпты и Telegram-шаблоны в настройках
- Инструменты агента: `AgentTool.description_en`/`param_descriptions_en`/`parameters_en`, локализованные `schema(lang)`/`metadata(lang)`; встроенные инструменты получили EN-описания и описания параметров; `/tools` и `GET /api/tools?lang=` следуют языку интерфейса (fallback на RU для внешних инструментов без перевода).
- Динамический промпт: `ai/prompts.py` подставляет в системный промпт реально доступные LLM инструменты (`{tools}` — количество, имена, категории, описания, параметры; `{tool_count}`); если `{tools}` не указан, каталог добавляется в конец; выключенные инструменты (`enabled(ctx)=False`, например `restart_service` при `ALLOW_RESTART=0`) в модель не передаются.
- Настройки промптов: `AGENT_SYSTEM_PROMPT`, `AGENT_INCIDENT_PROMPT` (тип `text`, многострочные поля в `.env` как JSON-строки), `AGENT_TOOL_LANGUAGE` (`ru`/`en`); пустое значение → дефолт; на `/settings` кнопка «Сбросить по умолчанию» для текстовых полей. Дефолты вынесены в `settings/prompt_defaults.py`, чтобы избежать цикла `settings.schema → ai`.
- Telegram: `TELEGRAM_PARSE_MODE` (`plain`/`HTML`/`MarkdownV2`) и шаблоны `TELEGRAM_TEMPLATE_INCIDENT_CREATED/DONE/FAILED/SERVICE_STATUS` с плейсхолдерами; значения экранируются под выбранный parse_mode, `parse_mode` передаётся в Bot API; дефолты — `settings/telegram_defaults.py`.
- Документация: `docs/06`, `docs/08`, `docs/09`, `ai_tools/README.md`, `ai_tools/_example_tool.py`. Тесты: +`tests/test_tools_localization_and_prompts.py`, `tests/test_telegram_templates.py`; `pytest -q` → 129 passed.

## [2027-01-01] fix | автоповтор failed-инцидентов после ошибок LLM (401/недоступность)
- Причина «висящих» #9–#11: LLM отвечала 401 (`LlmClientError`, неверный ключ), а `IncidentProcessor` помечал такие инциденты `failed` без повторов; после смены ключа/провайдера старые failed никто не возвращал в очередь.
- `IncidentRepository.requeue_failed_llm(include_rejected=True)` + `IncidentQueue.requeue_failed_llm`: возвращает `failed` с `last_error LIKE 'LLM unavailable%'`/`'LLM request rejected%'` в `pending` (`attempts=0`, старые анализы удаляются). AI Worker вызывает его при старте (`run_once`/`run_loop`, оба типа ошибок — перезапуск после смены настроек/ключа) и в цикле после успешного разбора или при `probe_llm()==True` (только `LLM unavailable`).
- `application/incident_processor.py`: убран двойной префикс `LLM request rejected: LLM request rejected: ...`.
- Инциденты #9–#11 возвращены в очередь через существующий `POST /api/incidents/{id}/retry` и разобраны AI Worker (`done`).
- Тесты: +`test_requeue_failed_llm_recovers_only_llm_errors`, проверка отсутствия двойного префикса; `docs/06` обновлён.

## [2027-01-01] fix | границы чанков RAG (не разрезать слова/строки)
- `rag/chunking.py`: `_window` раньше начинал следующее окно как `end - overlap` без выравнивания, из-за чего чанк мог начинаться с середины слова (в `chunks.jsonl` встречалось `зов, ...`); конец окна искался только по пробелу. Теперь `_find_end` выбирает границу по переносу строки → концу предложения → пробелу (во второй половине окна), а `_next_start` выравнивает начало по границе слова (при необходимости отступая к началу слова); для длинных слов без пробелов остаётся жёсткий рез, для `overlap >= size` цикл защищён от зацикливания.
- Тесты: +`tests/test_rag_chunking.py` (слова/строки не режутся, перекрытие сохраняется, инцидентный текст, overlap=0/большой, длинное слово); документация `docs/05-rag.md` обновлена; индекс пересобран.

## [2027-01-02] docs | жизненные циклы external/push и выбор режима
- `docs/01-architecture.md`: добавлены диаграммы «Жизненный цикл external-сервиса» и «Жизненный цикл push-сервиса» (health-check, heartbeat/TTL, логи/диагностика, инциденты), раздел «Как выбрать режим» (managed как SPOF, pm2 не режим, а бэкенд, смешивание режимов).
- `docs/04-services-and-logs.md`: краткая подсказка по выбору режима со ссылкой на диаграммы; `.opencode/wiki/architecture.md` синхронизирована.

## [2027-01-02] feat | ручной запуск инструментов агента на /tools
- `application/tool_catalog.py`: `ToolCatalog.run_tool(name, params, session)` — валидация и приведение параметров по JSON-схеме (`_validate_params`/`_coerce_value`), проверка `enabled(ctx)`, ленивая загрузка RAG для инструментов с `requires_rag`, вызов через `ai.agent._call_tool` (таймаут `TOOL_CALL_TIMEOUT`, внешние — в изолированном процессе); ошибки выполнения возвращаются как `ok: false`.
- `web/routers/tools.py`: `POST /api/tools/{name}/run` (тело `{params}`), аудит `tool.run`; `web/schemas.py`: `ToolRunRequest`.
- `web/templates/tools.html`: панель «Выполнить инструмент» (выбор инструмента, динамические поля по схеме: текст/число/флаг/enum/JSON, результат, статус) + кнопка «Выполнить» в карточках; i18n RU/EN.
- `ai/tools/base.py`: атрибут `requires_rag`; у `search_similar_incidents` = True.
- Документация: `docs/03`, `docs/06`, `docs/09`; тесты: `tests/test_tool_run_api.py`; OpenAPI-контракт дополнен.

## [2027-01-02] feat | управление push-сервисами по имени: windows_service / systemd / pm2
- `runtime/service_control.py`: `ServiceController` (и глобальный `get_service_controller()`) — `windows_service` (`sc.exe stop/start/query`, ожидание STOPPED/RUNNING до 15 с по числовому STATE, коды 1056/1062 = уже запущена/остановлена), `systemd` (`systemctl start/stop/restart`), `pm2` (проверка наличия в `by_name()`, затем `Pm2Backend.action`); команды без shell, `validate_control_target` (не пусто, ≤ 200, без управляющих символов и ведущего `-`); ошибки/недоступность бэкенда → `ok:false`.
- Модель/БД: `Service.control_type` (`none|windows_service|systemd|pm2`), `control_target`, `last_control_at`; миграция `0007_service_control`, `_ensure_columns`; сериализатор и API-схемы (`ServiceCreate/Update` поля `control_type`/`control_target`). `ServiceCatalog` валидирует (управление только для `push`, при `control_type!=none` обязателен `control_target`; смена режима/`none` сбрасывает цель).
- `ProcessService.perform_action`: для push с настроенным управлением — `_perform_control_action` через контроллер (`asyncio.to_thread`), аудит `process.action` с `method`, при успехе `sync_process_status` (`mark_control=True` → `last_control_at`; `restart` → `restart_history`); для external/push без управления по-прежнему 400. Виртуальная строка `/api/processes` получила `control_type`, `control_target`, `controllable`, `note: control: ...`.
- Health-монитор: `status=stopped` не считается offline; настройка `SERVICE_CONTROL_GRACE` (float, default 120) — окно тишины после ручного start/restart, затем обычная TTL-логика.
- UI: в модальном окне push-сервиса — блок «Управление по имени» (`svc-control-type`, `svc-control-target`), кнопки ▶/■/↻ для controlled push в таблицах процессов и сервисов, пометка `control:`; документация `docs/01`, `docs/03`, `docs/04`, `docs/08`, `docs/09`; тесты `tests/test_service_control.py`, обновлён `test_settings_schema.py`; `pytest -q` → 145 passed.

## [2027-01-02] feat | PID adopt локального push-сервиса
- `manager_client`: heartbeat теперь несёт `process_start_time` (Unix-секунды; WinAPI GetProcessTimes / Linux `/proc/<pid>/stat` + btime) и `executable` (WinAPI QueryFullProcessImageNameW / `/proc/self/exe`); публичные `process_start_time()`/`process_executable()`.
- `runtime/service_control.py`: `control_type=pid` — `query_process_identity(pid)` (WinAPI OpenProcess/GetProcessTimes/QueryFullProcessImageNameW, Linux `/proc`), `terminate_process(pid)` (Windows `taskkill /T /F` + ожидание, Unix SIGTERM→SIGKILL), `build_pid_launch(name, source_path, start_command)`. Перед stop/restart сверяются hostname с машиной менеджера, время старта (±1 с) и исполняемый файл из heartbeat; при несовпадении (PID переиспользован/другой процесс) или отсутствии identity-полей (старый клиент) действие отменяется. stop завершает процесс; start/restart запускают команду в отсоединённом режиме (`DETACHED_PROCESS`/`start_new_session`, `SERVICE_NAME`, логи `logs/<name>.{out,err}.log`), без команды — отказ (кроме stop). Для start при отсутствии pid/процесса — запуск; повторный start уже запущенного — без дубля; restart при mismatch отменяется.
- Модель/каталог/UI: `ServiceCatalog` разрешает `control_type=pid` только с пустым `control_target` и хранит `source_path`/`start_command` для `push+pid` (для других push — очищает); UI показывает для `pid` поля пути/команды, option `pid`, пометка `control: pid (adopt)`. `ProcessService` передаёт в контроллер `heartbeat` (из `heartbeat_payload`) и `launch` (через `build_pid_launch`) для pid; `_is_controlled_push`/виртуальная строка учитывают pid без target.
- Документация: `docs/01`, `docs/03`, `docs/04`, `docs/09`, `docs/10`, `client/README.md`; тесты: +идентичность клиент/сервер, `build_pid_launch`, stop/restart/start и отказы pid-контроллера, catalog/ProcessService для pid, поля heartbeat; `pytest -q` → 150 passed.

## [2027-01-02] fix | PID adopt: первый запуск со старым heartbeat без идентичности
- Причина ошибки «heartbeat не содержит идентичности процесса» на первом запуске: в `heartbeat_payload` сохранялся старый heartbeat `manager-client 0.1.0` с `pid` (процесс уже не запущен), но без `process_start_time`/`executable` — контроллер отказывал даже для `start`.
- `runtime/service_control.py`: при отсутствии полей идентичности проверяется только наличие локального PID (`_local_pid_state`): если PID нет — `stop` идемпотентно успешен, `start`/`restart` запускают процесс; если PID существует — отказ без убийства/дублирования (нужно обновить клиент или остановить вручную). Остальные проверки (hostname/start_time/executable) без изменений.
- `manager-client` версия 0.2.0 (новые поля heartbeat), собран wheel `dist/client/manager_client-0.2.0-py3-none-any.whl`; документация `docs/04`, `docs/09`, `client/README.md` обновлена; тесты расширены; `pytest -q` → 150 passed.

## [2027-01-02] fix | PID adopt: JSONL-логи локального запуска, без окна консоли и дублей
- Причина: `_start_pid_process` запускал процесс с `DETACHED_PROCESS` и перенаправлял raw stdout/stderr прямо в `logs/<name>.out.log`/`.err.log` (JSONL-файлы менеджера) → в `sAuth.err.log` raw-строки вперемешку с JSONL, а окно консоли (создаваемое `os.system("title ...")` при отсутствии консоли) было пустым.
- `runtime/service_control.py`: для Python-команд (`python*.exe`) в окружение добавляются `PYTHONPATH=<supervisor>`, `PROJECT_ROOT`, `MANAGER_CLIENT_STDIO_SUPERVISED=1`; stdout/stderr открываются на `w` и структурируются `supervisor/sitecustomize.py` в JSONL (`out.log`/`err.log`, INFO/WARNING → out, ERROR/CRITICAL → err), старые raw-строки очищаются при старте. Для нативных exe raw-потоки идут в `logs/<name>.stdio.{out,err}.log`, не засоряя JSONL. На Windows `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` вместо `DETACHED_PROCESS` — фоновый процесс без окна консоли, не привязан к Job Object.
- `client/manager_client.py` 0.2.1: при `MANAGER_CLIENT_STDIO_SUPERVISED=1` `redirect_stderr()` — no-op (логи уже пишутся в JSONL через sitecustomize; нет дублей ERROR/CRITICAL через HTTP). Пересобран wheel `dist/client/manager_client-0.2.1-py3-none-any.whl`; документация `docs/04`, `docs/09`, `client/README.md`; тесты: supervised-флаг, env/логи PID-запуска, нативный exe; `pytest -q` → 151 passed.

## [2027-01-02] feat | настройка PID_LAUNCH_LOG_MODE: ошибки через push + снимок контекста
- Настройка `PID_LAUNCH_LOG_MODE` (select, default `push_errors`, группа monitoring): `push_errors` — для Python-сервиса, запущенного через `control_type=pid`, manager-client перехватывает stderr, в `logs/<name>.err.log` по HTTP уходят только ERROR/CRITICAL (инциденты), INFO/WARNING остаются в кольцевом буфере и приходят снимком `snapshot.log` при ошибке/инциденте (контекст для AI), raw-потоки в `logs/<name>.stdio.{out,err}.log`; `all_jsonl` — прежний режим sitecustomize (все JSONL в out/err.log, `MANAGER_CLIENT_STDIO_SUPERVISED=1`).
- `runtime/service_control.py`: `_start_pid_process` выбирает режим по настройке; при `push_errors` снимает `MANAGER_CLIENT_STDIO_SUPERVISED` и не подмешивает `PYTHONPATH=supervisor`; `ServiceController` принимает `settings_store`. Для нативных exe — всегда `stdio.*`.
- Документация: `docs/04`, `docs/08`, `docs/09`; тесты: default push_errors (stdio-файлы, без supervised), all_jsonl, снимок контекста INFO/WARNING/ERROR в `ManagerClient`; `pytest -q` → 153 passed.

## [2027-01-02] fix | ротация raw stdio PID-запуска и ремонт NUL в JSONL-логах
- NUL-байты в начале `logs/sAuth.err.log` — следствие гонки truncate/записи (старый процесс держал handle открытым, новый/менеджер обрезал файл до 0; запись с прежнего offset оставила «дыру» из `\x00`). Исправлено: `LogIngestService` при первом append в файл с NUL в начале переписывает файл без NUL (`_repair_nul_log`); `LogIncidentWatcher`, `get_recent_logs`, `read_log_tail` дополнительно игнорируют/удаляют NUL; текущий `logs/sAuth.err.log` почищен вручную.
- Ротация raw-логов: `supervisor/stdio_rotate.py` (`RotatingTextWriter`, потокобезопасный, бинарная запись, ротация `.1…N`), `supervisor/sitecustomize.py` режим `SUPERVISOR_STDIO_MODE=raw_rotate` с путями/лимитами из env. `runtime/service_control.py` для Python PID-запуска в `push_errors` подключает этот режим (`PYTHONPATH=supervisor`, `SUPERVISOR_STDIO_*`), отдаёт OS-потоки в `DEVNULL`, чистит файлы/архивы на старте; менеджер не держит handle, процессы переживают перезапуск менеджера. Для нативных exe — прежнее перенаправление в `stdio.*` (без ротации).
- Настройки `PID_STDIO_LOG_MAX_BYTES` (int, default 5242880, allow_zero) и `PID_STDIO_LOG_BACKUP_COUNT` (int, default 2, allow_zero) в группе monitoring; `docs/04`, `docs/08`, вики; тесты: ротация через реальный subprocess sitecustomize, env/DEVNULL PID-запуска, ремонт NUL; `pytest -q` → 155 passed.

## [2027-01-02] feat | установка/удаление manager_services как службы ОС (Windows WinSW + Linux systemd)
- `installer/`: `common.py` (LaunchSpec/ServiceSpec, `resolve_launch` для исходников/`.venv`/frozen exe, `run_command`, `wait_for_health`, скачивание файлов), `windows.py` (`WindowsServiceBackend`: WinSW.NET462 v2.15.0 с проверкой SHA-256, XML-конфиг с `serviceaccount`/`allowservicelogon`, после `winsw install` пароль и блок `serviceaccount` из XML удаляются — учётные данные хранит SCM; `sc.exe query/start/stop/delete`, локальные коды состояний 1–7, переустановка через stop+uninstall, логи WinSW `logs/service/<name>.{out,err}.log` с ротацией 10 МБ × 5), `linux.py` (`LinuxServiceBackend`: unit `/etc/systemd/system/<name>.service`, `Type=simple`, `Restart=on-failure`, `TimeoutStopSec=30`, `KillMode=mixed`, `WantedBy=multi-user.target`, `User` из `SUDO_USER`/`--user`, journald, `systemctl daemon-reload/enable/start|restart/stop/disable`), `cli.py` + `__main__.py` (`run.py service install|uninstall|start|stop|restart|status`, `--name/--host/--port/--timeout/--exe/--no-start/--dry-run`; Windows `--account`/`--password-env`/`--winsw`, Linux `--user`/`--group`/`--unit-dir`).
- Технические решения: служба Windows работает от текущей учётной записи конкретной машины (динамически через `whoami`, пароль спрашивается при install или берётся из env; `--account LocalSystem` — без пароля), в XML после установки пароля нет; WinSW выбран хостом, чтобы SCM не зависел от распаковки PyInstaller onefile и мог штатно остановить дерево процессов (Ctrl+C → lifespan → `process_manager.shutdown()`, затем stop дерева). Linux-служба по умолчанию от `SUDO_USER`/текущего пользователя, установка через sudo; данные/логи при uninstall не удаляются. `installer` добавлен в hiddenimports `manager_services.spec`; `scripts/build_exe.py` кладёт `install_service.bat`/`uninstall_service.bat` в комплект рядом с exe; `.gitignore` — `data/service/`.
- Скрипты: `scripts/install_service.bat`, `scripts/uninstall_service.bat` (CRLF, вызывают exe рядом или `.venv\Scripts\python.exe run.py service ...`), `scripts/install_service.sh`, `scripts/uninstall_service.sh` (сами вызывают sudo). Документация: `docs/10-operations-and-troubleshooting.md` (раздел «Менеджер как служба ОС»), README, AGENTS.md; вики `architecture.md`.
- Тесты: `tests/test_manager_service.py` (18 тестов: XML/аккаунты/scrub пароля, install/reinstall/uninstall/status Windows с фейковым runner/sc.exe, dry-run, admin/hash-ошибки, unit-файл/quoting/экранирование `%`, install/uninstall/status Linux, sudo-user, CLI-парсеры); `pytest -q` → 173 passed.

## [2027-01-02] fix | самоповышение прав (UAC) для управления службой Windows
- `installer/windows.py`: `shell_execute_runas_wait(command, cwd=None)` — `ShellExecuteExW` с `lpVerb="runas"`, `SEE_MASK_NOCLOSEPROCESS|SEE_MASK_NOASYNC`, ожидание процесса и возврат его кода; ошибка 1223 (UAC отклонён) → понятное сообщение. На время запуска в env выставляется `MANAGER_SERVICE_ELEVATED_WAIT=1` (восстанавливается после запуска), чтобы дочернее окно администратора при ошибке не закрывалось мгновенно.
- `installer/cli.py`: для Windows-команд install/uninstall/start/stop/restart (кроме `install --dry-run` и `status`) при отсутствии прав администратора CLI перезапускает сам себя через UAC (`_elevated_command`: frozen exe / `python run.py service ...` / `python -m installer ...`), исходная консоль ждёт и печатает код возврата; в дочернем процессе ошибка/ненулевой код → пауза «Нажмите Enter…» (`_pause_if_elevated`). Защита от повторного UAC-цикла по env-флагу.
- Документация: `docs/10-operations-and-troubleshooting.md`; тесты: `_needs_elevation`, `_elevated_command` (source/frozen), автоповышение через мок `shell_execute_runas_wait`; `pytest -q` → 175 passed.

## [2027-01-02] feat | оконный кроссплатформенный режим (pywebview) + настройка логирования manager_client
- `desktop/`: `app.py` (pywebview-окно: splash/error HTML с кнопкой «Повторить», нативное меню Файл/Переход/Вид, горячие клавиши F5/Ctrl+R/Alt+←→/Alt+Home/F11/Ctrl+Shift+O, внешние ссылки и `window.open` в системный браузер, инъекция desktop-моста на каждой загрузке страницы, сохранение геометрии/максимизации/последнего пути в `data/desktop.json`, профиль cookies в `data/webview/`), `server.py` (`probe_manager` по `/health` + `X-Manager-Service: manager_services`, `bind_socket` со свободным портом, `ManagerServer` — uvicorn в фоновом потоке с pre-bound socket, `wait_ready` с cancel, штатный `stop` через `should_exit`/`force_exit`), `instance.py` (`InstanceLock` на `msvcrt`/`fcntl`, `ActivationServer` на localhost TCP, `activate_existing`), `state.py` (нормализация/атомарное сохранение), `console.py` (скрытие собственной консоли Windows у frozen-exe через `GetConsoleProcessList` <= 2; из cmd/PowerShell не трогает).
- Жизненный цикл: если менеджер уже отвечает на целевом адресе (служба ОС/другой процесс) — окно подключается и при закрытии его НЕ останавливает; иначе поднимает собственный сервер и при закрытии гасит (lifespan останавливает managed/worker/llama; push- и external-сервисы — отдельные программы/службы — не затрагиваются). Защита от гонки закрытия во время старта — `_backend_lock` + `_stop_event` + cancel в `wait_ready`. Повторный запуск desktop активирует существующее окно и выходит с 0.
- `run.py`: флаг `--desktop`/`--desktop-debug`; frozen exe без аргументов = desktop (один exe на CLI и окно); скрытие консоли только для frozen desktop; CLI/service/tool-runner без изменений. `web/routers/monitoring.py`: `/health` отдаёт заголовок `X-Manager-Service`. `app_logging.py`: консольный handler не создаётся при `sys.stderr is None` (pythonw/GUI). `manager_services.spec`: hiddenimports `desktop`, `web`, `webview`; datas `assets/icon.{png,ico}`. `.gitignore`: `data/desktop.json`, `data/desktop.lock`, `data/desktop.instance.json`, `data/webview/`. `requirements.txt`: `pywebview`.
- `client/manager_client.py` 0.2.2: `log_connection_errors` / `MANAGER_LOG_CONNECT_ERRORS=0` (полностью отключить диагностику недоступности менеджера), `error_log_interval` из env `MANAGER_LOG_ERROR_INTERVAL` (по умолчанию 60) и в `from_env`/`install`; backoff и восстановление связи без изменений.
- Документация: новый `docs/11-desktop.md` (+ mkdocs nav, docs/README, docs/02, docs/04, docs/09, docs/10, docs/index), `client/README.md`, `README.md`, `AGENTS.md`, вики `architecture.md`.
- Тесты: `tests/test_desktop.py` (state normalize/save/load/relative_path, probe наш/чужой, bind_socket, реальный uvicorn `ManagerServer` старт/health/stop, InstanceLock, ActivationServer/activate_existing, DesktopApp attach/own/error/persist/bridge); `tests/test_push_client.py` (+ отключение/троттлинг ошибок связи и env); реальный smoke: окно на Windows (WebView2) открывает дашборд, второй запуск активирует первый и выходит 0, WM_CLOSE штатно гасит сервер и процесс (lifespan shutdown).
- Гочи: pywebview WinForms принимает только `.ico` в `webview.start(icon=...)` (PNG даёт `System.ArgumentException` в GUI-потоке и код выхода `0xE0434352`); для GTK/Qt — `.png`. В frozen-сборке venv/exe может быть two-process launcher → закрывать окно пользователем (WM_CLOSE) для штатного lifespan-shutdown.
- Frozen exe: в `manager_services.spec` добавлен `aiosqlite` в hiddenimports — SQLAlchemy async-диалект делает `__import__("aiosqlite")` динамически, без hiddenimport exe падал на старте `ModuleNotFoundError: No module named 'aiosqlite'` (окно показывало error page). Также в spec — `collect_data_files("sqladmin")` (шаблоны/статика/переводы SQLAdmin: `PackageLoader` и `StaticFiles` иначе падали `ValueError: PackageLoader could not find templates/sqladmin`), `web`/`desktop`/`webview` в hiddenimports, datas `assets/icon.{png,ico}`.
- Проверка frozen exe: `dist/manager_services-windows/manager_services.exe` без аргументов открывает desktop-окно (WebView2), сервер на 8000 отвечает `/health` с `X-Manager-Service`, окно находится по заголовку, WM_CLOSE → graceful shutdown `uvicorn` и выход с кодом 0 (старт onefile ~55 с: распаковка + импорт web.app).

## [2027-01-02] fix | frozen-exe: воркеры, консоль при старте, бренд iMS
- Ошибки `ai_worker`/`plugin_worker` «процесс завершился с кодом 2» в exe: `ProcessSupervisor._register_defaults` запускал `[sys.executable, "-m", "ai.worker", "--loop"]` / `[sys.executable, "-m", "application.plugin_worker"]`, а в frozen `sys.executable` — `manager_services.exe`, который не понимает `-m` (argparse run.py → код 2). Добавлены скрытые режимы `run.py --ai-worker` / `--plugin-worker`; `runtime/supervisor.py:_core_command` в frozen использует `[exe, "--ai-worker", "--loop"]` и `[exe, "--plugin-worker"]`.
- managed-сервисы и PID-launch в frozen: добавлен скрытый режим `run.py --python-script <path> [args...]` (`runpy.run_path`, каталог скрипта в `sys.path`); `runtime/process.py:python_script_command` (используется в `build_service_process` и `runtime/service_control.py:build_pid_launch`) в frozen даёт `[exe, "--python-script", ...]` вместо `[exe, <script>]`.
- Встроенные плагины в frozen: `plugins._load_builtin` использовал `pkgutil.iter_modules` по файловому пути, который в onefile не видит модули в PYZ → добавлен статический fallback `_BUILTIN_MODULES = (collect_logs, rag_index, rag_search, rag_eval, llm_check)`.
- Консоль при старте exe: в `manager_services.spec` у `EXE(...)` добавлен `hide_console="hide-early"` — bootloader PyInstaller скрывает консоль, созданную для exe, сразу до распаковки onefile; при запуске из cmd/PowerShell консоль не трогается (проверка PyInstaller «owns console»). Python-функция `desktop.console.hide_console_if_own` остаётся запасным вариантом.
- Бренд: `иМС` заменено на `iMS` во всех шаблонах, i18n, title FastAPI/SQLAdmin, desktop-заголовке/заставке (14 файлов); поиск по репозиторию `иМС` — 0 вхождений.
- Тесты: `tests/test_runtime.py` (+ frozen-команды воркеров/`python-script`, fallback плагинов), `tests/test_desktop.py` (+ `run.py --python-script`); проверка frozen-exe с `AUTOSTART_WORKER=1` — `ai_worker`/`plugin_worker` online.

## [2027-01-02] feat | boot-splash при старте exe + переносимые пути llama + без чужих репозиториев
- Убраны абсолютные пути к чужому репозиторию из дефолтов настроек: `LLAMA_SERVER_BIN` → `tools/llama.cpp/llama-server.exe`, `LLAMA_MODEL_PATH` → `models/qwen2.5-3b-instruct-q4_k_m.gguf` (относительно `APP_DIR`, `resolve_app_path` уже так умеет). Добавлен `MODELS_DIR = APP_DIR/models` в `app_paths.ensure_runtime_dirs`, пустой каталог `models/` в сборке exe, `models/` в `.gitignore`; `.env` (локальный) и вики-концепция обновлены на относительный путь; документация `docs/06`, `docs/08` обновлена; тест проверяет отсутствие абсолютных/`ai-engineering` путей в дефолтах.
- Boot-splash: `scripts/make_icons.py` генерирует `assets/splash.png` (iMS + «Менеджер сервисов» + «Загрузка…»); `manager_services.spec` добавляет `Splash("assets/splash.png", ..., always_on_top=True, center="primary")` перед `a.binaries`/`a.datas` в `EXE(...)` (кроме macOS) — bootloader показывает окно загрузки сразу при старте exe, ещё до распаковки onefile. `run.py._close_boot_splash()` закрывает splash для CLI/скрытых режимов; `desktop/app.py` закрывает его на `window.events.shown` (переход boot-splash → pywebview splash-HTML → дашборд) и в `finally`.
- Подавление splash у дочерних процессов exe: env `PYINSTALLER_SUPPRESS_SPLASH_SCREEN=1` добавляется ядровым воркерам (`runtime/supervisor.py`), managed-сервисам (`runtime/process.py`), PID-запуску (`runtime/service_control.py`), изолированным инструментам (`ai/agent.py`), а также в WinSW XML/systemd unit/`install_service.bat`/`uninstall_service.bat`.
- Гоча PyInstaller 6.22: `Splash` складывает Tcl/Tk-зависимости (`tcl86t.dll`, `tk86t.dll`, `_tcl_data`, `_tk_data`) в `splash.binaries`, а `EXE.__init__` подмешивает только `arg.dependencies` (пустой) → bootloader писал `SPLASH: could not find requirement tk86t.dll in archive` и заставка не показывалась. Фикс в spec: `exe_args.append(splash.binaries)` после `splash`.
- Проверка: `pytest -q` → 192 passed; frozen-exe с boot-splash собирается и стартует, окно загрузки появляется до основного окна и закрывается при `window.events.shown`, desktop-окно открывается, воркеры online (splash у них подавлен env), закрытие штатное.
