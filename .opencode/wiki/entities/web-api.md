---
title: FastAPI-дашборд, API и SQLAdmin
tags: [web, fastapi, entity, dashboard]
sourceRefs: [web/app.py, web/admin.py, web/queries.py, web/metrics.py, web/templates/index.html, scripts/run_web.py]
lastReviewed: 2026-12-27
---

# FastAPI-дашборд, API и SQLAdmin (Неделя 4)

Верхний уровень по архитектурному решению (п.1, п.2): **всегда доступный**
FastAPI на `http://127.0.0.1:8000` — представление и API. ИИ здесь не вызывается:
дашборд показывает то, что положил AI Worker (отдельный процесс).

## Страницы (Jinja2)

| Путь | Что |
|---|---|
| `/` | дашборд: карточки-счётчики, инциденты, сервисы, кнопка «создать тестовый инцидент» |
| `/incidents/{id}` | карточка инцидента: сводка, статус, отчёт ИИ (root cause / recommendation / токены) |
| `/reports` | отчёты по сервисам — агрегаты по БД, без ИИ |
| `/docs` | Swagger (авто из FastAPI) |
| `/admin` | SQLAdmin: CRUD по 4 таблицам |

Шаблоны — `web/templates/` (`base.html`, `index.html`, `incident.html`, `reports.html`).

## REST API

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/services` | список сервисов |
| GET | `/api/incidents?status=&limit=` | список инцидентов (с анализами) |
| POST | `/api/incidents` | создать инцидент → `status=pending` (задача в очередь воркера) |
| GET | `/api/incidents/{id}` | инцидент + его `ai_analyses` |
| GET | `/api/stats` | бизнес-агрегаты по БД |
| GET | `/api/reports` | отчёты по сервисам (агрегаты, без ИИ) |

## SQLAdmin (`web/admin.py`)

`Admin(app, engine)` + 4 `ModelView`: Service, Incident, AiAnalysis,
RestartHistory. Монтируется на `/admin` вызовом `setup_admin(app)` в `web/app.py`.

## Запуск

- pm2: приложение `web_api` (`scripts/run_web.py --host 127.0.0.1 --port 8000`);
- вручную: `python scripts/run_web.py`.

## Сквозной сценарий

`POST /api/incidents` (или кнопка на дашборде) → `incidents.status = pending` →
AI Worker (pm2, `--loop`) подхватывает → агентный цикл → `ai_analyses` →
дашборд/`/api/incidents/{id}` показывает отчёт.

Наблюдаемость (`/health`, `/ready`, `/metrics`, `/stats`) — см.
[[concepts/service-observability]]. См. также: [[entities/ai-worker]], [[entities/rag-pipeline]].

## Расширение v0.5

Страницы `/`, `/plugins`, `/settings`, `/tools` и новые API (`/api/services`
CRUD, `/api/jobs`, `/api/processes`, `/api/logs/{name}`, `/api/tools`,
`/api/settings`) описаны в [[entities/web-console]]. Дашборд `/` теперь
в стиле pm2 monit; `/admin` (SQLAdmin) сохраняется и показывает новые поля
`source_path` / `logging_type`.

## Архитектура веб-слоя (рефакторинг 2026-12-31)

- `web/app.py` — тонкая совместимая обёртка: `app = create_app()`, реэкспорт
  `get_process_manager` и `get_session` для тестов/uvicorn.
- `web/factory.py` — `create_app(container=None)`: lifespan, middleware,
  роутеры, SQLAdmin, обработчики ошибок; `web/container.py` — composition root
  (`AppContainer`), `web/deps.py` — зависимости FastAPI.
- `web/routers/` — `auth`, `monitoring`, `services`, `incidents`, `processes`,
  `plugins`, `settings`, `tools`, `pages`; роутеры не содержат бизнес-логику.
- `application/` — use cases (`ServiceCatalog`, `IncidentService`,
  `ProcessService`, `SettingsService`, `PluginRunner`, `ToolCatalog`).
- `db/repositories/` — `ServiceRepository`, `IncidentRepository`;
  `domain/errors.py` + `web/errors.py` — доменные ошибки → HTTP.
- `settings/` — единая схема настроек (`schema.py`) и `SettingsStore`
  (`store.py`); `app_config.py` — совместимый фасад, из которого
  генерируются валидация, payload и поля формы `/settings`.
