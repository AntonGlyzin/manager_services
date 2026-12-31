---
title: Единая веб-консоль v0.5 (процессы, плагины, настройки, инструменты)
tags: [web, fastapi, plugins, logscan, runtime, entity]
sourceRefs: [run.py, app_config.py, web/app.py, web/jobs.py, plugins/, logscan/, runtime/process_manager.py, ai/tools.py]
lastReviewed: 2026-12-28
---

# Единая веб-консоль v0.5

Расширение поверх Недели 4: FastAPI становится единственной точкой запуска
(`run.py`), а всё остальное поднимается вместе с ним или управляется из UI.

## Запуск

- `run.py` → uvicorn `web.app:app` (порт 8000); в lifespan вызывается
  `init_db()` и `ProcessManager.autostart()` (AI Worker, а при `LLM_PROVIDER=local`
  и `AUTOSTART_LLM=1` — `llama-server`).
- `runtime/process_manager.py`: `ManagedProcess` (start/stop/restart, логи в
  `logs/*.log`), `pm2_processes()` (кэш 2 с, `pm2 jlist` для монитора),
  `restart_ai_worker()` (managed → pm2 → запуск заново).
- `manager_services.bat` и `scripts/` оставлены как legacy.

## Страницы и API

| Путь | Что |
|---|---|
| `/` | дашборд в стиле pm2 monit: процессы (статус/CPU/память/рестарты/uptime/PID), живой хвост stdout+stderr, CRUD сервисов, «Собрать логи», «Переиндексировать RAG», задачи, инциденты |
| `/plugins` | плагины из `plugins/` с формами параметров, прогрессом и результатом |
| `/settings` | LLM (external/local, base URL, модель, список названий моделей, API-ключ) и RAG; сохранение в `.env`, перезапуск воркера, авто-переиндексация при смене модели эмбеддингов |
| `/tools` | каталог инструментов агента |
| `/admin`, `/reports`, `/incidents/{id}` | как раньше |

API: `GET/POST /api/services`, `PATCH/DELETE /api/services/{id}`,
`POST /api/services/{id}/collect-logs`, `GET /api/plugins`,
`POST /api/plugins/{name}/run`, `GET /api/jobs`, `GET /api/jobs/{id}`,
`GET/PUT /api/settings`, `GET /api/processes`, `POST /api/processes/{name}/{action}`,
`GET /api/logs/{name}`, `GET /api/tools`.

## Плагины (`plugins/`)

- `Plugin` (ABC) + `PluginParam` + `PluginContext`; реестр — автопоиск классов
  в `plugins/*.py` (`pkgutil` + `importlib`).
- Встроенные: `collect_logs`, `rag_index`, `rag_search`, `rag_eval`, `llm_check`.
- `web/jobs.py`: `JobManager` — фоновые потоки, прогресс 0–100, результат/ошибка,
  блокировка по `lock_key` (повторный запуск → 409 с активной задачей).
- `rag_index` после сборки сбрасывает кэш (`rag/cache.py`) и вызывает
  `restart_worker` (перезапуск AI Worker).

## Сбор логов из кода (`logscan/`)

- Типы логирования = парсеры (`LOG_PARSERS`): `python_logging` (AST-вызовы
  `logging.*`, `logger.*`, `self.logger.*`, `self._logger.*`; литералы, f-строки,
  `%`, `.format`, конкатенация), `sitecustomize` (`print`/`stdout`/`stderr` и
  `SCENARIOS`), `custom` (только ручной файл).
- Динамика вроде `logging.info(tbl_name)` пропускается и считается.
- Результат: `knowledge/<service>/<service>_logs.md` + `manual.md` (один раз,
  не перезаписывается). `rag/chunking.py` читает `knowledge/` рекурсивно.
- Проверка на sAuth: 51 файл, 68 шаблонов, 15 динамических пропущено.

## LLM: внешняя OpenCode Go / локальная

- `ai/config.py`: `LLM_PROVIDER=external|local`; для external — base URL
  `https://opencode.ai/inference/openai/v1`, модель по умолчанию
  `opencode-go/deepseek-v4.1-flash`, ключ из `LLM_EXTERNAL_API_KEY` или
  `~/.opencode-token`.
- `ai/llm.py`: внешнему шлюзу нужны заголовки `x-opencode-session` (генерируется
  клиентом `ses_` + 64 hex), `User-Agent: opencode/2.6.7`; проверено tool calling.
- `app_config.py`: `.env` (парсинг/атомарная запись) + `DEFAULTS`;
  `save_settings` обновляет `os.environ`; секрет в `GET /api/settings` не отдаётся.
- RAG-настройки читаются динамически (`RagConfig` на `default_factory`);
  `rag/cache.py` перечитывает индекс по mtime файлов.

## Инструменты агента (`ai/tools.py`)

`AgentTool` (ABC) + наследники (`GetServiceStatusTool`, `GetRecentLogsTool`,
`GetRestartHistoryTool`, `SearchSimilarIncidentsTool`, `RestartServiceTool`),
реестр `TOOL_CLASSES`, `build_tools(ctx)`, `describe_tools()` → `/tools` и
`GET /api/tools`.

См. также: [[entities/web-api]], [[entities/ai-worker]], [[entities/rag-pipeline]].
