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

Все 4 недели плана реализованы.

## Карта репозитория

```
manager_services.bat  # start / stop / restart / status всего проекта (корень)
ecosystem.config.js   # pm2: 5 приложений, логи, PYTHONPATH=supervisor
services/             # 5 демо-сервисов (plain-text логи, смесь RU+EN)
  _base.py            # общий каркас (run_forever)
  svc_auth.py … svc_reports.py
supervisor/
  sitecustomize.py    # JSONL-обёртка stdout/stderr + faulthandler (внедрение)
rag/                  # RAG-конвейер (Неделя 2)
db/                   # слой данных: SQLAlchemy 2.0 async + aiosqlite (WAL)
  models.py           # Service, Incident, AiAnalysis, RestartHistory
  session.py          # async engine/session + init_db
ai/                   # AI Worker (Неделя 3)
  config.py           # параметры LLM/агента (env)
  llm.py              # клиент llama-server (/v1), таймаут, circuit breaker, JSONL-журнал
  tools.py            # 5 инструментов агента (whitelist, без eval)
  agent.py            # агентный цикл с предохранителем max_steps
  worker.py           # очередь → агент → ai_analyses
  presets.py          # готовые сценарии инцидентов (для дашборда/CLI)
web/                  # FastAPI-слой (Неделя 4)
  app.py              # страницы Jinja2 + REST API + мониторинг + middleware
  queries.py          # выборки/агрегаты из БД (без ИИ)
  metrics.py          # свои метрики + формат Prometheus
  admin.py            # SQLAdmin ModelView'ы (/admin)
  templates/          # base.html, index.html, incident.html, reports.html
alembic/              # миграции схемы БД (alembic.ini, env.py, versions/)
observability/        # Sentry (__init__.py) + Prometheus (prometheus.yml, alerts.yml)
tools/prometheus/     # бинарь Prometheus v3.17.0 (в .gitignore)
knowledge/            # корпус знаний: log_templates/incidents/deploys/runbook
data/
  golden_set.json     # экзамен: запрос → релевантные чанки
  index/              # собранный индекс (chunks.jsonl + vectors.npy) — артефакт
  app.db              # SQLite (артефакт)
  ai_requests.jsonl   # журнал запросов ИИ (артефакт)
scripts/              # install_pm2 / start_all / stop_all / status / rag_* /
                      # init_db / simulate_incident / run_worker / show_incidents /
                      # run_web / start_llm.ps1 / stop_llm.ps1
logs/                 # рантайм-логи pm2 (артефакт)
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

Всё одной командой (корневой `manager_services.bat`):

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
