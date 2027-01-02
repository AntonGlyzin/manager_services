---
title: Архитектура и итоговые решения
tags: [architecture]
sourceRefs: [README.md, AGENTS.md, web/factory.py, application/, rag/pipeline.py, runtime/supervisor.py]
lastReviewed: 2026-12-31
---

# Итоговые архитектурные решения

Актуальное описание архитектуры на текущую версию проекта. Проект — локальная
веб-консоль менеджера сервисов.

## 1. Общая структура

```
┌───────────────────────────────────────────────────────────────────────┐
│ FastAPI (run.py, порт 8000) — единая точка входа и веб-консоль        │
│ - Jinja2-дашборд /, /plugins /settings /tools /reports /documentation │
│ - REST API /api/*, Swagger /docs                                      │
│ - SQLAdmin /admin (своя тёмная тема)                                  │
│ - /health /ready /stats /metrics                                      │
│ - фоновые задачи JobManager (прогресс, lock_key, низкий приоритет)    │
│ - фоновые мониторы: StatusReconciler, ServiceHealthMonitor,           │
│   LogIncidentWatcher                                                  │
│ - lifespan: init_db → sync_services → autostart (worker/LLM/сервисы)  │
└──────────────┬────────────────────────────────────────────────────────┘
               │
      ┌────────┴─────────┬──────────────────────┬─────────────────────┐
      ▼                  ▼                      ▼                     ▼
┌──────────────┐  ┌───────────────┐   ┌──────────────────┐  ┌─────────────────┐
│ Процессы     │  │ AI Worker     │   │ RAG-конвейер     │  │ LLM-провайдеры  │
│ managed +    │  │ (отдельный    │   │ knowledge/ →     │  │ external:       │
│ pm2          │  │ процесс)      │   │ chunks+embeddings│  │ OpenCode Go     │
│ runtime/     │  │ очередь в     │   │ BM25+FAISS → RRF │  │ deepseek: API   │
│ supervisor,  │  │ SQLite        │   │ → cross-encoder  │  │ local:          │
│ backends,    │  │ incidents     │   │ → golden set     │  │ llama-server    │
│ sitecustomize│  │ (lease/fence) │   │                  │  │                 │
└──────┬───────┘  └───────┬───────┘   └──────────────────┘  └─────────────────┘
       │                  │
       ▼                  ▼
  logs/<service>.*    SQLite data/app.db (WAL)
  knowledge/<svc>/    (services, incidents, ai_analyses, restart_history)
```

Ключевой принцип: управление процессами и наблюдаемость — своими средствами и
готовыми инструментами, «мозг» — RAG + агентный цикл, а интерфейс и API —
FastAPI. Код наблюдаемых сервисов не изменяется.

## 2. Три режима сервисов (`services.mode`)

| Режим | Запуск/наблюдение | Поля формы | Статистика и логи | Реакция на проблему |
|---|---|---|---|---|
| `managed` | `ProcessSupervisor` запускает процесс из `source_path` / `start_command`; pm2-процессы тоже видны в общей таблице | `source_path`, `logging_type`, `start_command`, `autostart` | CPU/память/pm2-статистика или статус managed; stdout/stderr → `logs/<name>.out.log`/`.err.log` (JSONL через `sitecustomize`) | `errored`/`offline` → auto-инцидент + Telegram |
| `external` | Консоль не запускает процесс; `ServiceHealthMonitor` опрашивает `health_url` (GET, 2xx/3xx = жив) | только `health_url` | статус из health-check; URL в таблице процессов | после `SERVICE_HEALTH_FAILURES` неудач → `offline`, инцидент, Telegram |
| `push` | Сервис сам вызывает `POST /api/heartbeat` (или `/api/services/<name>/heartbeat`) и `POST /api/services/<name>/logs` через `manager_client.py` | имя; опционально `control_type` (`windows_service|systemd|pm2|pid`, для `pid` также `source_path`/`start_command` для start/restart) и `control_target` | heartbeat-payload (`pid`, `hostname`, `process_start_time`, `executable`, `memory_mb`, `cpu`, `threads`, произвольные поля) парсится и показывается в таблице процессов; логи (stderr и существующие logging StreamHandler'ы) принимаются в `logs/`; при `control_type` доступны start/stop/restart | нет heartbeat дольше `SERVICE_HEARTBEAT_TTL` → `offline`, инцидент, Telegram (исключения: `status=stopped` и окно тишины `SERVICE_CONTROL_GRACE` после ручного start/restart) |

`ServiceCatalog` валидирует режим, URL, `control_type`/`control_target`, для
не-managed не регистрирует процесс в `ProcessSupervisor` и не хранит путь к
исходникам/команду/автозапуск. `ProcessService` не разрешает start/stop/restart
для external/push без управления, но добавляет их виртуальные строки в
`GET /api/processes` со статистикой. Для push с `control_type` ∈
`windows_service|systemd|pm2|pid` действие выполняет `runtime/service_control.py`
(`ServiceController`: `sc.exe start/stop/query` с ожиданием состояния,
`systemctl`, `Pm2Backend.action`; команды без shell, цель проверяется;
`ServiceController` работает только локально на машине менеджера). `pid`-adopt
берёт `pid`/`hostname`/`process_start_time`/`executable` из heartbeat
(`manager_client` шлёт время старта и путь к исполняемому файлу), перед
stop/restart сверяет hostname, время старта (±1 с) и exe локального процесса
(`query_process_identity`: WinAPI/`/proc`), чтобы не убить чужой PID; если
heartbeat от старого клиента без полей идентичности и PID уже отсутствует
локально, stop/start/restart выполняются (устаревший heartbeat), а если PID
существует — отказ с просьбой обновить `manager-client`; stop —
завершение процесса (Windows — дерево через taskkill, Unix — SIGTERM/SIGKILL),
start/restart — только при `source_path`/`start_command` (фоновый запуск без
окна консоли, `CREATE_NO_WINDOW`, не в Job Object; режим логов
`PID_LAUNCH_LOG_MODE`: по умолчанию `push_errors` — manager-client шлёт только
ERROR/CRITICAL в `err.log`, остальное в кольцевом буфере + снимок при
инциденте, raw в `logs/<name>.stdio.{out,err}.log` (ротация `RotatingTextWriter`
в `supervisor/stdio_rotate.py` через `SUPERVISOR_STDIO_MODE=raw_rotate`, лимиты
`PID_STDIO_LOG_MAX_BYTES`/`PID_STDIO_LOG_BACKUP_COUNT`, менеджер handle не
держит); `all_jsonl` — `PYTHONPATH=supervisor` → sitecustomize пишет JSONL в
`logs/<name>.{out,err}.log`, `MANAGER_CLIENT_STDIO_SUPERVISED=1` отключает
повторный перехват stderr). После успеха обновляются
`services.status`/`last_control_at`, при рестарте — `restart_history`; аудит
`process.action` с `method`. Удалённое управление пока не поддерживается.

Выбор режима: `managed` — менеджер владеет процессом (на Windows дочерние
процессы в Job Object с `KILL_ON_JOB_CLOSE`, автоперезапуска нет; подходит для
dev/демо); `external` — только health-check без кода в сервисе; `push` — сервис
со своим оркестратором, менеджер принимает heartbeat/логи/диагностику.
`pm2` — не режим, а бэкенд процесса (`source: "pm2"`); режимы смешиваются,
общая таблица процессов объединяет pm2, managed и external/push без дублей.
Диаграммы жизненного цикла всех трёх режимов — в `docs/01-architecture.md`.

## 3. Компоненты

| Слой | Где | Ответственность |
|---|---|---|
| Запуск | `run.py`, `app_paths.py` | uvicorn + `web.app:app`; пути исходники/exe, рабочие каталоги рядом с exe |
| Настройки | `settings/` (`schema.py`, `store.py`, `env.py`), фасад `app_config.py` | `.env` как источник истины, типы/валидация/группы UI, секреты не отдаются в API, атомарная запись |
| Веб | `web/factory.py`, `web/container.py`, `web/routers/` | DI-контейнер, lifespan, middleware, страницы и REST API; тонкий `web/app.py` |
| Прикладной слой | `application/` | `ServiceCatalog`, `IncidentService/Queue/Processor`, `ProcessService`, `SettingsService`, `PluginRunner`, `JobManager`, `StatusReconciler`, `ServiceHealthMonitor`, `LogIncidentWatcher`, `HeartbeatService`, `LogIngestService`, `TelegramNotifier` |
| Процессы | `runtime/` | `ProcessSupervisor`, `ManagedProcess`, `ProcessState`, бэкенды managed/pm2, `ServiceController` (windows_service/systemd/pm2 для push), Windows Job Object, `read_log_tail`, `priority.py` |
| AI Worker | `ai/worker.py`, `ai/agent.py`, `ai/tools/`, `ai/llm/` | CLI `--once/--loop`, агентный цикл `max_steps`, инструменты через репозитории, AsyncOpenAI-клиент с ретраями/breaker/journal, провайдеры external/deepseek/local |
| RAG | `rag/` | чанкинг markdown, e5-эмбеддинги, FAISS/вектор, BM25, RRF, cross-encoder, оценка, кэш по mtime, файловый лок индекса, заметки инцидентов |
| Данные | `db/`, `alembic/` | SQLAlchemy 2.0 async + aiosqlite, WAL, репозитории, миграции 0001–0006; очередь инцидентов — таблица `incidents` (не Redis) |
| Наблюдение за сервисами | `logscan/`, `supervisor/sitecustomize.py`, `client/` (`manager_client`) | AST-шаблоны логов (`python_logging`/`sitecustomize`/`custom`), JSONL-обёртка stdout/stderr без правки кода, push-клиент `manager-client` (wheel, без спама ошибками: backoff + троттлинг) |
| Расширения | `plugins/`, `ai/tools/`, `tools/`, `ai_tools/`, `plugins/` рядом с exe/cwd | автоподключение плагинов и инструментов; встроенные плагины RAG/логов/LLM |
| Наблюдаемость | `observability/`, `web/metrics.py` | Sentry только при `SENTRY_DSN`; собственные HTTP/бизнес-метрики в формате Prometheus; `/health /ready /stats /metrics` |
| Оконный режим | `desktop/` (`app.py`, `server.py`, `instance.py`, `state.py`, `console.py`) | pywebview-окно поверх веб-консоли: `run.py --desktop`, frozen exe без аргументов = desktop; attach к уже запущенному менеджеру/службе (не останавливает его) или собственный uvicorn в фоновом потоке (останавливается при закрытии окна; push/external-сервисы не трогаются); single-instance через `data/desktop.lock` + IPC-активацию; состояние окна в `data/desktop.json`, профиль webview в `data/webview/`; меню/горячие клавиши, внешние ссылки в системный браузер; скрытие консоли Windows у frozen-exe; `/health` отдаёт `X-Manager-Service` для распознавания |
| Упаковка | `Dockerfile`, `docker-compose.yml`, `manager_services.spec`, `client/pyproject.toml`, `scripts/build_exe.py`, `mkdocs.yml`, `scripts/push_docs.py`, `scripts/publish_tools.py` | контейнер, PyInstaller onefile + zip с `docs/`/`knowledge/`/wheel `manager_client`, wheel клиента в GitHub Release, бинарники tools в релизе `tools-v1`, MkDocs-сайт и деплой; в spec — `desktop`/`webview`/`web`, `assets/icon.{png,ico}` |
| Служба ОС | `installer/` (`common.py`, `windows.py`, `linux.py`, `cli.py`), `scripts/install_service.bat|.sh`, `uninstall_service.bat|.sh` | `run.py service install|uninstall|start|stop|restart|status`: Windows — WinSW.NET462 2.15.0 (автоскачивание в `data/service` с проверкой SHA-256, SCM-учётка из `whoami`/`--account` или LocalSystem, пароль не хранится в XML, логи WinSW в `logs/service/`; при нехватке прав — самоповышение через UAC `ShellExecuteExW("runas")` с ожиданием и паузой на ошибке в окне администратора), Linux — systemd unit `/etc/systemd/system/<name>.service` (`User` из `SUDO_USER`/`--user`, journald, `Restart=on-failure`, `KillMode=mixed`); `--dry-run`, ожидание `/health` |

## 4. Потоки данных

### 4.1. От сервиса к знаниям и отчёту

```
managed-сервис → sitecustomize → logs/<service>.out.log|err.log (JSONL)
external-сервис → GET health_url → статус online/offline
push-сервис → POST /api/heartbeat + /api/services/<name>/logs → БД + logs/

source_path (managed) → «Собрать логи» → logscan (AST) →
knowledge/<service>/<service>_logs.md + manual.md (ручной, не перезаписывается)

knowledge/**.md → rag_index → data/index/chunks.jsonl + vectors.npy →
rag.cache (mtime) + перезапуск AI Worker

incident (POST /api/incidents, авто-инцидент или retry) → incidents.status=pending
→ AI Worker claim (lease/fencing) → агентный цикл (LLM + tools) →
   ├ get_service_status / get_recent_logs / get_restart_history
   ├ search_similar_incidents (RAG: BM25+вектор+реранкер)
   └ restart_service (выключен по умолчанию, allowlist)
→ ai_analyses (root_cause, recommendation, tokens_used, steps, error)
→ /incidents/{id}, /reports, REST API
→ (опционально) knowledge/<service>/incidents.md + отложенная переиндексация
```

### 4.2. Фоновые задачи и отзывчивость

- Плагины (`collect_logs`, `rag_index`, `rag_search`, `rag_eval`, `llm_check`) и
  длительные операции идут через `JobManager` в отдельных потоках с прогрессом
  0–100 и блокировкой по `lock_key`; дубль возвращает 409 с активной задачей.
- Поток задачи получает пониженный приоритет (`runtime/priority.py`), а
  `rag.evaluate` отдаёт GIL между запросами, чтобы HTTP-цикл и heartbeat-логи
  сервисов не ловили таймауты во время оценки/индексации.
- `Embedder` и `Reranker` сначала загружают модель из локального кэша HF
  (`local_files_only=True`) и только при отсутствии кэша идут в сеть — иначе
  проверка Hub/429 подвешивала оценку на 2%.

## 5. Ключевые решения

- **Один локальный процесс-консоль**: FastAPI + фоновые задачи; отдельный
  AI Worker как процесс (`ai_worker`) — падение LLM/воркера не ломает UI.
- **Очередь без внешнего брокера**: таблица `incidents` в SQLite с WAL,
  атомарным claim/lease/heartbeat/fencing и retry/backoff (`LLM_MAX_ATTEMPTS`).
- **Настройки из веба**: `.env` — единственный источник истины; сохранение
  применяет значения, перезапускает AI Worker и при смене параметров индекса
  запускает переиндексацию. Секреты и опасные пути защищены.
- **RAG локальный и гибридный**: мультиязычная e5-small + BM25 + RRF +
  cross-encoder mmarco на CPU; индекс — `chunks.jsonl` + `vectors.npy`
  (FAISS IndexFlatIP с numpy-fallback), доступ под файловым локом. BM25 не
  кросс-язычный, поэтому корпус и golden set содержат RU и EN.
- **LLM подключаема**: `LLM_PROVIDER=external|deepseek|local`; внешние ключи
  не попадают в GET API, локальный `llama-server` управляется как процесс.
- **Безопасность**: Host/Origin проверяются всегда, `APP_TOKEN` (Bearer/Basic/
  X-API-Token/cookie), запрет не-loopback без токена, аудит `data/audit.jsonl`,
  валидация имён/путей, ИИ по умолчанию только рекомендует.
- **Расширяемость**: плагины, инструменты (`AgentTool`), парсеры логов
  (`LogSourceParser`), внешние каталоги `plugins/` и `ai_tools/` рядом с exe.
- **Авто-инциденты**: падение managed-процесса, health-check, TTL heartbeat,
  ERROR/CRITICAL в err.log (окно + дедупликация) → pending-инцидент и Telegram.
- **Оконный режим — опциональный слой, не меняющий веб/службу**: pywebview
  импортируется лениво; если на целевом порту уже отвечает менеджер (служба
  ОС), окно подключается и при закрытии ничего не останавливает; иначе
  поднимает собственный uvicorn в потоке и гасит его при закрытии. Push и
  external-сервисы — отдельные программы/службы, окном не управляются.
  Повторный запуск активирует существующее окно (`desktop.lock` + IPC).
- **Упаковка**: Docker и PyInstaller onefile (шаблоны/статика/supervisor внутри
  exe, данные и `.env` рядом с exe); сборка и упаковка — `scripts/build_exe.py`,
  документация — MkDocs + `scripts/push_docs.py`, CI собирает exe и сайт.
  Один exe: frozen без аргументов = `--desktop`, CLI/служба — с явными
  аргументами.

## 6. Что смотреть дальше

- [[entities/supervisor-layer]], [[entities/rag-pipeline]], [[entities/ai-worker]],
  [[entities/web-api]], [[entities/web-console]]
- Пользовательская документация: `docs/01-architecture.md`,
  `docs/04-services-and-logs.md` (режимы и настройка), `docs/10-operations-and-troubleshooting.md`.
