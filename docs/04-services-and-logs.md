# Сервисы, логи и сбор шаблонов

## Модель сервиса (`db.models.Service`)

| Поле | Тип | Назначение |
|---|---|---|
| `id` | int PK | Идентификатор |
| `name` | str(64) unique | Имя сервиса (вводит пользователь; не `ai_worker`/`llama_server`) |
| `status` | str(32) | Статус из БД: `unknown`, `online`, `stopped`, `errored` |
| `last_restart_at` | datetime? | Время последнего перезапуска |
| `source_path` | text? | Путь к файлу или каталогу исходников **строкой** (для `managed`, а также `push`+`pid` для start/restart) |
| `logging_type` | str(32) | Тип логирования: `python_logging`, `sitecustomize`, `custom` (для `managed`) |
| `start_command` | text? | Команда запуска процесса (необязательно; для `managed`, а также `push`+`pid` для start/restart) |
| `autostart` | bool | Запускать вместе с веб-приложением (только для `managed`) |
| `mode` | str(16) | Режим: `managed`, `external`, `push` (по умолчанию `managed`) |
| `health_url` | text? | URL health-check для `external` (GET, 2xx/3xx = жив) |
| `last_heartbeat_at` | datetime? | Время последнего heartbeat `push`-сервиса |
| `heartbeat_payload` | text? | JSON со статистикой, присланной `push`-сервисом |
| `control_type` | str(32) | Управление push-сервисом: `none`, `windows_service`, `systemd`, `pm2`, `pid` |
| `control_target` | text? | Имя Windows-службы / systemd unit / процесса pm2 |
| `last_control_at` | datetime? | Время последнего ручного управления (окно тишины heartbeat-монитора) |

Связанные таблицы: `incidents` (`incident.service_id`), `restart_history`.
При удалении сервиса через API удаляются его инциденты, анализы ИИ и история
перезапусков; каталог `knowledge/<service>/` сохраняется.

Колонки `mode`, `health_url`, `last_heartbeat_at`, `heartbeat_payload`,
`control_type`, `control_target`, `last_control_at`
добавлены миграциями `0005_service_mode_health`, `0006_service_heartbeat`,
`0007_service_control`;
`source_path`, `logging_type`, `start_command`, `autostart` — миграциями
`0002_service_source`, `0003_service_process`. При запуске `init_db()`
проверяет `PRAGMA table_info(services)` и досоздаёт недостающие колонки в
существующей SQLite-БД.

## Режимы сервисов

Режим выбирается при добавлении/редактировании сервиса в модальном окне
(поле «Режим сервиса») или через API (`mode`). От режима зависит, какие поля
показывает форма и как консоль наблюдает сервис.

Как выбрать: `managed` — если процессом должен владеть сам менеджер (локальная
разработка, демо; при падении менеджера managed-процессы на Windows
завершаются вместе с ним); `external` — если нужен только health-check без
правки кода сервиса; `push` — для сервисов со своим жизненным циклом
(оркестратор/другая машина), которым нужны heartbeat-статистика, логи и
диагностика. `pm2` — не режим сервиса, а бэкенд процесса: pm2-процессы,
managed и виртуальные строки external/push показываются в одной таблице
процессов, режимы можно смешивать. Диаграммы жизненного цикла всех трёх
режимов — в [01-architecture.md](01-architecture.md#жизненный-цикл-managed-процесса).

### `managed` — процесс запускает консоль

Поля формы: **путь к исходникам**, **тип логирования**, **команда запуска**
(необязательно), **автозапуск**.

- `ProcessSupervisor` регистрирует процесс: `start_command` (если задана) или
  `python main.py`/`app.py`/`__main__.py`/`run.py` из каталога `source_path`
  (либо `python <file>.py` для файла).
- В процесс через `PYTHONPATH` внедряется `supervisor/sitecustomize.py`:
  plain-text stdout/stderr превращается в JSONL в `logs/<service>.out.log` и
  `logs/<service>.err.log`; `SERVICE_NAME` и `PROJECT_ROOT` добавляются в env.
- Кнопки ▶/■/↻ на дашборде запускают/останавливают/перезапускают процесс,
  статус синхронизируется в `services.status`; при рестарте пишется
  `restart_history`.
- «Собрать логи» разбирает `source_path` через `logscan` и пишет
  `knowledge/<service>/<service>_logs.md`.
- При падении/ошибке процесса `StatusReconciler` создаёт pending-инцидент и
  отправляет уведомление в Telegram (если включено).
- Если процесс уже запущен через pm2, консоль не создаёт дубль и показывает
  pm2-процесс в общей таблице.

### `external` — внешний сервис по health-check

Поля формы: только **Health URL** (`http://...` или `https://...`). Путь к
исходникам, тип логирования, команда запуска и автозапуск для этого режима не
нужны и не хранятся.

- Консоль не запускает процесс и не управляет им (start/stop/restart через API
  запрещены — 400).
- `ServiceHealthMonitor` периодически делает `GET health_url` (таймаут
  `SERVICE_HEALTH_TIMEOUT`, интервал `SERVICE_HEALTH_INTERVAL`). `/health` —
  лишь пример: подойдёт любой GET-URL сервиса, отвечающий 2xx/3xx без
  авторизации (например, `/`, `/status`, `/api/...`); тело ответа не
  проверяется. Если HTTP-эндпоинта нет (фоновый воркер, consumer) — `external`
  не подходит, используйте `push` (клиенту нужен только исходящий HTTP).
- После `SERVICE_HEALTH_FAILURES` неудач подряд сервис переводится в `offline`,
  создаётся pending-инцидент (если `AUTO_INCIDENT_ENABLED=1`, с cooldown
  `AUTO_INCIDENT_COOLDOWN`) и отправляется Telegram-уведомление. При
  восстановлении — `online` и уведомление up.
- В таблице процессов сервис виден со статусом из БД и URL health-check.

Настройка: задать имя и `health_url` на дашборде или
```powershell
curl.exe -X POST http://127.0.0.1:8000/api/services `
  -H "Content-Type: application/json" `
  -d '{"name":"sAuth","mode":"external","health_url":"http://127.0.0.1:8101/health"}'
```

### `push` — сервис сам шлёт heartbeat и логи

Поля формы: **имя сервиса** и (опционально) блок **«Управление»**:
`control_type` (`none` / `windows_service` / `systemd` / `pm2` / `pid`) и
`control_target` (имя службы/unit/pm2-процесса; для `pid` не используется).
Для `control_type=pid` дополнительно можно задать **путь к исходникам** и
**команду запуска** (они нужны для `start`/`restart`; без них доступен только
`stop`). URL и автозапуск для `push` не нужны; `health_url` запрещён — 400.

- Сервис отправляет `POST /api/heartbeat` (тело: `service_name` + статистика:
  `pid`, `threads`, `cpu`, `memory_mb`, `peak_memory_mb`, `uptime_seconds`,
  `process_start_time`, `executable`, `handles`, `hostname`, `python_version`,
  `client_version`, произвольные поля вроде `queue`/`rps`; клиент может отдавать
  доп. метрики через `extra_provider`) или `POST /api/services/<name>/heartbeat`.
  Менеджер сохраняет `last_heartbeat_at`, `heartbeat_payload` и ставит статус
  `online`.
- Логи отправляются на `POST /api/services/<name>/logs` (`level`, `stream`,
  `msg`): ERROR/CRITICAL попадают в `logs/<name>.err.log`, WARNING/INFO/DEBUG —
  в `logs/<name>.out.log`. По умолчанию принимаются только ERROR/CRITICAL
  (настройка `PUSH_LOG_MIN_LEVEL=ERROR`: по ошибкам создаются инциденты, а
  INFO/WARNING не засоряют диск); остальные уровни отбрасываются с
  `{"skipped": true}`. Для managed-сервисов фильтр не применяется.
- **Диагностический снимок по запросу**: при приёме ERROR/CRITICAL (или при
  создании инцидента для push-сервиса) менеджер кладёт запрос диагностики;
  клиент получает его в ответе `/logs`/`/api/heartbeat`, отправляет последние
  ~200 логов из локального буфера (все уровни, включая INFO/WARNING) на
  `POST /api/services/<name>/diagnostics`. Менеджер сохраняет снимок в
  `logs/<name>.snapshot.log`; `get_recent_logs` читает его вместе с out/err,
  сортирует и убирает дубли. Запрос живёт 120 секунд; если сервис недоступен,
  используются уже присланные логи.
- Консоль сама процесс не запускает (если не настроено управление); в таблице
  процессов показывается виртуальная строка `push` со статистикой из последнего
  heartbeat (CPU, память, PID, потоки, время heartbeat).
- Если heartbeat не приходил дольше `SERVICE_HEARTBEAT_TTL` (по умолчанию 60 с),
  `ServiceHealthMonitor` переводит сервис в `offline`, создаёт pending-инцидент
  и уведомляет Telegram.
- **Управление сервисом** (опционально): для push-сервиса на машине менеджера
  можно задать `control_type`/`control_target` —
  `windows_service` (`sc.exe stop/start/query <имя>`), `systemd`
  (`systemctl start/stop/restart <unit>`), `pm2`
  (`pm2 start/stop/restart <имя>`) или `pid` (adopt локального процесса по PID
  из heartbeat). Тогда кнопки ▶/■/↻ и `POST /api/processes/{name}/{action}` для
  push-сервиса разрешены; при `control_type=none` (по умолчанию) действия
  по-прежнему запрещены (400).
  - Команды выполняются локально на машине менеджера, без shell-склейки;
    цель проверяется (не пустая, ≤ 200 символов, без управляющих символов и не
    начинается с `-`). Для Windows-служб нужны права на управление службой
    (SCM), для systemd — соответствующие права `systemctl`, для pm2 — `pm2` в PATH.
  - `windows_service` проверяет состояние через `sc query` (числовой код
    состояния, устойчиво к локализации вывода) и ждёт `STOPPED`/`RUNNING` до
    15 с; коды «уже запущена» (1056) и «уже остановлена» (1062) считаются успехом.
  - Для `pm2` цель должна уже существовать в `pm2 jlist` — менеджер не создаёт
    новые pm2-процессы.
  - После успешного действия обновляется `services.status` (`online`/`stopped`),
    `last_control_at`; при `restart` — `last_restart_at` и запись в
    `restart_history`; действие пишется в аудит (`process.action`, поле `method`).
  - **Окно тишины:** пока статус `stopped`, а также `SERVICE_CONTROL_GRACE`
    (по умолчанию 120 с) после ручного start/restart, health-монитор не
    переводит push-сервис в `offline` и не создаёт инцидент по TTL heartbeat —
    сервису даётся время подняться и прислать первый heartbeat. После окна
    тишины при отсутствии heartbeat срабатывает обычная логика offline/инцидента.
  - **`pid` (adopt по PID):** менеджер берёт `pid`, `hostname`,
    `process_start_time` и `executable` из последнего heartbeat. Перед
    `stop`/`restart` проверяется: heartbeat с той же машины (`hostname`
    совпадает с машиной менеджера), локальный процесс с таким PID существует,
    время его старта (±1 с) и исполняемый файл совпадают с heartbeat. При
    несовпадении (PID переиспользован, процесс другой) действие отменяется.
    Нужен обновлённый `manager-client` 0.2.0+ (старый не присылает
    `process_start_time` и `executable`). Если heartbeat от старого клиента без
    идентичности, но указанного PID уже нет локально (устаревший heartbeat),
    `stop` считается выполненным, а `start`/`restart` запускают новый процесс;
    если PID существует — действие отменяется с просьбой обновить клиент.
    `stop` завершает дерево
    процессов (Windows — дерево через `taskkill /T /F`; Unix — SIGTERM → SIGKILL
    основному PID). `start` и `restart` запускают процесс по
    `source_path`/`start_command` (каталог с
    `main.py`/`app.py`/`__main__.py`/`run.py`, `.py`-файл или exe) в фоне без
    окна консоли; процесс не привязан к Job Object и переживает перезапуск
    менеджера. Для Python-команд режим логирования задаёт настройка
    `PID_LAUNCH_LOG_MODE`:
    - `push_errors` (по умолчанию) — `manager-client` перехватывает
      stderr/logging, в `logs/<name>.err.log` по HTTP уходят только
      ERROR/CRITICAL (по ним `LogIncidentWatcher` создаёт инцидент), а
      INFO/WARNING/DEBUG остаются в кольцевом буфере клиента и приходят снимком
      `logs/<name>.snapshot.log` по запросу менеджера при ошибке/инциденте
      (контекст перед ошибкой для AI); сырые stdout/stderr — в
      `logs/<name>.stdio.out.log`/`.stdio.err.log`. Эти raw-файлы ротируются
      внутри процесса через `sitecustomize` (`SUPERVISOR_STDIO_MODE=raw_rotate`):
      размер ограничен `PID_STDIO_LOG_MAX_BYTES` (по умолчанию 5 МБ),
      хранится `PID_STDIO_LOG_BACKUP_COUNT` архивов (`.1…N`, по умолчанию 2;
      0 — только текущий файл); менеджер не держит их открытыми, поэтому
      процесс переживает перезапуск менеджера;
    - `all_jsonl` — через `PYTHONPATH` внедряется
      `supervisor/sitecustomize.py`: все stdout/stderr пишутся JSONL в
      `logs/<name>.out.log`/`.err.log` (файлы очищаются при старте), а
      `manager-client` получает `MANAGER_CLIENT_STDIO_SUPERVISED=1` и не
      перехватывает stderr повторно, чтобы не дублировать ошибки через HTTP.
    Для нативных exe (без Python) raw-потоки всегда пишутся отдельно —
    `logs/<name>.stdio.out.log`/`.stdio.err.log`. Без команды запуска доступен
    только `stop`. Удалённые хосты не поддерживаются: PID adopt работает только
    для процесса на машине менеджера.
- Старт/стоп/рестарт для `push` без настроенного управления через API запрещены
  (400).

Клиент поставляется отдельным zero-dependency пакетом `manager-client`
(`client/`, импорт `manager_client`). Wheel собирается в CI и публикуется в
GitHub Releases рядом с `manager_services-windows.zip` (а также входит в
`manager_services-windows.zip` и артефакт Actions `manager-client`). Локально:
`scripts\build_client.bat` → `dist\client\manager_client-*.whl`.

Установка в venv сервиса (версию из релиза можно закрепить):

```bat
pip install manager_client-0.5.N-py3-none-any.whl
@rem или напрямую из GitHub Release:
pip install https://github.com/AntonGlyzin/manager_services/releases/download/v0.5.N/manager_client-0.5.N-py3-none-any.whl
```

Если локальный файл `manager_client.py` уже лежит в каталоге сервиса, его нужно
удалить — иначе он затенит установленный пакет. Для окружений без pip допустим
вендоринг одного файла `client/manager_client.py`.

Подключение в коде сервиса (внутри процесса сервиса, как можно раньше после
настройки логирования; `try/except`, чтобы клиент не ронял сервис):

```python
from manager_client import auto_install

client = auto_install("sAuth")  # можно разместить в settings.py сервиса
```

`auto_install` идемпотентен и ничего не делает в тестах (`APP_ENV=test` /
`PYTEST_CURRENT_TEST`) и при `MANAGER_CLIENT_DISABLED=1` (или
`MANAGER_CLIENT_ENABLED=0`); безусловный вариант — `install("sAuth")` или
`ManagerClient.from_env("sAuth"); client.start()`. Настройки подключения —
переменные окружения `MANAGER_URL` (по умолчанию `http://127.0.0.1:8000`),
`APP_TOKEN` (если включена авторизация), `SERVICE_NAME` и `MANAGER_LOG_LEVEL`
(порог пересылаемых логов, по умолчанию `ERROR` — только ERROR/CRITICAL).

`ManagerClient` сам шлёт heartbeat раз в `heartbeat_interval` (15 с):
`client_version`, `threads`, `memory_mb`, `cpu` (% загрузки процесса с прошлого
замера, 100% = одно ядро), `pid`. Он перехватывает `stderr` (tee в консоль), а также
подключает уже созданные `logging.StreamHandler` (например, `ConsoleHandler`,
созданный до `client.start()`) — уровень записи берётся из `record.levelname`.
Логи ниже `min_log_level` (по умолчанию `ERROR`) не отправляются; порог можно
задать аргументом `min_log_level` или `MANAGER_LOG_LEVEL`.
Если менеджер
недоступен, клиент не бросает сервис в лавину ошибок: диагностика пишется в
исходный stderr с троттлингом (по умолчанию не чаще раза в 60 с на текст
ошибки), а отправка на короткое время приостанавливается (backoff до 15 с).
Каждый ретрай не логируется, номера попыток и счётчики подавленных повторов не
выводятся.

При первом успешном запросе клиент один раз пишет в исходный stderr
`[manager_client] подключён к <url>`, а после сбоя — `подключение
восстановлено: <url>`; успешные heartbeat дальше не засоряют лог.
Логирование событий подключения отключается `log_connection_events=False` или
переменной `MANAGER_LOG_CONNECT=0`. Ошибки недоступности менеджера можно
полностью отключить `log_connection_errors=False` / `MANAGER_LOG_CONNECT_ERRORS=0`,
а интервал их троттлинга задать `error_log_interval` /
`MANAGER_LOG_ERROR_INTERVAL` (по умолчанию 60 с). Это удобно, если менеджер
запускается окном (`--desktop`) и закрывается на время: `push`-сервисы
продолжают работать, а их логи не засоряются сообщениями о недоступности
менеджера; при его возвращении связь восстанавливается автоматически.

`managed`-сервисам клиент не нужен (процесс и логи собирает супервизор
менеджера); `push` — для сервисов со своим жизненным циклом, отдельным venv или
на другой машине. Для мультипроцессных сервисов (gunicorn и т.п.) heartbeat
должен слать один процесс, иначе `pid`/память будут «мигать» между воркерами.
При удалённом менеджере нужны `--host` не-loopback, `APP_TOKEN`, хост в
`APP_ALLOWED_HOSTS` и желательно HTTPS/доверенная сеть.

Настройка: создать сервис с `mode=push`, затем запустить сервис с
`manager_client` (см. `tests/fake_services/fake_push.py`):
```powershell
curl.exe -X POST http://127.0.0.1:8000/api/services `
  -H "Content-Type: application/json" -d '{"name":"sAuth","mode":"push"}'
```

Общие настройки мониторинга режимов (`/settings` или `.env`):
`SERVICE_HEALTH_INTERVAL`, `SERVICE_HEALTH_TIMEOUT`, `SERVICE_HEALTH_FAILURES`,
`SERVICE_HEARTBEAT_TTL`, `SERVICE_CONTROL_GRACE`, `PID_LAUNCH_LOG_MODE`, `PID_STDIO_LOG_MAX_BYTES`, `PID_STDIO_LOG_BACKUP_COUNT`, `PUSH_LOG_MIN_LEVEL`, `AUTO_INCIDENT_ENABLED`,
`AUTO_INCIDENT_COOLDOWN`, `TELEGRAM_ENABLED`/`TELEGRAM_CHAT_ID`/`TELEGRAM_BOT_TOKEN`.

## Запуск и остановка managed-процесса сервиса

`ProcessSupervisor.register_service()` строит `ManagedProcess`:

1. Если задана `start_command` — разбирает её через `shlex` (Windows-кавычки
   сохраняются), рабочая папка — каталог `source_path` (или его родитель для
   файла). Если `source_path` не существует — cwd = корень проекта.
2. Если `start_command` пуста:
   - `source_path` — каталог: cwd = он; ищется первый существующий из
     `main.py`, `app.py`, `__main__.py`, `run.py`; команда
     `[sys.executable, <entrypoint>]`;
   - `source_path` — `.py`-файл: cwd = его каталог, команда
     `[sys.executable, <путь к файлу>]`;
   - `source_path` — другой файл: команда `[<путь к файлу>]`;
   - если пути нет/каталог пуст — процесс получает текст ошибки
     (`last_error`), статус `errored`, при попытке запуска вернётся эта ошибка.
3. Окружение: копия `os.environ` + 
   - `PYTHONPATH = <корень>/supervisor` (+ существующий `PYTHONPATH` через `;`);
   - `SERVICE_NAME = <имя сервиса>`;
   - `PROJECT_ROOT = <корень проекта>`;
   - `PYTHONUNBUFFERED=1`, `PYTHONIOENCODING=utf-8`, `PYTHONUTF8=1` (если не заданы).
4. Логи: `logs/<safe_name>.out.log` и `logs/<safe_name>.err.log`
   (`safe_name` — имя, очищенное до `[\w.-]`); файлы открываются в append.
5. Запуск — `subprocess.Popen` без окна (`CREATE_NO_WINDOW` на Windows),
   `stdin=DEVNULL`. Остановка: `terminate()`, ожидание до 5 с, затем `kill()`.

Управление:
- кнопки ▶/■/↻ на дашборде (и в таблице «Процессы», и в строке сервиса —
  для `managed`, а для `push` — если задан `control_type`/`control_target`);
- `POST /api/processes/{name}/{start|stop|restart}` (для external и push без
  настроенного управления → 400; для controlled push — управление по имени
  службы/процесса);
- при рестарте через API в БД обновляется `services.status`, а при успешном
  рестарте — `last_restart_at` и запись в `restart_history`
  (`reason="web console restart"`).
- `autostart=True` — запуск в `ProcessManager.autostart()` при старте веба,
  если имя не занято процессом pm2.

`restart_ai_worker()` (используется после переиндексации) работает так:
запущенный managed-процесс перезапускается; если он не запущен, но `ai_worker`
есть в pm2 — `pm2 restart ai_worker`; иначе managed-процесс запускается заново.

## Типы логирования (`logscan`)

Парсеры зарегистрированы в `logscan.LOG_PARSERS` (реестр расширяемый:
наследник `LogSourceParser` + запись в словарь). Тип выбирается при добавлении
или редактировании сервиса.

### `python_logging` (`logscan/python_logging.py`)

AST-разбор всех `.py`-файлов по пути `source_path`:

- вызовы методов уровней `debug`, `info`, `warning`, `warn`, `error`,
  `exception`, `critical`, `fatal`, `log`;
- получатель должен выглядеть как логгер: в цепочке имён есть `log`
  (`logging`, `logger`, `log`, `self.logger`, `self._logger`, `LOGGER` и т.п.);
- `exception` → уровень `ERROR`, `warn` → `WARNING`, `fatal` → `CRITICAL`;
- `logging.log(level, msg)` — уровень берётся из первого аргумента
  (строка или `logging.ERROR`), сообщение — из второго;
- извлечение сообщения (`extract_template`):
  - строковые литералы;
  - f-строки: литеральные куски + `{выражение}` для подстановок;
  - `%`-форматирование (`'... %s' % x`): берётся левая строка-шаблон;
  - `'...'.format(...)`: берётся строка-основа;
  - конкатенация (`+`): известные части склеиваются, неизвестные → `{...}`;
  - полностью динамические выражения (например, `logging.info(tbl_name)`)
    не извлекаются и считаются в `skipped_dynamic`.
- сообщение нормализуется (пробелы схлопываются, длина ≤ 500 символов).

### `sitecustomize` (`logscan/sitecustomize.py`)

Для сервисов, которые пишут plain-text в stdout/stderr и оборачиваются
`supervisor/sitecustomize.py`:

- вызовы `print(...)`, `sys.stdout.write(...)`, `sys.stderr.write(...)`
  (и просто `stdout.write`/`stderr.write`);
- списки сценариев `SCENARIOS = [(вес, "LEVEL", "шаблон"), ...]`
  (как у демо-сервисов `services/svc_*.py`);
- уровень для print/write выводится по тексту сообщения (как в
  `sitecustomize._guess_level`), по умолчанию `INFO` (stderr → `WARNING`).

### `custom` (`NoopParser`)

Автосбор не выполняется; знания добавляются только вручную в
`knowledge/<service>/manual.md` (подходит для других языков и нестандартного
логирования).

## Обход файлов и запись знаний

`logscan/collector.py`:

- путь может быть файлом или каталогом; ищутся `*.py` рекурсивно;
- исключаются каталоги: `.git`, `.hg`, `.svn`, `.venv`, `venv`, `env`,
  `__pycache__`, `node_modules`, `.idea`, `.vscode`, `.mypy_cache`,
  `.pytest_cache`, `site-packages`, `dist`, `build`, `.tox`, `logs`;
  скрытые каталоги (начинающиеся с `.`) также пропускаются;
- файлы > 5 МБ пропускаются (с записью в `errors`);
- кодировки: UTF-8, затем cp1251, затем UTF-8 с заменой;
- синтаксические ошибки Python не роняют сбор — файл попадает в `errors`,
  остальные обрабатываются;
- одинаковые шаблоны (уровень + текст) объединяются, счётчик повторов
  `occurrences` выводится в markdown;
- сортировка по файлу/строке — стабильный diff при повторной генерации.

Результат:
- `knowledge/<safe_service>/<safe_service>_logs.md` — перезаписывается.
  Структура: заголовок, метаданные (источник, тип, число файлов/шаблонов,
  пропущенные динамические, дата), раздел «Ошибки чтения/разбора» при наличии,
  затем секции `## <относительный путь файла>` со строками
  `- **LEVEL** \`шаблон\` — строка N[, повторов: K]`.
- `knowledge/<safe_service>/manual.md` — создаётся, только если его ещё нет;
  шаблон содержит раздел «Ручные шаблоны и пояснения». Его не перезаписывает
  автосбор, сюда пишут вручную смысл логов, причин и действий.

После сбора знаний индекс RAG нужно пересобрать (кнопка «Переиндексировать
RAG»); сам сбор индекс не трогает.

## Ответ плагина `collect_logs`

```json
{
  "service": "sAuth",
  "source_path": "C:\\services\\service-A",
  "logging_type": "python_logging",
  "files_scanned": 51,
  "files_failed": 0,
  "templates_found": 68,
  "skipped_dynamic": 15,
  "errors": [],
  "service_dir": "...\\knowledge\\sAuth",
  "logs_path": "...\\knowledge\\sAuth\\sAuth_logs.md",
  "manual_path": "...\\knowledge\\sAuth\\manual.md",
  "manual_created": false
}
```

## Логирование runtime-логов (`supervisor/sitecustomize.py`)

Файл внедряется в процесс сервиса через `PYTHONPATH=supervisor` (без правки
кода сервиса): CPython при старте импортирует `sitecustomize`.

Что делает `sitecustomize`:
- подменяет `sys.stdout` и `sys.stderr` писателем `_JsonLineWriter`: каждая
  строка превращается в JSONL-запись:
  `{"ts": "...", "level": "INFO|WARNING|ERROR|...", "service": "...", "pid": 123,
  "stream": "stdout|stderr", "msg": "исходная строка"}`;
- определяет уровень по тексту строки (`ERROR`, `WARNING`, `INFO`, `DEBUG`,
  `CRITICAL` и синонимы; побеждает самый ранний токен, при равенстве —
  более важный); без токенов: stdout → `INFO`, stderr → `WARNING`;
- ставит `sys.excepthook`, логирующий необработанные исключения как
  структурированные записи;
- включает `faulthandler.dump_traceback_later(DUMP_INTERVAL, repeat=True)` —
  дампы стеков всех потоков в `logs/dumps/<service>.<pid>.dump`
  (на Windows нет SIGUSR1, поэтому таймер);
- пишет маркер `sitecustomize loaded | service=... | pid=... | argv=...`.

Ошибки самого супервизора подавляются, чтобы не ломать сервис.

Именно эти JSONL-логи читает инструмент агента `get_recent_logs`
(`logs/<service>.out.log` и `.err.log`), а дашборд показывает в панели
«Логи процесса». Если сервис запущен мимо веб-консоли/без `PYTHONPATH=supervisor`,
его логи в `logs/` не попадают. Логи самого менеджера (FastAPI/uvicorn,
HTTP access-запросы и сообщения приложения) пишутся с ротацией в
`logs/manager.log` (`RotatingFileHandler`, архивы `manager.log.1…N`, размер и
число архивов — `MANAGER_LOG_MAX_BYTES`/`MANAGER_LOG_BACKUP_COUNT`) и
дублируются в консоль `run.py`.

## Демо-сервисы и legacy-супервизор

- `services/svc_auth.py` … `svc_reports.py` — 5 демо-сервисов, пишут
  plain-text в stdout; сценарии заданы списками `SCENARIOS` (вес, уровень,
  шаблон), `_base.py` реализует `emit`/`run_forever`.
- `ecosystem.config.js` — pm2-конфигурация legacy-режима: 5 сервисов
  (`PYTHONPATH=supervisor`, `SERVICE_NAME`, `PROJECT_ROOT`, `DUMP_INTERVAL`),
  `ai_worker` (`--loop`) и `web_api`. Логи — `logs/<name>.out.log`/`.err.log`.
- `ecosystem.config.js` — опциональная конфигурация pm2; основной сценарий
  (`run.py`) от неё не зависит. pm2-процессы при этом видны в дашборде
  (менеджер не создаёт дубли).

## Базовые тестовые инциденты

`ai/presets.py` (`TEST_INCIDENTS`) содержит базовые сценарии: `gateway_timeout`,
`brute_force`, `reports_oom`, `smtp_outage`, `db_timeout`. У каждого есть
сервис по умолчанию, сводка и строка ошибки (`log_level`/`log_message`).
`GET /api/test-incidents` отдаёт этот список — сценарии не зависят от сервисов,
добавленных в БД.

`POST /api/incidents/test` (тело: `preset`, необязательные `service_name` и
`summary`):

1. находит сервис по имени или создаёт его автоматически (`mode=push`);
2. дописывает JSONL-запись ошибки в `logs/<service>.err.log` с
   `source: test_incident` (её видит инструмент `get_recent_logs`; авто-инцидент
   `LogIncidentWatcher` такие записи пропускает);
3. создаёт `pending`-инцидент и ставит его в очередь AI Worker.

`GET /api/services/{id}/incident-suggestions` формирует подсказки для формы:

1. базовые сценарии `ai/presets.py` — доступны всегда (имя демо-сервиса в
   сводке заменяется на выбранный сервис);
2. шаблоны из `knowledge/<service>/*_logs.md`, отсортированные по важности
   (`CRITICAL`, `ERROR`, `WARNING`, `INFO`, `DEBUG`), до 8 штук;
3. если знаний нет — общая подсказка «Проверка сервиса X: …».

На дашборде выбор сценария → (необязательно) сервис → редактируемая сводка →
создание инцидента. Сервис из списка нужен только если хочется привязать
тестовый инцидент к своему сервису.

Время создания инцидента хранится в UTC (SQLite возвращает naive-datetime),
API отдаёт ISO с `+00:00`, а интерфейс и фильтр `dt` показывают локальное
время браузера/машины.
