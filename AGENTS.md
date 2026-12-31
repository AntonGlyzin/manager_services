# AGENTS.md — manager_services

Инструкции для ИИ-агентов, работающих в этом репозитории. Дополняют глобальные
инструкции; для задач проекта этот файл приоритетнее.

## Что это за проект

Учебный проект «менеджер сервисов» (план — `решение.txt` рядом с проектом).
Два готовых слоя:

- **Неделя 1 — супервизор процессов.** pm2 запускает 5 демо Python-сервисов,
  перезапускает их при падении, собирает stdout/stderr в `logs/`. В каждый
  сервис через `PYTHONPATH` внедряется `supervisor/sitecustomize.py`, который
  превращает plain-text логи в JSONL — **без изменения кода сервисов**.
- **Неделя 2 — RAG-конвейер** (`rag/`): чанки → эмбеддинги e5 → гибридный поиск
  (BM25 + вектор, слияние RRF) → реранкинг cross-encoder'ом → оценка на golden set.
- **Неделя 3 — AI Worker + агентный цикл + локальная LLM** (`ai/`, `db/`):
  инцидент из очереди (SQLite `incidents`) → ручной агентный цикл с 5 инструментами
  (LLM решает, Python исполняет) → отчёт в `ai_analyses`. LLM — `llama-server`
  (Qwen2.5-3B, Q4_K_M) на `http://127.0.0.1:8080/v1`.
- **Неделя 4 — FastAPI-дашборд + SQLAdmin + наблюдаемость** (`web/`, `alembic/`):
  `/` (Jinja2), `/incidents/{id}`, `/reports`, `/admin`, REST `/api/*`,
  `/health` `/ready` `/metrics` `/stats`; порт 8000, процесс `web_api` в pm2.
- **Расширение v0.5 — единая веб-точка входа + плагины + внешняя LLM** (`run.py`,
  `app_config.py`, `plugins/`, `logscan/`, `runtime/`): дашборд в стиле pm2 monit,
  CRUD сервисов с путём к исходникам и типом логирования, сбор шаблонов логов из
  кода (AST) в `knowledge/<service>/`, переиндексация с прогрессом и перезапуском
  AI Worker, внешняя LLM OpenCode Go (`opencode-go/deepseek-v4.1-flash`), настройки
  LLM/RAG в `/settings`, каталог инструментов в `/tools`.

Все 4 недели плана реализованы; v0.5 расширяет их.

## Карта репозитория

```
run.py                # единая точка запуска: FastAPI + автозапуск worker/локальной LLM
app_paths.py          # APP_DIR/RESOURCE_DIR (исходники vs PyInstaller), resolve_app_path, каталоги
manager_client.py     # единый клиент для сервисов: push heartbeat (threads/memory) + пересылка логов
app_config.py         # совместимый фасад настроек над settings/ (.env, ensure_env_file)
settings/             # единый источник истины настроек
  schema.py           # SettingSpec/группы UI, DEFAULTS, валидация значений и бюджета
  store.py            # атомарная работа с .env/окружением (SettingsStore)
  env.py              # служебные env процесса: DB_PATH, APP_ENV/APP_TESTING, SENTRY_*
application/          # прикладной слой (use cases, без FastAPI)
  service_catalog.py  # CRUD сервисов + регистрация процессов + аудит
  incident_service.py # инциденты/подсказки; knowledge.py — база знаний + заметки инцидентов
  incident_queue.py   # очередь AI Worker: claim / requeue / heartbeat (сессия на операцию)
  incident_processor.py # разбор инцидента: агент → fenced-статус → ai_analyses
  debounced_reindexer.py # отложенная переиндексация RAG после знаний из инцидентов
  worker_runner.py    # режимы AI Worker: run_once / run_loop (опрос очереди)
  process_service.py  # действия процессов + синхронизация Service.status/RestartHistory
  settings_service.py # сохранение настроек, перезапуск воркера, переиндексация
  plugin_runner.py    # запуск плагинов и фоновых задач; jobs.py — JobManager
  tool_catalog.py     # каталог инструментов агента
  status_reconciler.py # реконсиляция Service.status с процессами + авто-инциденты/Telegram
  log_incident_watcher.py # ERROR/CRITICAL из logs/<svc>.err.log за окно → один инцидент
  health_monitor.py   # health-check external (health_url) и push-heartbeat (TTL) сервисов
  heartbeat_service.py # приём POST /api/heartbeat и /api/services/<name>/heartbeat
  log_ingest.py       # приём логов сервисов POST /api/services/<name>/logs (err.log/out.log)
  notifications.py    # TelegramNotifier: уведомления об инцидентах и down/up сервисов
domain/errors.py      # доменные исключения (Validation/NotFound/Conflict) → web/errors.py
app_validation.py     # валидация имён/путей логов, Host/токен, безопасные редиректы
audit_log.py          # append-only аудит действий администратора (data/audit.jsonl)
manager_services.bat  # legacy: start / stop / restart / status (pm2 + scripts)
ecosystem.config.js   # pm2: 5 приложений + ai_worker + web_api
services/             # 5 демо-сервисов (plain-text логи, смесь RU+EN)
  _base.py            # общий каркас (run_forever)
  svc_auth.py … svc_reports.py
supervisor/
  sitecustomize.py    # JSONL-обёртка stdout/stderr + faulthandler (внедрение)
rag/                  # RAG-конвейер (Неделя 2) + cache.py (кэш индекса по mtime)
                      # + incident_notes.py (авто-заметки), index_lock.py (файловый лок индекса)
db/                   # слой данных: SQLAlchemy 2.0 async + aiosqlite (WAL)
  models.py           # Service(+source_path, logging_type, start_command, autostart), Incident, AiAnalysis, RestartHistory
  session.py          # async engine/session + init_db + досоздание колонок
  repositories/       # SQL и транзакции: ServiceRepository (CRUD, статусы, рестарты),
                      # IncidentRepository (выборки, claim/requeue/fencing/heartbeat, анализы)
ai/                   # AI Worker (Неделя 3)
  config.py           # LLM_PROVIDER=external|deepseek|local + параметры через SettingsStore
  llm/                # LLM-слой (совместимый фасад ai.llm)
    types.py          # ChatResult, ChatModel, LlmUnavailable/LlmClientError
    breaker.py        # CircuitBreaker (alias _CircuitBreaker)
    probe.py          # build_headers, probe_llm, cached_llm_status (TTL-кэш)
    journal.py        # LlmRequestJournal: JSONL, редакция ключа, ротация
    client.py         # LlmClient: AsyncOpenAI + ретраи + breaker + journal
  tools.py            # AgentTool + наследники (TOOL_CLASSES), build_tools, describe_tools
  agent.py            # агентный цикл с предохранителем max_steps
  worker.py           # тонкая точка входа CLI (--once/--loop) + совместимые реэкспорты;
                      # логика — в application/{incident_queue,incident_processor,worker_runner}
  presets.py          # готовые сценарии инцидентов (для дашборда/CLI)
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
  process_manager.py  # совместимый реэкспорт (ProcessManager = ProcessSupervisor)
web/                  # FastAPI-слой (Неделя 4 + v0.5), презентационный слой
  app.py              # тонкая обёртка: app = create_app() + реэкспорт get_process_manager
  factory.py          # create_app(): lifespan, middleware, роутеры, SQLAdmin, ошибки
  container.py        # composition root (AppContainer) + build_container()
  deps.py             # зависимости FastAPI (сессия, контейнер, сервисы)
  security.py         # Host/Origin/токен, middleware метрик
  errors.py           # маппинг доменных исключений в HTTP
  schemas.py          # Pydantic-схемы запросов; serializers.py — DTO для API
  routers/            # auth, monitoring, services, incidents, processes, plugins, settings, tools, pages
  jobs.py             # реэкспорт фоновых задач из application/jobs.py
  queries.py          # read-агрегаты из БД (без ИИ)
  metrics.py          # свои метрики + формат Prometheus
  admin.py            # SQLAdmin ModelView'ы (/admin)
  templating.py       # общий Jinja2Templates + фильтр dt + i18n-контекст
  i18n.py             # локализация RU/EN (cookie lang, t/tr, переключатель в шапке)
  static/             # favicon.svg/ico/png (иконка «МС»)
  ... (см. routers/)  # сервисы: mode managed|external + health_url
  templates/          # base, index (Сервисы, pm2 monit), plugins, settings, tools, incident, reports, login
  admin_templates/    # override layout SQLAdmin (ссылка «← К сервисам»)
alembic/              # миграции схемы БД (0001_initial … 0004_incident_lease)
observability/        # Sentry (__init__.py + config.py: SentryConfig.from_env) + Prometheus
tools/prometheus/     # бинарь Prometheus v3.17.0 (в .gitignore)
knowledge/            # корпус знаний; knowledge/<service>/ — <service>_logs.md + manual.md
data/
  golden_set.json     # экзамен: запрос → релевантные чанки
  index/              # собранный индекс (chunks.jsonl + vectors.npy) — артефакт
  app.db              # SQLite (артефакт)
  ai_requests.jsonl   # журнал запросов ИИ (артефакт)
scripts/              # legacy CLI (rag_*, init_db, run_worker, run_web, start_llm…)
logs/                 # рантайм-логи процессов (артефакт)
.env                  # настройки и секреты (редактируется из /settings; в .gitignore)
docs/                 # документация: архитектура, быстрый старт, веб-консоль, RAG, AI, плагины, API
tests/                # pytest (+ fake_services/: healthy/warning/crash, тесты логов и мониторинга)
Dockerfile, docker-compose.yml # контейнер (volume: data/logs/knowledge/plugins/ai_tools/tools/.env)
manager_services.spec # PyInstaller onefile (шаблоны/статика/supervisor внутри; данные рядом с exe)
mkdocs.yml, docs/     # сайт документации (GitHub Pages); .github/workflows — CI/exe/pages
scripts/install_tools.py/.ps1 # установка архивов llama.cpp/prometheus в tools/ (Release assets)
assets/icon.ico,icon.png # иконка «МС» на тёмном фоне (exe)
.opencode/wiki/       # вики проекта — читать index.md ПЕРВЫМ делом
```

## Соглашения

- **Комментарии и docstring — на русском.**
- **Идентификаторы, ключи JSON, текст логов и данные — на английском.**
- Логи сервисов намеренно **смешаны RU + EN**; уровень (`INFO/WARNING/ERROR`)
  всегда английский (структурный токен — по нему `sitecustomize` определяет уровень).
- Код сервисов — «чужие» сервисы: их логи структурирует `sitecustomize`, а не
  правка самих сервисов. Это ключевой принцип проекта.

## Команды

Основной запуск (v0.5) — единая точка входа FastAPI (веб сам поднимает
AI Worker и локальную LLM при необходимости, если они не подняты через pm2):

```powershell
# развернуть .venv + зависимости (опционально: -Dev, -WithNode, -WithPm2)
powershell -ExecutionPolicy Bypass -File scripts\setup_env.ps1
# или: python scripts\setup_env.py [--dev] [--with-node] [--with-pm2]
# Linux/macOS: bash scripts/setup_env.sh --dev
.venv\Scripts\python.exe run.py          # http://127.0.0.1:8000/  /plugins /settings /tools
```

Настройки LLM/RAG — в `.env` (или на странице `/settings`). Провайдер LLM:
`LLM_PROVIDER=external` (OpenCode Go, ключ из `~/.opencode-token` или
`LLM_EXTERNAL_API_KEY`; модель по умолчанию `opencode-go/deepseek-v4.1-flash`)
или `local` (llama-server). RAG-эмбеддинги и реранкер остаются локальными (CPU).

Legacy-запуск через pm2 (`manager_services.bat`):

```bat
manager_services.bat start     :: LLM + Prometheus + init_db + pm2-стек
manager_services.bat stop      :: остановить всё
manager_services.bat restart   :: перезапустить pm2-стек
manager_services.bat status    :: статус + хвост логов
```

Установка (один раз):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_pm2.ps1   # pm2 + pm2-logrotate
python -m pip install -r requirements.txt                          # зависимости RAG
```

Супервизор (Неделя 1):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_all.ps1     # pm2 start + save
powershell -ExecutionPolicy Bypass -File scripts\status.ps1        # статус + хвост логов
pm2 logs                                                           # живые логи
powershell -ExecutionPolicy Bypass -File scripts\stop_all.ps1
```

RAG (Неделя 2):

```powershell
python scripts\rag_index.py                       # собрать индекс (скачивает модели)
python scripts\rag_search.py "<запрос>"           # поиск (есть флаг --no-rerank)
python scripts\rag_eval.py                        # оценка: гибрид vs гибрид+реранкинг
```

Проверка синтаксиса без запуска:

```powershell
python -m py_compile (Get-ChildItem rag\*.py).FullName
```

AI Worker / LLM (Неделя 3):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_llm.ps1   # llama-server + Vulkan, :8080
python scripts\init_db.py                                        # таблицы + сервисы
python scripts\simulate_incident.py --preset reports_oom        # создать инцидент (pending)
python scripts\run_worker.py --once                             # разобрать очередь и выйти
python scripts\show_incidents.py                                # инциденты + отчёты ИИ
powershell -ExecutionPolicy Bypass -File scripts\stop_llm.ps1
```

`ai_worker` (args `--loop`) добавлен в `ecosystem.config.js` и поднимается
вместе с pm2. Очередь — таблица `incidents` в SQLite (не Redis: на Windows его
нет); статусы `pending → analyzing → done / failed`.

FastAPI-дашборд (Неделя 4, процесс `web_api` в pm2, порт 8000):

```powershell
python scripts\run_web.py                       # вручную
pm2 start ecosystem.config.js --only web_api    # через pm2
python -m alembic stamp 0001_initial            # пометить существующую БД
python -m alembic upgrade head                  # свежая БД — миграцией
# http://127.0.0.1:8000/  /reports  /admin  /docs  /health  /ready  /metrics  /stats
```

Сквозной сценарий: `POST /api/incidents` (или кнопка на дашборде) → воркер
разбирает → отчёт на `/incidents/{id}`.

Наблюдаемость (Sentry + Prometheus):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_prometheus.ps1   # :9090, скрейпит :8000/metrics
powershell -ExecutionPolicy Bypass -File scripts\stop_prometheus.ps1
python scripts\check_sentry.py                                          # проверка Sentry через локальный приёмник
# Sentry включается только при SENTRY_DSN (иначе no-op); release/environment — env-переменные
```

## Гочи (Windows)

- **Консоль Python по умолчанию cp1251** → русский текст = кракозябры. Фикс:
  `sys.stdout/stderr.reconfigure(encoding="utf-8")` в CLI-скриптах.
- **PowerShell 5.1 читает `.ps1` без BOM как ANSI** → русские `Write-Host`
  превращаются в кракозябры. Фикс: сохранять `.ps1` в UTF-8 **с BOM**.
- **Предупреждение HuggingFace Hub идёт в stderr**; при `python ... 2>&1 | Tee`
  PowerShell превращает его в NativeCommandError и даёт **ложный exit code 1**,
  хотя скрипт отработал.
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
