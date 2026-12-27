# manager_services

Учебный проект «менеджер сервисов»: супервизор процессов + сбор логов, поверх
которого растут RAG и агентный цикл (см. `решение.txt`).

**Готово:**
- **Задание 1 (Неделя 1):** pm2 запускает 5 наблюдаемых Python-сервисов,
  перезапускает их при падении, собирает stdout/stderr в файлы; в каждый сервис
  через `PYTHONPATH` внедряется `supervisor/sitecustomize.py` — **без изменения
  кода сервисов**.
- **Задание 2 (Неделя 2):** RAG-конвейер: чанки → эмбеддинги → гибридный поиск
  (BM25 + вектор) → реранкинг cross-encoder'ом → оценка на golden set.

---

## Запуск и остановка одной командой

В корне проекта — `manager_services.bat`:

```bat
manager_services.bat start     :: запустить всё: llama-server (:8080), Prometheus (:9090),
                               :: init_db и pm2-стек (5 сервисов + ai_worker + web_api)
manager_services.bat stop      :: остановить всё (pm2-стек, llama-server, Prometheus)
manager_services.bat restart   :: перезапустить pm2-стек
manager_services.bat status    :: статус pm2 + хвост логов
```

Без аргумента — интерактивное меню (1–4). После `start`: дашборд
<http://127.0.0.1:8000/>, Prometheus <http://127.0.0.1:9090>.
(Важно для разработки: `pm2` — это `pm2.cmd`, поэтому внутри `.bat` его
вызывают только через `call pm2 ...`.)

---

## Задание 1 — супервизор и логи

### Идея структуры логов

Сервисы пишут **обычный plain-text** в консоль (как реальные сервисы).
Слой внедрения перехватывает stdout/stderr и превращает **каждую строку**
в одну JSON-запись (JSONL):

```json
{"ts":"2026-12-27T12:00:00.000+03:00","level":"INFO","service":"svc_auth","pid":1234,"stream":"stdout","msg":"INFO     user=42 authenticated via access token"}
```

Уровень (`level`) выводится из текста строки (INFO/WARNING/ERROR/...).
Так «plain-text-сервисы» становятся источником структурированных данных
для будущего AI Worker, и их код менять не нужно.

### Быстрый старт

```powershell
# 1. один раз: поставить pm2 + pm2-logrotate
powershell -ExecutionPolicy Bypass -File scripts\install_pm2.ps1

# 2. запустить всё вместе с проектом
powershell -ExecutionPolicy Bypass -File scripts\start_all.ps1

# 3. посмотреть статус и хвост логов
powershell -ExecutionPolicy Bypass -File scripts\status.ps1
# или вживую:
pm2 logs
```

Остановить:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\stop_all.ps1
```

### Переменные окружения (супервизор)

- `PYTHON_BIN` — путь к интерпретатору, если `python` в PATH не тот.
- `DUMP_INTERVAL` — период дампа потоков в секундах (по умолчанию `60`).

---

## Задание 2 — RAG-конвейер

Индексируем **знания**, а не сырые логи (п.6 решения): шаблоны логов,
исторические инциденты, деплои и правила. Цепочка:

```
knowledge/*.md → чанкинг по разделам (~400, перекрытие ~80)
→ эмбеддинги (multilingual-e5-small, префиксы query:/passage:)
→ гибридный поиск: BM25 + вектор, слияние через RRF
→ реранкинг cross-encoder'ом (mmarco-mMiniLMv2) по ~10 кандидатам → top-3
→ оценка на golden set (hit rate @ k, MRR)
```

### Смешанные языки

Сервисы пишут логи на смеси RU + EN (уровень `INFO/WARNING/ERROR` — всегда
английский). Поэтому `knowledge/log_templates.md` документирует **оба** варианта
шаблонов, а `data/golden_set.json` содержит и английские, и русские вопросы.
Причина: вектор (e5) и реранкер (mmarco) мультиязычные и тянут кросс-язык, но
**BM25 кросс-язык не умеет** — русский запрос к английскому корпусу даёт 0
совпадений. Язык реальных запросов обязан присутствовать в корпусе.

### Структура RAG

```
rag/
  config.py         # параметры (модели, размеры, top-k), переопределяются env
  chunking.py       # чанкинг markdown по разделам + окна с перекрытием
  embeddings.py     # e5 с префиксами query:/passage:
  vector_store.py   # FAISS IndexFlatIP, numpy-fallback
  bm25_index.py     # BM25 (rank_bm25)
  hybrid.py         # Reciprocal Rank Fusion (RRF)
  reranker.py       # cross-encoder
  pipeline.py       # RagPipeline: build()/load()/search()
  evaluate.py       # hit rate @ k, MRR
knowledge/          # корпус знаний: log_templates / incidents / deploys / runbook
data/
  golden_set.json   # запрос → релевантные чанки
  index/            # собранный индекс (chunks.jsonl + vectors.npy)
scripts/
  rag_index.py      # построить индекс
  rag_search.py     # поиск из консоли
  rag_eval.py       # оценка на golden set (до/после реранкинга)
```

### Запуск RAG

```powershell
# один раз: зависимости
python -m pip install -r requirements.txt

# собрать индекс (первый раз скачает модели)
python scripts\rag_index.py

# поиск
python scripts\rag_search.py "payment gateway timeout"
python scripts\rag_search.py "brute force on login" --no-rerank

# оценка качества
python scripts\rag_eval.py
```

### Переменные окружения (RAG)

- `RAG_EMBED_MODEL` — модель эмбеддингов (по умолчанию `intfloat/multilingual-e5-small`).
- `RAG_RERANK_MODEL` — cross-encoder (по умолчанию `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`).
- `RAG_DEVICE` — `cpu` / `cuda` (по умолчанию `cpu`).
- `RAG_CHUNK_SIZE`, `RAG_CHUNK_OVERLAP`, `RAG_FINAL_TOPK`, `RAG_RRF_K` — тонкая настройка.

---

## Задание 3 — AI Worker, агентный цикл, локальная LLM

Инцидент → автоматический анализ → отчёт. Отдельный процесс **AI Worker**
забирает инциденты из очереди (таблица `incidents` в SQLite, статусы
`pending → analyzing → done / failed`), прогоняет ручной агентный цикл
(LLM решает, Python исполняет) с инструментами и пишет результат в
`ai_analyses`.

### Структура

```
db/                    # SQLite + SQLAlchemy 2.0 async + aiosqlite (WAL)
  models.py            # Service, Incident, AiAnalysis, RestartHistory
  session.py           # асинхронный engine/session, init_db
ai/
  config.py            # параметры LLM/агента (env)
  llm.py               # клиент llama-server (/v1), таймаут, circuit breaker, JSONL-журнал
  tools.py             # 5 инструментов (whitelist, без eval)
  agent.py             # агентный цикл с предохранителем max_steps
  worker.py            # AI Worker: очередь → агент → ai_analyses
data/
  app.db               # SQLite (артефакт)
  ai_requests.jsonl    # журнал запросов ИИ (артефакт)
scripts/
  init_db.py           # таблицы + сервисы
  simulate_incident.py # создать инцидент (--preset ...)
  run_worker.py        # --once / --loop
  show_incidents.py    # показать инциденты и отчёты ИИ
  start_llm.ps1 / stop_llm.ps1  # llama-server + Vulkan (:8080)
```

### Инструменты агента

| Инструмент | Назначение |
|---|---|
| `get_service_status` | статус сервиса и последний рестарт (БД) |
| `get_recent_logs` | последние JSONL-логи сервиса, фильтр WARN+ |
| `get_restart_history` | история перезапусков (БД) |
| `search_similar_incidents` | поиск по базе знаний через RAG (Неделя 2) |
| `restart_service` | whitelisted; в MVP отключён (`ALLOW_RESTART=0`) — ИИ только рекомендует |

### Быстрый старт

```powershell
# 1. локальная LLM (llama-server + Vulkan, модель qwen2.5-3b-instruct-q4_k_m)
powershell -ExecutionPolicy Bypass -File scripts\start_llm.ps1

# 2. БД и тестовый инцидент
python scripts\init_db.py
python scripts\simulate_incident.py --preset reports_oom

# 3. разобрать очередь (или запустить демон)
python scripts\run_worker.py --once
python scripts\run_worker.py --loop

# 4. посмотреть результат
python scripts\show_incidents.py
```

`ai_worker` также добавлен в `ecosystem.config.js` (args `--loop`) — поднимается
вместе с остальными процессами pm2.

### Переменные окружения (AI)

- `LLM_BASE_URL` (по умолчанию `http://127.0.0.1:8080/v1`), `LLM_MODEL`
  (`qwen2.5-3b-instruct`), `LLM_TIMEOUT` (120), `LLM_MAX_STEPS` (6);
- `ALLOW_RESTART` (0) — включить реальный `restart_service`;
- `LLM_CIRCUIT_THRESHOLD` / `LLM_CIRCUIT_COOLDOWN` — предохранитель от зависания;
- `LLAMA_SERVER_BIN` / `LLAMA_MODEL_PATH` — пути к llama-server и модели.

---

## Задание 4 — FastAPI-дашборд, SQLAdmin, наблюдаемость

Верхний уровень (порт 8000) — **всегда доступен**, ИИ здесь не вызывается:
показывает то, что положил AI Worker. Приложение `web_api` в pm2.

### Страницы и API

- `/` — дашборд (Jinja2): счётчики, инциденты, сервисы, кнопка «создать тестовый инцидент»;
- `/incidents/{id}` — карточка инцидента + отчёт ИИ (root cause / recommendation / токены);
- `/reports` — отчёты по сервисам (агрегаты по БД, без ИИ);
- `/admin` — SQLAdmin (CRUD по 4 таблицам);
- `/docs` — Swagger;
- REST: `GET /api/services`, `GET /api/incidents`, `POST /api/incidents`, `GET /api/incidents/{id}`,
  `GET /api/stats`, `GET /api/reports`;
- наблюдаемость: `/health` (liveness), `/ready` (БД; LLM — информационно),
  `/stats` (JSON), `/metrics` (формат Prometheus: HTTP + бизнес-метрики из БД + `manager_llm_up`).

### Структура

```
web/
  app.py             # FastAPI: страницы, REST API, мониторинг, middleware
  queries.py         # агрегаты/выборки из БД (без ИИ)
  metrics.py         # свои метрики + рендер Prometheus
  admin.py           # SQLAdmin ModelView'ы
  templates/         # base.html, index.html, incident.html, reports.html
alembic/             # миграции схемы (alembic.ini, env.py, versions/0001_initial.py)
scripts/run_web.py   # запуск uvicorn (web.app:app)
```

### Запуск и миграции

```powershell
python scripts\run_web.py                      # вручную: http://127.0.0.1:8000
pm2 start ecosystem.config.js --only web_api   # через pm2 (или scripts\start_all.ps1)

# Alembic: существующую БД пометить, свежую — поднять миграцией
python -m alembic stamp 0001_initial
python -m alembic upgrade head
```

### Сквозной сценарий

Создать инцидент на дашборде (или `POST /api/incidents`) → он в очереди →
AI Worker разбирает → отчёт появляется на `/incidents/{id}` и в `/reports`.

---

## Наблюдаемость: Sentry + Prometheus (п.5 решения)

### Prometheus — сбор метрик

- `observability/prometheus.yml` — скрейпит `http://127.0.0.1:8000/metrics` каждые 5 с;
- `observability/alerts.yml` — правила алертов (PromQL): `ManagerApiDown`, `LlmDown`, `HttpErrors`;
- бинарь Prometheus v3.17.0 лежит в `tools/prometheus/` (в .gitignore), TSDB — `data/prometheus/`.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_prometheus.ps1   # :9090
powershell -ExecutionPolicy Bypass -File scripts\stop_prometheus.ps1
# UI:     http://127.0.0.1:9090  (Status → Targets / Rules)
# PromQL: http://127.0.0.1:9090/api/v1/query?query=manager_incidents_total
```

### Sentry — структурированные ошибки

`sentry-sdk` + `observability/__init__.py` (`init_sentry`, `capture_exception`).
Интеграция минимальная: FastAPI/Starlette (необработанные исключения + контекст
запроса), тег `service`, окружение и релиз. Подключается к `web_api` и `ai_worker`
(в воркере `capture_exception` на неожиданных ошибках).

Включается только при заданном `SENTRY_DSN`; без него — no-op (приложение работает как обычно):

```powershell
$env:SENTRY_DSN = "https://<key>@o<org>.ingest.sentry.io/<project>"
$env:SENTRY_ENVIRONMENT = "local"
$env:SENTRY_RELEASE = "manager_services@0.4.0"
```

Проверка без реального Sentry (локальный приёмник эмулирует ingest-эндпоинт):

```powershell
python scripts\check_sentry.py
```

### Переменные окружения

- `SENTRY_DSN` — DSN Sentry (пусто → выключено); `SENTRY_ENVIRONMENT` (`local`),
  `SENTRY_RELEASE` (`manager_services@0.4.0`), `SENTRY_TRACES_SAMPLE_RATE` (`0`);
- `PROMETHEUS_BIN` — путь к `prometheus.exe` (по умолчанию `tools/prometheus/prometheus.exe`).
