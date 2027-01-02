# Справочник REST API

Базовый URL: `http://127.0.0.1:8000`. Формат — JSON (кроме `/metrics` и
`/api/logs/{name}` — текст). Swagger: `/docs`, ReDoc: `/redoc`,
OpenAPI: `/openapi.json`.

## Аутентификация и защита

- Если задан `APP_TOKEN`: все маршруты (кроме `/health`, `/login`, `/logout`)
  требуют токен: `Authorization: Bearer <token>`, `Authorization: Basic`
  (логин или пароль = токен), `X-API-Token: <token>` или cookie `app_token`
  (форма `POST /login` с полями `token`, `next`; `GET /logout` — выход).
  Без токена: HTML-GET → 303 на `/login?next=...`, API/прочие → 401.
- `Host` всегда проверяется: только loopback, `testserver` и `APP_ALLOWED_HOSTS`
  (иначе 400 `invalid host header`).
- Для небезопасных методов (`POST/PUT/PATCH/DELETE`) `Origin` должен быть
  своим (иначе 403), `Sec-Fetch-Site` — `same-origin`/`none` (иначе 403).
- При пустом `APP_TOKEN` на loopback авторизация не требуется (Host/Origin
  проверки при этом всё равно работают).

## Мониторинг

| Метод | Путь | Ответ |
|---|---|---|
| GET | `/health` | `{"status": "ok"}` + заголовок `X-Manager-Service: manager_services` (используется desktop-режимом для распознавания менеджера) |
| GET | `/ready` | `{"status": "ready", "db": true, "llm": true, "llm_provider": "external"}`; 503 если БД недоступна |
| GET | `/stats` | HTTP-метрики (`requests_total`, `errors_total`, `avg_latency_seconds`, `uptime_seconds`) + `business` |
| GET | `/metrics` | Prometheus-экспозиция (`manager_http_*`, `manager_services_total`, `manager_restarts_total`, `manager_tokens_used_total`, `manager_incidents_total{status}`, `manager_ai_analyses_total{ai_status}`, `manager_llm_up`) |

## Сервисы

### `GET /api/services`
Список сервисов:
```json
[{
  "id": 1, "name": "sAuth", "status": "online", "mode": "managed",
  "source_path": "C:\\services\\service-A",
  "logging_type": "python_logging", "start_command": "",
  "autostart": false, "health_url": "", "last_heartbeat_at": null,
  "heartbeat": {}, "last_restart_at": null,
  "knowledge_dir": "...\\knowledge\\sAuth",
  "knowledge_files": ["manual.md", "sAuth_logs.md"]
}]
```

### `POST /api/services` → 201
Тело для `managed`:
```json
{
  "name": "sAuth",
  "mode": "managed",
  "source_path": "C:\\services\\service-A",
  "logging_type": "python_logging",
  "start_command": "",
  "autostart": false
}
```
Для `external`: `{"name": "sAuth", "mode": "external", "health_url": "http://127.0.0.1:8101/health"}`.
Для `push`: `{"name": "sAuth", "mode": "push"}` (health_url запрещён — 400).
Для `push` с управлением по имени службы/процесса:
```json
{
  "name": "sAuth",
  "mode": "push",
  "control_type": "windows_service",
  "control_target": "sAuthService"
}
```
`control_type` ∈ `none|windows_service|systemd|pm2|pid`; для
`windows_service|systemd|pm2` обязателен `control_target` (имя Windows-службы /
systemd unit / процесса pm2, до 200 символов, не начинается с `-`). Для
`control_type="pid"` `control_target` не используется (должен быть пустым):
PID, hostname, `process_start_time` и `executable` берутся из heartbeat;
`source_path`/`start_command` для `push+pid` сохраняются и нужны для
`start`/`restart` (без них доступен только `stop`). Управление допустимо
только для `push`: для других режимов `control_type != none` или
`control_target` → 400.

Проверки: имя не пустое и не зарезервировано (`ai_worker`, `llama_server`),
имя уникально (409), `logging_type` ∈ `LOG_PARSERS` (иначе 400), `mode` ∈
`managed|external|push`, для `external` обязателен `health_url`. Для
non-managed поля `source_path`, `start_command`, `autostart` не хранятся
(очищаются), кроме `push` с `control_type="pid"`: там `source_path` и
`start_command` сохраняются для запуска, `autostart` всегда `false`. В
`ProcessSupervisor` регистрируются только `managed`. Ответ — объект сервиса
(включая `control_type`, `control_target`, `last_control_at`).

### `PATCH /api/services/{id}`
Частичное обновление полей `name`, `source_path`, `logging_type`,
`start_command`, `autostart`, `mode`, `health_url`, `control_type`,
`control_target`. Переименование/смена режима останавливает старый
managed-процесс и регистрирует новый (если режим `managed`); при изменении
команды/пути процесс пересоздаётся. При смене режима с `push` на другой
`control_type`/`control_target` сбрасываются; явный `control_type="none"`
очищает цель. Переключение `push` с `pid` на `windows_service|systemd|pm2`
очищает `source_path`/`start_command`; переключение обратно на `pid` позволяет
задать их заново. 404 — нет сервиса; 409 — имя занято; 400 — невалидные поля.

### `DELETE /api/services/{id}`
Останавливает и убирает процесс, удаляет сервис и связанные инциденты, анализы,
историю перезапусков. Каталог `knowledge/<service>/` остаётся. 404 — нет сервиса.

### `POST /api/services/{id}/collect-logs` → 202
Запускает фоновую задачу `collect_logs` с параметрами из БД. Если у сервиса
нет `source_path` — 400. Если такая задача уже выполняется — 409
`{"detail": {"message": ..., "job": {...}}}`. Ответ — снимок задачи.

### `POST /api/services/{service_name}/heartbeat` и `POST /api/heartbeat`
Push-режим: сервис шлёт статистику. Первый вариант — тело произвольное
(`{"cpu": 5, "rps": 100}`); общий `/api/heartbeat` — тело с `service_name`
(или `service`), остальные поля сохраняются в `heartbeat_payload`. Ответ:
`{"ok": true, "service": "...", "status": "online"}`. Если сервиса нет — 404;
без имени в `/api/heartbeat` — 400.

### `POST /api/services/{service_name}/logs`
Приём одной записи лога push-сервиса: `{"level": "ERROR", "stream": "stderr",
"msg": "..."}`. ERROR/CRITICAL пишутся в `logs/<name>.err.log`, остальные — в
`logs/<name>.out.log`. Ответ: `{"ok": true, "file": "..."}`.

### `GET /api/services/{id}/incident-suggestions`
Подсказки сводок для тестового инцидента:
```json
{"service": "sAuth", "suggestions": [{"key": "gateway_timeout", "title": "Таймаут платёжного шлюза", "summary": "..."}]}
```
Источники: базовые сценарии (всегда, с `key` сценария) и шаблоны из
`knowledge/<service>/*_logs.md` (CRITICAL/ERROR/WARNING/INFO/DEBUG, до 8),
fallback — общая проверка сервиса.

## Инциденты и отчёты

### `GET /api/incidents?status=&limit=50`
Список инцидентов с анализами. `limit` ограничивается 1..200.

### `GET /api/test-incidents`
Базовые тестовые сценарии (не зависят от сервисов в БД):
`{"presets": [{"key", "title", "service", "summary", "log_level", "log_message"}]}`.

### `POST /api/incidents` → 201
Тело: `{"service_name": "sAuth", "summary": "текст (мин. 3 символа)"}`.
Если сервиса нет — 404. Создаёт `incidents.status = "pending"` (очередь AI
Worker). Ответ: `{"id", "status", "service", "summary"}`.

### `POST /api/incidents/test` → 201
Тело: `{"preset": "gateway_timeout", "service_name": "sAuth", "summary": "..."}`
(`service_name` и `summary` необязательны). Находит сервис или создаёт его
(`mode=push`), дописывает ошибку в `logs/<service>.err.log` (`source:
test_incident`) и создаёт `pending`-инцидент. Ответ: `{"id", "status",
"service", "summary", "preset", "log_file"}`. Неизвестный сценарий — 400.

### `GET /api/incidents/{id}`
Инцидент + `analyses` (`ai_status`, `root_cause`, `recommendation`,
`tokens_used`, `created_at`). 404 — нет инцидента.

### `GET /api/stats`
Бизнес-агрегаты по БД: `services_total`, `restarts_total`,
`incidents_by_status`, `ai_analyses_by_status`, `tokens_used_total`.

### `GET /api/reports`
`{"services": [{"service", "status", "last_restart_at", "incidents_total",
"incidents_done", "incidents_failed", "incidents_open", "restarts",
"tokens_used"}]}`.

## Плагины и задачи

| Метод | Путь | Описание |
|---|---|---|
| GET | `/api/plugins` | `[{name, title, description, category, params: [...]}]` |
| POST | `/api/plugins/{name}/run` | Тело `{"params": {...}}`; 202 — снимок задачи; 400 — ошибка параметров; 404 — нет плагина; 409 — задача с тем же `lock_key` уже идёт (`detail.job`) |
| GET | `/api/jobs?limit=30` | Последние задачи (новые первыми, история до 100) |
| GET | `/api/jobs/{id}` | Снимок задачи: `id, kind, title, lock_key, status, progress, message, result, error, created_at, started_at, finished_at` |

Статусы задач: `queued`, `running`, `done`, `error`. Прогресс — 0..100.

Примеры тел для встроенных плагинов:
```json
collect_logs: {"params": {"service_name": "sAuth", "source_path": "...", "logging_type": "python_logging"}}
rag_index:    {"params": {}}
rag_search:   {"params": {"query": "Cannot connect to DB", "top_k": 3, "rerank": true}}
rag_eval:     {"params": {"use_rerank": true}}
llm_check:    {"params": {}}
```

## Настройки

### `GET /api/settings`
Возвращает:
```json
{
  "settings": {"LLM_PROVIDER": "external", "LLM_EXTERNAL_MODEL": "...", "...": "..."},
  "llm_models": ["opencode-go/deepseek-v4.1-flash"],
  "llm_api_key_set": true,
  "llm_api_key_source": "token_file",
  "index_affecting_keys": ["RAG_EMBED_MODEL", "..."],
  "llm_provider": "external",
  "rag_index": {"index_dir": "...", "knowledge_dir": "...", "chunks_exists": true, "vectors_exists": true, "chunks_mtime": 1766900000.0}
}
```
`LLM_EXTERNAL_API_KEY` и `LLM_MODELS` в `settings` не входят (секрет не
раскрывается; список моделей — отдельным полем). В `settings` входят также
`AGENT_SYSTEM_PROMPT`/`AGENT_INCIDENT_PROMPT` (пустая строка означает промпт по
умолчанию) и `TELEGRAM_TEMPLATE_*`/`TELEGRAM_PARSE_MODE`.

### `PUT /api/settings`
Тело:
```json
{
  "settings": {"LLM_PROVIDER": "local", "LLM_MAX_STEPS": "6", "RAG_FINAL_TOPK": "3"},
  "llm_models": ["opencode-go/deepseek-v4.1-flash", "my-model"],
  "llm_api_key": null,
  "clear_api_key": false
}
```
В `settings` можно передать любое подмножество ключей `DEFAULTS` (кроме
`LLM_EXTERNAL_API_KEY`, `LLM_MODELS`). Ответ:
```json
{
  "changed": ["LLM_PROVIDER", "..."],
  "settings": {...},
  "restart_worker": {"status": "online", "ok": true, "method": "managed", "...": "..."},
  "reindex_job": null,
  "embed_model_changed": false
}
```
Ошибки валидации → 400 с текстом в `detail`.

## Процессы и логи

### `GET /api/processes`
```json
{
  "processes": [
    {"name": "ai_worker", "title": "AI Worker (очередь инцидентов)", "source": "managed",
     "status": "online", "pid": 1234, "cpu": null, "memory": null, "restarts": null,
     "uptime_seconds": 12.3, "error": "", "out_log": "...", "err_log": "..."},
    {"name": "svc_auth", "source": "pm2", "status": "online", "pid": 4321,
     "cpu": 1, "memory": 50000000, "restarts": 0, "uptime_seconds": 3600.0,
     "script": "...", "out_log": "...", "err_log": "..."}
  ],
  "llm_provider": "external",
  "llm_model": "opencode-go/deepseek-v4.1-flash"
}
```
pm2-процессы отдаются из `pm2 jlist` (кэш 2 с); managed-процессы — из
`ProcessSupervisor.status()`. Если процесс есть в pm2, managed-дубль скрывается.
Дополнительно в список попадают виртуальные строки сервисов `mode=external`
(`source/mode: "external"`, статус health-check, `health_url`) и `mode=push`
(`source/mode: "push"`, статистика из `heartbeat`: `cpu`, `memory` в байтах,
`pid`, `uptime_seconds`, `note` с числом потоков и временем heartbeat,
`heartbeat_at`, `heartbeat`; для настроенного управления — `control_type`,
`control_target`, `controllable: true`, включая `control_type: "pid"`). Для
push/external `restarts`/CPU/память могут быть `null`, если сервис их не прислал.

### `POST /api/processes/{name}/{action}`
`action` ∈ `start`, `stop`, `restart`. `name` — `ai_worker`, `llama_server`,
имя зарегистрированного managed-сервиса или push-сервиса с настроенным
управлением (иначе 404). Для `external` и `push` без управления действие
запрещено (400). Для controlled push выполняется
`sc.exe start/stop/query` (Windows-служба), `systemctl start/stop/restart`
(systemd), `pm2 start/stop/restart` (цель должна существовать в pm2) или
PID adopt (`control_type=pid`): по heartbeat проверяются `hostname`,
`process_start_time` (±1 с) и `executable`, затем `stop` завершает дерево
процессов, а `start`/`restart` запускают `source_path`/`start_command` в фоне без окна
консоли (для Python-команд режим логов задаёт `PID_LAUNCH_LOG_MODE`:
`push_errors` — только ERROR/CRITICAL в `err.log` + снимок контекста при
инциденте, `all_jsonl` — все stdout/stderr JSONL через `sitecustomize`; без
команды запуска — ошибка, кроме `stop`). Если heartbeat от
старого клиента без полей идентичности: при отсутствующем локально PID
`stop`/`start`/`restart` выполняются (устаревший heartbeat), при существующем
PID — ошибка с просьбой обновить `manager-client`. Ответ содержит
`ok`, `status` (`online`/`stopped`/`errored`), `method`, `control_type`,
`control_target`, `error`, `detail` (для pid также `pid`). При успехе
обновляются `services.status` и `last_control_at`; для `restart` —
`last_restart_at` и запись в `restart_history` (`reason="web console restart"`).
Managed-процессы возвращают статус процесса (`status`, `pid`, `ok`, `error` и
т.п.).

### `GET /api/logs/{name}?lines=120&stream=out`
Текст хвоста лога (`text/plain`): `lines` 1..500, `stream` ∈ `out`|`err`.
Для managed-процесса берётся его `out_log`/`err_log`, для pm2-процесса —
пути из `pm2 jlist`, для push-сервиса логи приходят через `/logs` и лежат в
`logs/<name>.out.log` / `.err.log`.

## Инструменты агента

### `GET /api/tools?lang=ru|en`
Список инструментов с локализованными описаниями (язык из `lang`, иначе из
cookie `lang`; по умолчанию `ru`):
```json
[{
  "name": "get_recent_logs", "category": "logs",
  "description": "...",
  "parameters": {"type": "object", "properties": {...}, "required": ["service_name"]},
  "enabled": true
}]
```
Для `restart_service` поле `enabled` отражает `ALLOW_RESTART`. Агент получает
описания на языке `AGENT_TOOL_LANGUAGE`, а список реально доступных ему
инструментов (количество и описания) подставляется в системный промпт из
настроек.

### `POST /api/tools/{name}/run`
Ручной запуск инструмента агента (форма на `/tools`). Тело — значения
параметров по схеме инструмента:
```json
{"params": {"service_name": "sAuth", "limit": 20, "min_level": "INFO"}}
```
Параметры проверяются и приводятся к типам схемы (строка/целое/число/флаг/
массив/объект, `enum`, обязательные и неизвестные ключи). Выключенный инструмент
→ `400`, неизвестный → `404`. Ответ:
```json
{
  "tool": "get_service_status", "ok": true,
  "output": "{\"service\": \"sAuth\", ...}",
  "result": {"service": "sAuth", "status": "online"},
  "duration_ms": 12
}
```
Если инструмент вернул не-JSON — `result: null`, текст в `output`. Ошибка
выполнения/таймаут `TOOL_CALL_TIMEOUT` — `200` с `{"ok": false, "error": "..."}`.
Действие пишется в аудит (`tool.run`).

## Служебное (скрыто из схемы)

- `GET /api/services-legacy` — старый упрощённый формат списка сервисов
  (`id`, `name`, `status`, `last_restart_at`), оставлен для совместимости.

## Коды ошибок

- `400` — невалидные входные данные (пустое имя, неизвестный `logging_type`,
  зарезервированное имя, ошибка параметров плагина, невалидные настройки);
- `404` — не найден сервис/инцидент/плагин/задача/процесс;
- `409` — конфликт: дубликат имени сервиса, уже выполняющаяся задача с тем же
  `lock_key`;
- `422` — ошибка валидации Pydantic (тело запроса);
- `503` — `/ready` при недоступной БД.
