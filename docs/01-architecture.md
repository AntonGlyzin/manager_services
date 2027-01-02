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

### Как выбрать режим

- `managed` — консоль владеет жизненным циклом процесса: запускает его при
  `autostart`/по кнопке, останавливает при своём завершении, а на Windows
  дочерние процессы привязаны к Job Object с `KILL_ON_JOB_CLOSE` (при аварийном
  падении менеджера ОС завершит их). Автоперезапуска у managed-сервисов нет:
  падение фиксируется инцидентом, но процесс не поднимается. Подходит для
  локальной разработки, демо и сервисов, которыми действительно должен владеть
  менеджер.
- `external` — минимум интеграции: нужен только HTTP-эндпоинт health-check
  (GET, 2xx/3xx; `/health` — лишь пример, подойдёт любой существующий
  неавторизованный URL, тело ответа не проверяется). Кода менеджера в сервисе
  нет, но доступен только статус «жив/не жив» — без логов, статистики и
  диагностического снимка. Если HTTP-эндпоинта нет вовсе (фоновый воркер) —
  это не `external`, а `push`.
- `push` — сервис живёт своим оркестратором (systemd, Docker, pm2, отдельная
  машина); менеджер принимает heartbeat, логи и диагностику. Требует
  подключить `manager_client` (или слать HTTP-запросы вручную). При недоступности
  менеджера сервис продолжает работать, клиент уходит в backoff. Если сервис —
  служба Windows, unit systemd, процесс pm2 или обычный локальный процесс на
  машине менеджера, можно задать управление (`control_type`/`control_target`
  для `sc.exe` / `systemctl` / `pm2`, либо `control_type=pid` — adopt по PID из
  heartbeat с проверкой идентичности процесса), и консоль сможет выполнять
  start/stop/restart.

`pm2` — не значение `Service.mode`, а отдельный бэкенд/источник процесса
(`source: "pm2"`): pm2-процессы, managed-процессы и виртуальные строки
`external`/`push` показываются в одной таблице процессов без дублей по имени.
Режимы можно смешивать: один сервис запущен через pm2, другой работает в
`push`, третий наблюдается как `external`. Если managed-сервис с тем же именем
уже запущен в pm2, менеджер не создаёт дубль, а статус берёт из pm2.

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

## Жизненный цикл external-сервиса

```
Сервис создан/изменён в БД (mode=external, name, health_url)
        │  процесс не регистрируется в ProcessSupervisor,
        │  source_path/start_command/autostart очищаются
        ▼
ServiceHealthMonitor: GET health_url каждые SERVICE_HEALTH_INTERVAL
        │  таймаут SERVICE_HEALTH_TIMEOUT; 2xx/3xx = жив
        │
        ├─ успех → status=online (при восстановлении — уведомление up)
        │
        └─ неудача → счётчик неудач подряд
                     │  < SERVICE_HEALTH_FAILURES → статус не меняется
                     ▼
              SERVICE_HEALTH_FAILURES неудач подряд
                     │
                     ▼
              status=offline → pending-инцидент (AUTO_INCIDENT_ENABLED,
              cooldown AUTO_INCIDENT_COOLDOWN) + Telegram
                     │
                     ▼
              следующий успешный GET → status=online + уведомление up

start/stop/restart через API/дашборд запрещены (400):
жизненным циклом процесса управляет внешний оркестратор
```

## Жизненный цикл push-сервиса

```
Сервис запущен своим оркестратором + manager_client.auto_install("<name>")
        │  (или ручные POST /api/heartbeat и /api/services/<name>/logs)
        ▼
POST /api/heartbeat (раз в heartbeat_interval, по умолчанию 15 с)
        │  service_name + pid, threads, cpu, memory_mb, peak_memory_mb,
        │  uptime_seconds, handles, hostname, python_version, client_version,
        │  произвольные поля (extra_provider)
        ▼
HeartbeatService: last_heartbeat_at, heartbeat_payload, status=online
        │
        ├─ POST /api/services/<name>/logs (level, stream, msg)
        │     │  порог PUSH_LOG_MIN_LEVEL (по умолчанию ERROR)
        │     ├─ ERROR/CRITICAL → logs/<name>.err.log → LogIncidentWatcher
        │     │     → pending-инцидент (cooldown) + Telegram
        │     │     → запрос диагностики → клиент шлёт последние ~200 логов
        │     │       на /diagnostics → logs/<name>.snapshot.log (TTL 120 с)
        │     └─ прочие уровни → logs/<name>.out.log (могут отбрасываться)
        │
        ▼
ServiceHealthMonitor проверяет TTL
        ├─ status=stopped (ручной стоп) → не offline и без инцидента
        ├─ окно тишины SERVICE_CONTROL_GRACE после ручного start/restart
        ├─ heartbeat свежий → online
        └─ нет heartbeat дольше SERVICE_HEARTBEAT_TTL → offline →
           pending-инцидент + Telegram
                     │
                     ▼
        следующий heartbeat → online + уведомление up

Опциональное управление (control_type: windows_service | systemd | pm2 | pid):
        действие ▶/■/↻ → sc.exe / systemctl / pm2 по control_target
        или pid-adopt: проверка hostname, start_time и executable из heartbeat
        → stop/restart/start; запуск по source_path/start_command (detached)
        → обновление services.status, last_control_at, аудит process.action

Менеджер недоступен → клиент не роняет сервис: backoff (до 15 с),
диагностика в исходный stderr с троттлингом;
без control_type start/stop/restart через API/дашборд запрещены (400)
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
