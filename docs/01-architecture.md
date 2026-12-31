# Архитектура и поток данных

## Общая идея

Проект вырос из учебного «менеджера сервисов» (pm2 + логи + RAG + AI Worker +
FastAPI-дашборд) в локальную веб-консоль, которая умеет работать с реальными
сторонними сервисами:

- сервис добавляется в консоли указанием пути к исходникам (строкой);
- консоль может запускать/останавливать его процесс и собирать его логи;
- из исходного кода сервиса извлекаются шаблоны логов и складываются в базу
  знаний (`knowledge/<service>/`);
- база знаний индексируется RAG-конвейером;
- инцидент по сервису разбирает LLM-агент с инструментами (логи, RAG, статус,
  история перезапусков, при разрешении — перезапуск);
- LLM можно использовать внешнюю (OpenCode Go) или локальную (`llama-server`),
  переключатель — в веб-интерфейсе.

## Компоненты

| Компонент | Где лежит | Назначение |
|---|---|---|
| Единая точка запуска | `run.py` | Запускает uvicorn с `web.app:app`; при старте инициализирует БД и автозапускает дочерние процессы |
| Веб-консоль | `web/app.py`, `web/templates/` | Страницы Jinja2, REST API, плагины, настройки, процессы, мониторинг |
| Фоновые задачи | `web/jobs.py` | Потоки с прогрессом 0–100, результатом/ошибкой и блокировками по `lock_key` |
| Менеджер процессов | `runtime/` | `supervisor.py` (`ProcessSupervisor`: политика, autostart, статусы), `process.py` (`ManagedProcess`), `lifecycle.py` (State), `backends/` (managed + pm2), `platform/windows.py` (Job Object/taskkill), `logs.py`; `process_manager.py` — совместимый реэкспорт. Статусы сервисов реконсилируются в БД фоновой задачей `application/status_reconciler.py` |
| Настройки | `app_config.py` | Чтение/атомарная запись `.env`, значения по умолчанию, ключ внешней LLM |
| Плагины | `plugins/` | Автоподключаемые классы `Plugin`: RAG-индекс, поиск, оценка, сбор логов, проверка LLM |
| Сбор шаблонов логов | `logscan/` | AST-парсеры `python_logging`, `sitecustomize`, `custom`; запись markdown в `knowledge/` |
| RAG | `rag/` | Чанкинг markdown, эмбеддинги e5, BM25 + вектор (RRF), cross-encoder, оценка, кэш индекса |
| AI Worker и агент | `ai/worker.py` (CLI), `application/incident_queue.py`, `application/incident_processor.py`, `application/worker_runner.py`, `ai/agent.py`, `ai/llm.py`, `ai/tools.py` | Очередь инцидентов (claim/lease/fencing в `IncidentRepository`), агентный цикл, LLM-клиент, инструменты через репозитории, журнал запросов |
| Слой данных | `db/models.py`, `db/session.py`, `alembic/` | SQLite (WAL) + SQLAlchemy 2.0 async + aiosqlite; таблицы сервисов/инцидентов/анализов/рестартов |
| Наблюдаемость | `observability/`, `/health` `/ready` `/stats` `/metrics` | Sentry (по DSN), метрики HTTP и бизнес-метрики в формате Prometheus |
| Legacy-супервизор | `supervisor/sitecustomize.py`, `services/`, `ecosystem.config.js`, `scripts/`, `manager_services.bat` | Исходный слой Недели 1: pm2 + 5 демо-сервисов, JSONL-обёртка stdout/stderr, старые CLI и bat |

## Как всё запускается

1. `python run.py` запускает `uvicorn` с приложением `web.app:app`.
2. В lifespan FastAPI:
   - `init_db()` создаёт таблицы (если их нет) и досоздаёт новые колонки
     `services` в существующей SQLite-БД;
   - сервисы из таблицы `services` синхронизируются в `ProcessManager`
     (`sync_services`);
   - `ProcessManager.autostart()` поднимает:
     - `ai_worker` (`python -m ai.worker --loop`), если `AUTOSTART_WORKER=1`
       и процесс `ai_worker` не найден в pm2;
     - `llama_server`, если `LLM_PROVIDER=local` и `AUTOSTART_LLM=1`
       (и файлы бинаря/модели существуют);
     - сервисы с `autostart=True`, если их имени нет среди процессов pm2.
3. При остановке веб-приложения (Ctrl+C) управляемые дочерние процессы
   останавливаются (`taskkill /T /F` на Windows — завершается и дерево
   venv-лаунчера). Дополнительно все дочерние процессы привязаны к Windows
   Job Object с `KILL_ON_JOB_CLOSE`: если консоль закрыли аварийно и
   `shutdown()` не успел выполниться, ОС сама завершит процессы и отпустит
   файлы БД/логов.

Если процессы уже подняты через pm2 (legacy-режим `manager_services.bat`),
менеджер не создаёт дубли: `status()` объединяет pm2-процессы и управляемые,
а `restart_ai_worker()` умеет перезапускать worker через `pm2 restart ai_worker`.

## Поток данных: от кода сервиса до ответа ИИ

```
Исходники сервиса (source_path)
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

## Жизненный цикл процесса сервиса

```
Сервис создан/изменён в БД (имя, source_path, logging_type, start_command, autostart)
        │
        ▼
ProcessManager.register_service(...)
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
| `logs/` | Логи процессов: `<service>.out.log/.err.log`, `ai_worker.*`, `llama-server.*`, дампы потоков |
| `.env` | Настройки и секреты, редактируются на `/settings`; в `.gitignore` |

## Ключевые архитектурные решения

- **Всё локально**: консоль слушает `127.0.0.1:8000`, БД — SQLite, очереди
  Redis нет (таблица `incidents` со статусами).
- **Расширяемость через классы**: инструменты агента (`AgentTool`), плагины
  (`Plugin`), парсеры логирования (`LogSourceParser`) — новые сущности
  добавляются наследниками и реестрами, без правки оркестрации.
- **ИИ только рекомендует**: `restart_service` по умолчанию отключён.
- **Без правки кода наблюдаемых сервисов**: шаблоны извлекаются статически
  (AST), runtime-логи структурируются `supervisor/sitecustomize.py` через
  `PYTHONPATH`.
- **Настройки из веба**: `.env` — источник истины; сохранение применяет
  изменения и перезапускает AI Worker (а при смене параметров индекса —
  запускает переиндексацию).
- **Единая точка входа**: `run.py`; legacy-скрипты `scripts/` и
  `manager_services.bat` сохранены для совместимости.
