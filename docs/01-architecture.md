# Архитектура и поток данных

## Общая идея

`manager_services` — локальная веб-консоль, которая наблюдает за сервисами,
собирает их логи, строит базу знаний и разбирает инциденты с помощью RAG и
LLM-агента. Код наблюдаемых сервисов менять не нужно.

- сервис добавляется в консоли в одном из трёх режимов — `managed` (процесс
  запускает консоль), `external` (health-check по URL) или `push` (сервис сам
  шлёт heartbeat и логи через `manager_client.py`);
- для `managed` консоль может запускать/останавливать процесс, собирать его
  stdout/stderr (JSONL через `sitecustomize`) и извлекать шаблоны логов из
  исходного кода (AST) в `knowledge/<service>/`;
- база знаний индексируется RAG-конвейером (e5 + BM25/вектор + реранкер);
- инцидент по сервису разбирает LLM-агент с инструментами (логи, RAG, статус,
  история перезапусков, при разрешении — перезапуск);
- LLM можно использовать внешнюю (OpenCode Go), DeepSeek API или локальную
  (`llama-server`), переключатель — в веб-интерфейсе.

## Компоненты

| Компонент | Где лежит | Назначение |
|---|---|---|
| Единая точка запуска | `run.py` | Запускает uvicorn с `web.app:app`; uvicorn/lifespan инициализирует БД и автозапускает дочерние процессы |
| Веб-консоль | `web/` (`factory.py`, `container.py`, `routers/`, `templates/`) | Страницы Jinja2, REST API, плагины, настройки, процессы, мониторинг, SQLAdmin, `/documentation` |
| Прикладной слой | `application/` | Use cases без FastAPI: каталог сервисов, инциденты и их очередь, процессный сервис, настройки, плагины, фоновые задачи `JobManager`, фоновые мониторы |
| Менеджер процессов | `runtime/` | `ProcessSupervisor` (политика, autostart, статусы), `ManagedProcess`, `lifecycle.py` (State), `backends/` (managed + pm2), `platform/windows.py` (Job Object/taskkill), `logs.py`, `priority.py` (понижение приоритета фоновых потоков) |
| Настройки | `settings/` (`schema.py`, `store.py`, `env.py`), фасад `app_config.py` | Единая схема параметров/групп UI, валидация, атомарная запись `.env`, секреты не отдаются в API |
| Плагины | `plugins/`, `application/plugin_worker.py`, `application/plugin_process.py` | Автоподключаемые классы `Plugin` (`execution=thread|process|service`): RAG-индекс/поиск/оценка, сбор логов, проверка LLM; тяжёлые (`process`) — в постоянном managed-процессе `plugin_worker`; лимит CPU-потоков `RAG_CPU_THREADS` |
| Сбор шаблонов логов | `logscan/` | AST-парсеры `python_logging`, `sitecustomize`, `custom`; запись markdown в `knowledge/` |
| RAG | `rag/` | Чанкинг markdown, эмбеддинги e5, BM25 + FAISS/вектор (RRF), cross-encoder, оценка, кэш индекса, файловый лок |
| AI Worker и агент | `ai/worker.py` (CLI), `application/incident_queue.py`, `application/incident_processor.py`, `ai/agent.py`, `ai/tools/`, `ai/llm/` | Очередь инцидентов (claim/lease/fencing в `IncidentRepository`), агентный цикл, LLM-клиент, инструменты, журнал запросов |
| Слой данных | `db/models.py`, `db/session.py`, `db/repositories/`, `alembic/` | SQLite (WAL) + SQLAlchemy 2.0 async + aiosqlite; таблицы сервисов/инцидентов/анализов/рестартов |
| Наблюдаемость | `observability/`, `web/metrics.py`, `/health` `/ready` `/stats` `/metrics` | Sentry (по DSN), метрики HTTP и бизнес-метрики в формате Prometheus |
| Push-клиент | `client/` (`manager-client`, wheel) | Клиент для сервисов: heartbeat со статистикой (`client_version`) и пересылка логов в менеджер (stdlib, без спама ошибками) |
| Супервизор логов | `supervisor/sitecustomize.py` | JSONL-обёртка stdout/stderr + faulthandler через `PYTHONPATH` (managed-процессы) |
| Упаковка и документация | `Dockerfile`, `manager_services.spec`, `scripts/build_exe.py`, `mkdocs.yml`, `scripts/push_docs.py` | Контейнер, Windows exe + zip, MkDocs-сайт и публикация на GitHub Pages |

## Режимы сервиса

| Режим | Что делает консоль | Где живут данные | При проблеме |
|---|---|---|---|
| `managed` | Запускает процесс из `source_path`/`start_command`, собирает stdout/stderr | `logs/<service>.out.log`/`.err.log`, знания из исходников | `errored`/`offline` → инцидент + Telegram |
| `external` | Не запускает процесс, периодически опрашивает `health_url` | статус в БД, URL в таблице процессов | после N неудач → `offline` + инцидент + Telegram |
| `push` | Принимает heartbeat/статистику и логи по HTTP | `heartbeat_payload`, `last_heartbeat_at`, `logs/` | нет heartbeat дольше TTL → `offline` + инцидент + Telegram |

Подробно поля и настройка описаны в
[04-services-and-logs.md](04-services-and-logs.md#режимы-сервисов).

## Как всё запускается

1. `python run.py` запускает `uvicorn` с приложением `web.app:app`.
2. В lifespan FastAPI:
   - `init_db()` создаёт таблицы (если их нет) и досоздаёт новые колонки
     `services` в существующей SQLite-БД;
   - сервисы из таблицы `services` синхронизируются в `ProcessSupervisor`
     (`sync_services` — только `managed`);
   - `autostart()` поднимает:
     - `ai_worker` (`python -m ai.worker --loop`), если `AUTOSTART_WORKER=1`
       и процесс `ai_worker` не найден в pm2;
     - `llama_server`, если `LLM_PROVIDER=local` и `AUTOSTART_LLM=1`
       (и файлы бинаря/модели существуют);
     - managed-сервисы с `autostart=True`, если их имени нет среди процессов pm2;
   - запускаются фоновые мониторы: `StatusReconciler`, `ServiceHealthMonitor`,
     `LogIncidentWatcher`.
3. При остановке веб-приложения (Ctrl+C) управляемые дочерние процессы
   останавливаются (`taskkill /T /F` на Windows). Дополнительно они привязаны к
   Windows Job Object с `KILL_ON_JOB_CLOSE`.

Если процессы уже подняты через pm2, менеджер не создаёт дубли: `status()`
объединяет pm2-процессы и управляемые, а `restart_ai_worker()` умеет
перезапускать worker через `pm2 restart ai_worker`.

## Поток данных: от кода сервиса до ответа ИИ

```
managed-сервис ──sitecustomize──► logs/<service>.out.log / .err.log (JSONL)
external-сервис ──GET health_url──► статус online/offline
push-сервис ──POST /api/heartbeat + /logs──► heartbeat_payload + logs/

Исходники сервиса (source_path, только managed)
        │  кнопка «Собрать логи» / плагин collect_logs (logscan: AST)
        ▼
knowledge/<service>/<service>_logs.md   +   knowledge/<service>/manual.md
        │  кнопка «Переиндексировать RAG» / плагин rag_index
        ▼
data/index/chunks.jsonl + data/index/vectors.npy   (RAG-индекс)
        │  после сборки: сброс кэша rag.cache + перезапуск AI Worker
        ▼
Инцидент (таблица incidents, status=pending)
        │  AI Worker (отдельный процесс, опрос очереди)
        ▼
Агентный цикл (LLM + инструменты)
   ├─ get_recent_logs      → logs/<service>.out.log / .err.log (JSONL)
   ├─ search_similar_incidents → RAG-поиск (BM25 + вектор + реранкер)
   ├─ get_service_status   → таблица services / последние инциденты
   ├─ get_restart_history  → таблица restart_history
   └─ restart_service      → отключён по умолчанию (ALLOW_RESTART=0)
        ▼
ai_analyses (root_cause, recommendation, tokens_used)
        │
        ▼
Дашборд /incidents/{id}, /reports, REST API
```

## Жизненный цикл managed-процесса

```
Сервис создан/изменён в БД (mode=managed, name, source_path, logging_type,
start_command, autostart)
        │
        ▼
ProcessSupervisor.register_service(...)
        │  build_service_process:
        │    start_command → как указано;
        │    иначе каталог → main.py / app.py / __main__.py / run.py;
        │    иначе .py-файл → python <файл>
        │  env: PYTHONPATH=supervisor (+существующий), SERVICE_NAME, PROJECT_ROOT
        ▼
managed-процесс: start/stop/restart (кнопки ▶/■/↻ на дашборде)
        │
        ├─ stdout → logs/<service>.out.log   (JSONL через sitecustomize)
        └─ stderr → logs/<service>.err.log
        │
        ▼
статус сервиса в БД (online/stopped/errored) + запись RestartHistory при рестарте
```

## Хранилища и артефакты

| Путь | Что |
|---|---|
| `data/app.db` | SQLite: `services`, `incidents`, `ai_analyses`, `restart_history` (WAL) |
| `data/index/` | RAG-индекс: `chunks.jsonl`, `vectors.npy` |
| `data/golden_set.json` | Экзамен для оценки качества RAG: `[{"query": ..., "relevant": [chunk_id, ...]}]` |
| `data/ai_requests.jsonl` | Журнал запросов/ответов LLM (аудит, токены, ошибки) |
| `knowledge/` | Корпус знаний RAG: общие `*.md` в корне и каталоги сервисов `<service>/` |
| `logs/` | Логи процессов: `<service>.out.log/.err.log`, `ai_worker.*`, `llama-server.*`, `manager.log` (ротация FastAPI/uvicorn), дампы потоков |
| `.env` | Настройки и секреты, редактируются на `/settings`; в `.gitignore` |

## Ключевые архитектурные решения

- **Всё локально**: консоль слушает `127.0.0.1:8000`, БД — SQLite, очереди
  Redis нет (таблица `incidents` со статусами и lease/fencing).
- **Три режима сервисов**: managed (полный контроль процессов и логов),
  external (health-check), push (heartbeat/логи от сервиса по HTTP).
- **Расширяемость через классы**: инструменты агента (`AgentTool`), плагины
  (`Plugin`), парсеры логирования (`LogSourceParser`) — новые сущности
  добавляются наследниками и реестрами, без правки оркестрации.
- **ИИ только рекомендует**: `restart_service` по умолчанию отключён.
- **Без правки кода наблюдаемых сервисов**: шаблоны извлекаются статически
  (AST), runtime-логи структурируются `supervisor/sitecustomize.py` через
  `PYTHONPATH` или принимаются по HTTP (push).
- **Настройки из веба**: `.env` — источник истины; сохранение применяет
  изменения и перезапускает AI Worker (а при смене параметров индекса —
  запускает переиндексацию).
- **Отзывчивость консоли**: тяжёлые фоновые задачи идут с пониженным
  приоритетом потока, RAG-модели грузятся из локального кэша HF, а
  `manager_client` не спамит ошибками и не блокирует сервис при недоступном
  менеджере.
- **Единая точка входа**: `run.py`; `ecosystem.config.js` оставлен для
  опционального запуска через pm2, основной сценарий от него не зависит.
