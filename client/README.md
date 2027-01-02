# manager-client

Push-клиент для сервисов `manager_services`: heartbeat со статистикой процесса
(`cpu`, `memory_mb`, `threads`, `pid`, `client_version`) и пересылка логов
`stderr`/`logging.StreamHandler` в менеджер. Только стандартная библиотека
Python (3.9+), без зависимостей.

## Установка

```bat
pip install manager_client-0.2.2-py3-none-any.whl
```

Wheel собирается в CI и прикладывается к GitHub Releases рядом с
`manager_services-windows.zip` (а также лежит в архиве дистрибутива).

## Использование

```python
from manager_client import ManagerClient

client = ManagerClient.from_env("sAuth")  # MANAGER_URL, APP_TOKEN, SERVICE_NAME
client.start()                            # heartbeat в фоне + stderr -> менеджер
```

В сервисе должен быть создан сервис с `mode=push` (см. `/api/services` или
веб-консоль). Если сервис запускается менеджером (`mode=managed`), клиент не
нужен — логи и процесс собираются супервизором.

### Упрощённый запуск (одной строкой в `settings.py`)

Явный вызов лучше голого `import` (импорт не должен запускать потоки и сеть):

```python
# settings.py сервиса (как можно раньше после настройки логирования)
from manager_client import auto_install

client = auto_install("sAuth")  # heartbeat + перехват stderr/logging
```

`auto_install`:
- идемпотентен (повторный вызов возвращает уже запущенный клиент);
- ничего не делает в тестах (`APP_ENV=test`, `APP_TESTING=1`,
  `PYTEST_CURRENT_TEST`) и при `MANAGER_CLIENT_DISABLED=1` или
  `MANAGER_CLIENT_ENABLED=0`;
- параметры можно передать аргументами (`manager_url`, `token`,
  `heartbeat_interval`, `min_log_level`, ...), остальное берётся из env.

Если нужен безусловный запуск — `from manager_client import install;
client = install("sAuth")`.

## Какие логи отправляются

По умолчанию пересылаются только **ERROR/CRITICAL** (`min_log_level="ERROR"`):
по ним создаются инциденты, а INFO/WARNING не засоряют сеть и файлы логов.
Порог можно изменить аргументом `min_log_level="WARNING"` (или `INFO`/`DEBUG`)
либо переменной окружения `MANAGER_LOG_LEVEL`. Явный `send_log("INFO", ...)`
ниже порога тоже не отправляется (возвращает `True` как штатная фильтрация).

На стороне менеджера есть аналогичная настройка `PUSH_LOG_MIN_LEVEL` (в
`/settings`, по умолчанию `ERROR`): логи push-сервисов ниже порога отбрасываются
при приёме. Чтобы собирать WARNING, поднимите порог и здесь, и в клиенте.

## Какие метрики уходят в heartbeat

- `pid`, `threads`, `cpu` (% с прошлого замера, 100% = одно ядро),
  `memory_mb` (текущая), `peak_memory_mb`, `uptime_seconds` (от импорта клиента),
  `process_start_time` (время старта процесса, Unix-секунды) и `executable`
  (путь к исполняемому файлу) — нужны менеджеру для безопасного PID adopt
  (сверка перед остановкой, чтобы не убить процесс при переиспользовании PID);
  `handles` (Windows handles / Unix fd, если удалось получить);
- `hostname`, `python_version`, `client_version`;
- произвольные поля сервиса через `extra_provider` — функция без аргументов,
  возвращающая dict; вызывается на каждом heartbeat (ошибки игнорируются):

```python
from manager_client import install

client = install(
    "sAuth",
    extra_provider=lambda: {"queue": my_queue.qsize(), "rps": current_rps()},
)
```

`client.send_heartbeat({"queue": 5})` тоже поддерживается (явный `extra`
перекрывает поля провайдера). Полезные доп. поля: `rps`, `queue`,
`active_requests`, `workers`, `version`, `db_latency_ms` — главное, чтобы
payload оставался компактным (менеджер хранит JSON до 4000 символов).

## Диагностический снимок логов по запросу

Клиент держит в памяти кольцевой буфер последних **всех** перехваченных логов
(включая INFO/WARNING/DEBUG, которые не пересылаются постоянно; по умолчанию
200 строк, `recent_log_lines` / `MANAGER_LOG_BUFFER_LINES`). Когда менеджер
получает ERROR/CRITICAL или создаёт инцидент для push-сервиса, он возвращает в
ответе на `/logs` или `/api/heartbeat`:

```json
{"ok": true, "diagnostics": {"id": "abc123", "lines": 200}}
```

Клиент сразу отправляет последние строки буфера на
`POST /api/services/<name>/diagnostics`; менеджер сохраняет их в
`logs/<name>.snapshot.log`, и AI-инструмент `get_recent_logs` видит контекст,
предшествовавший ошибке. Если сервис недоступен, снимок не запрашивается
(работают уже присланные err.log/out.log), запрос живёт 120 секунд.

При недоступном менеджере клиент не пишет ошибку на каждый ретрай: первая
ошибка логируется сразу, повторы одного текста подавляются на 60 с
(`error_log_interval` / `MANAGER_LOG_ERROR_INTERVAL`), отправка приостанавливается
(backoff до 15 с). При первом успешном запросе и при восстановлении связи
пишется одно сообщение `[manager_client] подключён к <url>` / `подключение
восстановлено: <url>` (`log_connection_events` / `MANAGER_LOG_CONNECT`).
Ошибки недоступности менеджера можно полностью отключить
(`log_connection_errors=False` / `MANAGER_LOG_CONNECT_ERRORS=0`) — например,
когда менеджер запускается окном и закрывается, а push-сервис продолжает
работать.

## Переменные окружения

- `MANAGER_URL` — адрес менеджера (по умолчанию `http://127.0.0.1:8000`);
- `APP_TOKEN` — токен, если включена авторизация менеджера;
- `SERVICE_NAME` / `MANAGER_SERVICE_NAME` — имя сервиса (должно совпадать с
  именем в менеджере);
- `MANAGER_LOG_LEVEL` — минимальный уровень пересылаемых логов
  (`DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`, по умолчанию `ERROR`);
- `MANAGER_LOG_BUFFER_LINES` — размер кольцевого буфера для снимка логов
  (по умолчанию 200);
- `MANAGER_LOG_CONNECT` — логировать переходы состояния связи с менеджером
  (первое подключение / восстановление, по умолчанию `1`; `0` — отключить);
- `MANAGER_LOG_CONNECT_ERRORS` — логировать ошибки недоступности менеджера
  (по умолчанию `1`; `0` — полностью отключить);
- `MANAGER_LOG_ERROR_INTERVAL` — интервал троттлинга одинаковых ошибок связи, с
  (по умолчанию `60`);
- `MANAGER_CLIENT_DISABLED=1` / `MANAGER_CLIENT_ENABLED=0` — отключить
  `auto_install` (например, для management-команд);
- `MANAGER_CLIENT_STDIO_SUPERVISED=1` — служебный флаг менеджера при локальном
  запуске PID adopt: stdout/stderr уже обёрнуты `supervisor/sitecustomize.py`
  и пишут JSONL в `logs/` напрямую, поэтому клиент не перехватывает stderr и
  не дублирует логи через HTTP.
