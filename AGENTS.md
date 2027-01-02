# AGENTS.md — manager_services

Инструкции для ИИ-агентов, работающих в этом репозитории. Дополняют глобальные
инструкции; для задач проекта этот файл приоритетнее.

## Что это за проект

Локальный «менеджер сервисов»: FastAPI-веб-консоль + супервизор процессов +
сбор логов + RAG + AI Worker + наблюдаемость.

- **Веб-консоль / единая точка запуска** (`run.py`, `web/`): дашборд сервисов и
  процессов, живые логи, CRUD сервисов, плагины и фоновые задачи с прогрессом,
  настройки LLM/RAG, каталог инструментов, отчёты, SQLAdmin, `/documentation`,
  `/health` `/ready` `/stats` `/metrics`; порт 8000.
- **Три режима сервисов** (`db.models.Service.mode`):
  - `managed` — процесс запускает консоль (путь к исходникам/команда запуска,
    тип логирования, автозапуск); `supervisor/sitecustomize.py` через
    `PYTHONPATH` превращает plain-text stdout/stderr в JSONL **без изменения
    кода сервисов**;
  - `external` — внешний сервис, консоль периодически опрашивает `health_url`
    и при недоступности создаёт инцидент;
  - `push` — сервис сам шлёт heartbeat/статистику на `/api/heartbeat` и логи на
    `/api/services/<name>/logs` (клиент — `manager_client.py`); при отсутствии
    heartbeat дольше TTL → `offline` + инцидент.
- **RAG-конвейер** (`rag/`): чанки → эмбеддинги e5 → гибридный поиск
  (BM25 + вектор, RRF) → реранкинг cross-encoder'ом → оценка на golden set.
  Модели локальные (CPU), при загрузке сначала используется локальный кэш HF.
- **AI Worker + агентный цикл** (`ai/`, `db/`, `application/`): инцидент из
  очереди (SQLite `incidents`, lease/claim/fencing) → ручной агентный цикл с
  инструментами (LLM решает, Python исполняет) → отчёт в `ai_analyses`.
  LLM-провайдеры: `external` (OpenCode Go), `deepseek` (DeepSeek API),
  `local` (`llama-server`).
- **Расширяемость**: плагины (`plugins/`, встроенные + внешние рядом с exe),
  инструменты агента (`ai/tools/`, классы `AgentTool`), парсеры логов
  (`logscan/`), настройки в `settings/`.
- **Наблюдаемость и эксплуатация**: Sentry (по `SENTRY_DSN`), Prometheus,
  Telegram-уведомления, авто-инциденты (падение процесса, health-check,
  heartbeat, ERROR/CRITICAL в логах), аудит, защита Host/Origin/токеном,
  Docker, сборка Windows exe (PyInstaller), MkDocs-документация.

## Карта репозитория

```
run.py                # единая точка запуска: FastAPI + автозапуск worker/локальной LLM
app_paths.py          # APP_DIR/RESOURCE_DIR (исходники vs PyInstaller), resolve_app_path, каталоги
client/               # пакет manager-client (wheel): manager_client.py — heartbeat/статистика + логи; pyproject.toml
app_config.py         # совместимый фасад настроек над settings/ (.env, ensure_env_file)
app_logging.py        # ротируемое логирование FastAPI/uvicorn в logs/manager.log (run.py и web.app)
installer/            # установка менеджера как службы ОС: common.py, windows.py (WinSW + sc.exe),
                      # linux.py (systemd); CLI — `run.py service install|uninstall|start|stop|restart|status`
                      # (скрипты scripts/install_service.bat|.sh, scripts/uninstall_service.bat|.sh)
settings/             # единый источник истины настроек
  schema.py           # SettingSpec/группы UI, DEFAULTS, валидация значений и бюджета
  store.py            # атомарная работа с .env/окружением (SettingsStore)
  env.py              # служебные env процесса: DB_PATH, APP_ENV/APP_TESTING, SENTRY_*
application/          # прикладной слой (use cases, без FastAPI)
  service_catalog.py  # CRUD сервисов (3 режима) + регистрация managed-процессов + аудит
  incident_service.py # инциденты/подсказки; knowledge.py — база знаний + заметки инцидентов
  incident_queue.py   # очередь AI Worker: claim / requeue / heartbeat (сессия на операцию)
  incident_processor.py # разбор инцидента: агент → fenced-статус → ai_analyses
  debounced_reindexer.py # отложенная переиндексация RAG после знаний из инцидентов
  worker_runner.py    # режимы AI Worker: run_once / run_loop (опрос очереди)
  process_service.py  # процессы: managed/pm2 + virtual-строки external/push с heartbeat-статистикой
  settings_service.py # сохранение настроек, перезапуск воркера, переиндексация
  plugin_runner.py    # запуск плагинов (thread/process) и фоновых задач; jobs.py — JobManager
  plugin_worker.py    # постоянный managed-процесс plugin_worker (HTTP 127.0.0.1:8765) для execution="process"
  plugin_process.py   # PluginProcessExecutor: веб → plugin_worker (прогресс/результат по HTTP)
  plugin_protocol.py  # константы IPC (host/port/название процесса)
  tool_catalog.py     # каталог инструментов агента
  status_reconciler.py # реконсиляция Service.status с процессами + авто-инциденты/Telegram
  log_incident_watcher.py # ERROR/CRITICAL из logs/<svc>.err.log за окно → один инцидент
  health_monitor.py   # health-check external (health_url) и push-heartbeat (TTL) сервисов
  heartbeat_service.py # приём POST /api/heartbeat и /api/services/<name>/heartbeat
  log_ingest.py       # приём логов push-сервисов: err.log/out.log + snapshot.log по запросу
  diagnostics.py      # DiagnosticsBroker: запрос снимка последних логов через heartbeat/ответ логов
  notifications.py    # TelegramNotifier: уведомления об инцидентах и down/up сервисов
domain/errors.py      # доменные исключения (Validation/NotFound/Conflict) → web/errors.py
app_validation.py     # валидация имён/путей логов, Host/токен, безопасные редиректы
audit_log.py          # append-only аудит действий администратора (data/audit.jsonl)
ecosystem.config.js   # опциональная конфигурация pm2 (legacy; основной запуск — run.py)
services/             # 5 демо-сервисов (plain-text логи, смесь RU+EN)
  _base.py            # общий каркас (run_forever)
  svc_auth.py … svc_reports.py
supervisor/
  sitecustomize.py    # JSONL-обёртка stdout/stderr + faulthandler (внедрение)
rag/                  # RAG-конвейер + cache.py (кэш индекса по mtime), incident_notes.py,
                      # index_lock.py; embeddings/reranker грузят модели из локального кэша HF;
                      # runtime.py — лимит CPU-потоков моделей (RAG_CPU_THREADS)
db/                   # слой данных: SQLAlchemy 2.0 async + aiosqlite (WAL)
  models.py           # Service(+source_path, logging_type, start_command, autostart, mode, health_url,
                      #         last_heartbeat_at, heartbeat_payload), Incident, AiAnalysis, RestartHistory
  session.py          # async engine/session + init_db + досоздание колонок
  repositories/       # SQL и транзакции: ServiceRepository, IncidentRepository
ai/                   # AI Worker
  config.py           # LLM_PROVIDER=external|deepseek|local + параметры через SettingsStore
  llm/                # LLM-слой (совместимый фасад ai.llm)
    types.py          # ChatResult, ChatModel, LlmUnavailable/LlmClientError
    breaker.py        # CircuitBreaker (alias _CircuitBreaker)
    probe.py          # build_headers, probe_llm, cached_llm_status (TTL-кэш)
    journal.py        # LlmRequestJournal: JSONL, редакция ключа, ротация
    client.py         # LlmClient: AsyncOpenAI + ретраи + breaker + journal
  tools/              # пакет инструментов агента: registry + классы AgentTool
  agent.py            # агентный цикл с предохранителем max_steps, TOOL_CALL_TIMEOUT
  tool_runner.py      # изолированный процесс для внешних ai_tools (isolation="process")
  worker.py           # тонкая точка входа CLI (--once/--loop) + совместимые реэкспорты
  presets.py          # готовые сценарии инцидентов (для дашборда)
logscan/              # сбор шаблонов логов из кода: base/python_logging/sitecustomize/collector
plugins/              # автоподключаемые плагины: base.py, collect_logs, rag_index,
                      # rag_search, rag_eval, llm_check
runtime/              # управление процессами (managed + pm2)
  supervisor.py       # ProcessSupervisor: политика, autostart, ai_worker/llama, статусы сервисов
  process.py          # ManagedProcess + build_service_process
  lifecycle.py        # ProcessState (State) + таблица переходов/resolve_state
  backends/           # ProcessBackend, ManagedProcessBackend, Pm2Backend (jlist/кэш/действия)
  platform/windows.py # Job Object, taskkill process tree, CREATE_NO_WINDOW
  logs.py             # read_log_tail
  priority.py         # понижение приоритета фонового потока (Windows/Linux)
  process_manager.py  # совместимый реэкспорт (ProcessManager = ProcessSupervisor)
desktop/              # оконный (desktop) режим: pywebview-окно + встроенный uvicorn,
                      # attach к запущенному менеджеру/службе или собственный сервер,
                      # single-instance (lock+IPC), состояние окна, скрытие консоли Windows
web/                  # FastAPI-слой, презентационный слой
  app.py              # тонкая обёртка: app = create_app() + реэкспорт get_process_manager
  factory.py          # create_app(): lifespan, middleware, роутеры, SQLAdmin, ошибки
  container.py        # composition root (AppContainer) + build_container()
  deps.py             # зависимости FastAPI (сессия, контейнер, сервисы)
  security.py         # Host/Origin/токен, middleware метрик
  errors.py           # маппинг доменных исключений в HTTP
  schemas.py          # Pydantic-схемы запросов; serializers.py — DTO для API (включая heartbeat)
  routers/            # auth, monitoring, services, incidents, processes, plugins, settings, tools, pages
  jobs.py             # реэкспорт фоновых задач из application/jobs.py
  queries.py          # read-агрегаты из БД (без ИИ)
  metrics.py          # свои метрики + формат Prometheus
  admin.py            # SQLAdmin ModelView'ы (/admin)
  templating.py       # общий Jinja2Templates + фильтр dt + i18n-контекст
  i18n.py             # локализация RU/EN (cookie lang, t/tr, переключатель в шапке)
  docviewer.py        # просмотр docs/*.md на /documentation
  static/             # favicon.svg/ico/png (иконка «MC»/«МС»)
  templates/          # base, index (Сервисы, процессы, логи), plugins, settings, tools, incident, reports, login
  admin_templates/    # override base/layout SQLAdmin (тёмная тема, ссылка «← К сервисам»)
alembic/              # миграции схемы БД (0001_initial … 0006_service_heartbeat)
observability/        # Sentry (__init__.py + config.py: SentryConfig.from_env) + Prometheus
tools/                # сторонние бинарники llama.cpp/ и prometheus/ (в .gitignore; релиз tools-v1 + install_tools)
knowledge/            # корпус знаний; knowledge/<service>/ — <service>_logs.md + manual.md + incidents.md
knowledge/sAuth/      # производственные данные sAuth (в .gitignore, в git не пушить)
data/
  golden_set.json     # экзамен: запрос → релевантные чанки
  index/              # собранный индекс (chunks.jsonl + vectors.npy) — артефакт
  app.db              # SQLite (артефакт)
  ai_requests.jsonl   # журнал запросов ИИ (артефакт)
scripts/              # setup_env, install_tools, publish_tools, make_icons, build_exe, build_client, push_docs (python + bat/ps1/sh)
logs/                 # рантайм-логи процессов (артефакт)
.env                  # настройки и секреты (редактируется из /settings; в .gitignore)
docs/                 # документация: архитектура, быстрый старт, веб-консоль, сервисы/режимы, RAG, AI, плагины, API
tests/                # pytest (+ fake_services/: healthy/warning/crash/push, тесты логов и мониторинга)
Dockerfile, docker-compose.yml # контейнер (volume: data/logs/knowledge/plugins/ai_tools/tools/.env)
manager_services.spec # PyInstaller onefile (шаблоны/статика/supervisor внутри; данные рядом с exe)
mkdocs.yml            # сайт документации (GitHub Pages); requirements-docs.txt
github/workflows/     # ci.yml (pytest), build-exe.yml (exe+zip), pages.yml (MkDocs → Pages)
assets/icon.ico,icon.png # иконка «MC» на тёмном фоне (exe)
.opencode/wiki/       # вики проекта — читать index.md ПЕРВЫМ делом
```

## Соглашения

- **Комментарии и docstring — на русском.**
- **Идентификаторы, ключи JSON, текст логов и данные — на английском.**
- Логи сервисов намеренно **смешаны RU + EN**; уровень (`INFO/WARNING/ERROR`)
  всегда английский (структурный токен — по нему `sitecustomize` определяет уровень).
- Код сервисов — «чужие» сервисы: их логи структурирует `sitecustomize` или
  HTTP-приём логов, а не правка самих сервисов. Это ключевой принцип проекта.

## Команды

Основной запуск — единая точка входа FastAPI (веб сам поднимает AI Worker и
локальную LLM при необходимости, если они не подняты через pm2):

```bat
@rem развернуть .venv + зависимости (опционально: --dev, --with-node, --with-pm2)
scripts\setup_env.bat
@rem или: python scripts\setup_env.py [--dev] [--with-node] [--with-pm2]
@rem Linux/macOS: bash scripts/setup_env.sh --dev
.venv\Scripts\python.exe run.py
@rem нативное окно (pywebview) вместо браузера:
.venv\Scripts\python.exe run.py --desktop
```

Собранный `manager_services.exe` без аргументов запускает desktop-режим
(`--desktop`); CLI и `service ...` требуют явных аргументов. Если менеджер уже
запущен (например, службой ОС), окно подключается к нему и не останавливает
при закрытии; собственный in-process сервер окна при закрытии останавливается.
Подробности — `docs/11-desktop.md`; тесты — `tests/test_desktop.py`.

Настройки LLM/RAG — в `.env` (или на странице `/settings`). Провайдер LLM:
`LLM_PROVIDER=external` (OpenCode Go), `deepseek` (DeepSeek API) или `local`
(llama-server). RAG-эмбеддинги и реранкер остаются локальными (CPU).

Сборка Windows exe и архива:

```bat
scripts\build_exe.bat
@rem или: .venv\Scripts\python.exe scripts\build_exe.py [--skip-icons] [--no-zip] [--no-install]
@rem результат: dist\manager_services.exe, dist\manager_services-windows\ и .zip,
@rem            dist\client\manager_client-*.whl (wheel push-клиента)
```

Документация MkDocs (сборка и публикация на GitHub Pages):

```bat
scripts\push_docs.bat                @rem mkdocs gh-deploy --force
scripts\push_docs.bat --build-only   @rem только site/
```

Проверка синтаксиса без запуска:

```powershell
.venv\Scripts\python.exe -m compileall -q application ai db domain logscan observability plugins rag runtime settings web
```

Тесты:

```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

Миграции и БД:

```powershell
.venv\Scripts\python.exe -m alembic stamp 0001_initial   # пометить существующую БД
.venv\Scripts\python.exe -m alembic upgrade head         # свежая БД — миграцией
```

AI Worker вручную (обычно поднимается вебом):

```powershell
.venv\Scripts\python.exe -m ai.worker --once
.venv\Scripts\python.exe -m ai.worker --loop
```

## Гочи (Windows)

- **Консоль Python по умолчанию cp1251** → русский текст = кракозябры. Фикс:
  `sys.stdout/stderr.reconfigure(encoding="utf-8")` в CLI-скриптах.
- **PowerShell 5.1 читает `.ps1` без BOM как ANSI** → русские `Write-Host`
  превращаются в кракозябры. Фикс: сохранять `.ps1` в UTF-8 **с BOM** (или
  писать в них только ASCII).
- **Предупреждение HuggingFace Hub идёт в stderr**; при `python ... 2>&1 | Tee`
  PowerShell превращает его в NativeCommandError и даёт **ложный exit code 1**,
  хотя скрипт отработал.
- **HuggingFace 429/offline при загрузке моделей**: `sentence-transformers` по
  умолчанию проверяет Hub даже для закэшированных моделей и зависает на
  ретраях (оценка RAG «стоит» на 2%). Фикс: в `Embedder`/`Reranker` сначала
  `local_files_only=True`, fallback в сеть только если модели нет в кэше.
- **Фоновые RAG-задачи и отзывчивость**: тяжёлые задачи (`JobManager`) идут в
  потоке с пониженным приоритетом (`runtime/priority.py`), а `evaluate` отдаёт
  GIL между запросами; иначе heartbeat/логи других сервисов ловят таймауты.
- **`manager_client` и ошибки менеджера**: диагностика пишется в исходный
  stderr (не в перехватчик), повторные ошибки троттлятся, при недоступном
  менеджере — короткая пауза (backoff), чтобы не блокировать сервис.
- **`pm2 install <module>` + bun** → `spawn bun ENOENT`. Обход: временно убрать
  шимы `bun*` из `%APPDATA%\npm`, поставить модуль, вернуть.
- **sentry-sdk 3.x**: нет опции `send_default_pii` и экстры `[fastapi]` — интеграции
  встроены, PII по умолчанию выключен. `Sentry` без `SENTRY_DSN` — no-op.
- **Ollama (127.0.0.1:11434) обычно недоступна** → `add_quirk`/`recall_quirks`
  падают с ECONNREFUSED. Используй файловую память:
  `C:\Users\Antonio\.opencode\memory\MEMORY.md`.
- **`pm2 monit`** (TUI) работает только в настоящем терминале.

## Вики проекта

Перед задачей по коду — прочитай `.opencode/wiki/index.md`. Ключевые страницы:
[[entities/supervisor-layer]], [[entities/rag-pipeline]],
[[concepts/hybrid-retrieval-reranking]], [[concepts/rag-basics]],
[[concepts/rag-language-choice]]. После значимых изменений — обновляй вики
и дописывай запись в `.opencode/wiki/log.md`.
