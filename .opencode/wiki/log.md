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

