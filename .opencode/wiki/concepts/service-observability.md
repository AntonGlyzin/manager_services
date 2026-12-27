---
title: Наблюдаемость сервиса — /metrics, Prometheus, Sentry
tags: [observability, metrics, prometheus, sentry, concept]
sourceRefs: [web/metrics.py, web/app.py, observability/__init__.py, observability/prometheus.yml, observability/alerts.yml, scripts/check_sentry.py]
lastReviewed: 2026-12-27
---

# Наблюдаемость сервиса (своими метриками + Prometheus + Sentry)

По образцу модуля 4 курса и п.5 решения: **«работает у меня» ≠ «работает у
пользователей»**. Метрики дают числа — сколько запросов, ошибок, сколько длится
ответ. И это источник данных для ИИ (через tool calling, не «угадывание по
логам»).

## Свои эндпоинты (`web/app.py`, `web/metrics.py`)

| Путь | Смысл |
|---|---|
| `/health` | **liveness**: приложение живо, всегда 200 (даже без LLM) |
| `/ready` | **readiness**: проверяет БД (SELECT 1); `llm` — информационно (1/0) |
| `/stats` | HTTP-метрики + бизнес-агрегаты в JSON |
| `/metrics` | то же в **формате Prometheus** (текст) |

Почему `/ready` проверяет БД, а не LLM: по архитектуре FastAPI — всегда
доступный слой, ИИ — асинхронный обогатитель. Недоступность LLM не делает
веб-приложение «не готовым».

`Metrics` — потокобезопасный (Lock) счётчик; middleware в `web/app.py` измеряет
каждый запрос, кроме служебных (`MONITORING_PATHS`).

- `manager_http_requests_total`, `manager_http_errors_total` (5xx),
  `manager_http_latency_seconds_avg`, `manager_uptime_seconds`;
- бизнес-метрики из БД на лету: `manager_services_total`, `manager_restarts_total`,
  `manager_tokens_used_total`, `manager_incidents_total{status=...}`,
  `manager_ai_analyses_total{ai_status=...}`, `manager_llm_up`.

## Prometheus — интеграция

- `observability/prometheus.yml`: job `manager_services`, target `127.0.0.1:8000`,
  `metrics_path: /metrics`, scrape/evaluation каждые 5 с, `rule_files: alerts.yml`.
- `observability/alerts.yml`: правила `ManagerApiDown` (`up == 0`), `LlmDown`
  (`manager_llm_up == 0`), `HttpErrors` (`increase(manager_http_errors_total[1m]) > 0`).
- `scripts/start_prometheus.ps1` / `stop_prometheus.ps1`; UI `http://127.0.0.1:9090`.
- Схема: сервис отдаёт `/metrics` → Prometheus собирает (TSDB в `data/prometheus/`)
  → можно смотреть графики/правила и спрашивать через PromQL HTTP API
  (`/api/v1/query?query=...`, `/api/v1/targets`, `/api/v1/rules`).
- Бинарь Prometheus v3.17.0 — в `tools/prometheus/` (в .gitignore).

## Sentry — минимальная интеграция

- `observability/__init__.py`: `init_sentry(service)` — DSN, `environment`,
  `release`, тег `service`; для `web` — интеграции FastAPI/Starlette (необработанные
  исключения + контекст запроса), плюс `capture_exception` для воркера.
- Включается только при заданном `SENTRY_DSN`; без него — no-op.
- Подключено: `web/app.py` (`init_sentry("web")`), `ai/worker.py`
  (`init_sentry("ai_worker")` + `capture_exception` на неожиданных ошибках).
- `sentry-sdk 3.1.0`: опция `send_default_pii` не поддерживается (в 3.x PII
  выключен по умолчанию), экстра `[fastapi]` не нужна — интеграции встроены.
- Проверка без облака: `scripts/check_sentry.py` — локальный HTTP-приёмник,
  эмулирующий ingest-эндпоинт Sentry; проверяет доставку envelope (endpoint,
  release, environment, тег service, исключение).

## Переменные окружения

- `SENTRY_DSN`, `SENTRY_ENVIRONMENT` (`local`), `SENTRY_RELEASE`
  (`manager_services@0.4.0`), `SENTRY_TRACES_SAMPLE_RATE` (`0`);
- `PROMETHEUS_BIN` — путь к `prometheus.exe`.

См. также: [[entities/web-api]], [[entities/ai-worker]].
