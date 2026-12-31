---
title: AI Worker и слой данных
tags: [ai, worker, entity, sqlalchemy, queue]
sourceRefs: [ai/worker.py, db/models.py, db/session.py, ai/llm.py, ecosystem.config.js]
lastReviewed: 2026-12-27
---

# AI Worker и слой данных

**AI Worker** — отдельный процесс, который разбирает очередь инцидентов:
забирает задачу, прогоняет агентный цикл (RAG + LLM + tool calling), пишет
результат в `ai_analyses` и меняет статус инцидента. Падение или недоступность
LLM не ломают остальные процессы.

## Слой данных (`db/`)

SQLite (`data/app.db`) + SQLAlchemy 2.0 (async) + aiosqlite, WAL-режим (п.9).

| Таблица | Назначение |
|---|---|
| `services` | наблюдаемые сервисы (id, name, status, last_restart_at) |
| `incidents` | инциденты; `status` — очередь: `pending → analyzing → done / failed` |
| `ai_analyses` | результат ИИ: ai_status, root_cause, recommendation, tokens_used |
| `restart_history` | история перезапусков (для инструмента get_restart_history) |

Инициализация: `python scripts/init_db.py` (создаёт таблицы и сервисы).

## Очередь

В архитектурном решении — Redis. Здесь (Windows, без Redis) очередь — таблица
`incidents` со статусами: скрипт/API кладёт `pending`, воркер атомарно забирает
и переводит в `analyzing`. Смысл тот же: производитель и потребитель — разные процессы.

## AI Worker (`ai/worker.py`)

- `--once` — разобрать все pending-инциденты и выйти;
- `--loop` — демон, опрос каждые `LLM_POLL_INTERVAL` секунд (так его запускает pm2).

Шаги на инцидент:
1. `incidents.status = analyzing`, коммит;
2. `run_agent(...)` — агентный цикл (см. [[concepts/agent-loop]]);
3. успех → `ai_analyses(ai_status=done, root_cause, recommendation, tokens_used)`,
   `incidents.status = done`, `resolved_at = now`;
4. `LlmUnavailable`/исключение → `ai_analyses(ai_status=failed, ...)`,
   `incidents.status = failed` (fallback: инцидент не теряется).

## Клиент LLM (`ai/llm.py`)

`LlmClient` поверх `openai.OpenAI` (base_url `http://127.0.0.1:8080/v1` —
OpenAI-совместимый API `llama-server`). Плюс:
- таймаут (`LLM_TIMEOUT`);
- **circuit breaker**: N ошибок подряд → пауза на `cooldown` (защита от зависания);
- **журнал** каждого запроса в `data/ai_requests.jsonl` (запрос, ответ, токены).

## Запуск LLM

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_llm.ps1   # llama-server + Vulkan, :8080
powershell -ExecutionPolicy Bypass -File scripts\stop_llm.ps1
```

Модель: `qwen2.5-3b-instruct-q4_k_m.gguf` (локальный файл, путь задаётся `LLAMA_MODEL_PATH`).
Подробнее о модели — [[concepts/local-llm-llama-server]].

См. также: [[entities/rag-pipeline]], [[entities/supervisor-layer]].
