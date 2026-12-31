# Сервисы, логи и сбор шаблонов

## Модель сервиса (`db.models.Service`)

| Поле | Тип | Назначение |
|---|---|---|
| `id` | int PK | Идентификатор |
| `name` | str(64) unique | Имя сервиса (вводит пользователь; не `ai_worker`/`llama_server`) |
| `status` | str(32) | Статус из БД: `unknown`, `online`, `stopped`, `errored` |
| `last_restart_at` | datetime? | Время последнего перезапуска |
| `source_path` | text? | Путь к файлу или каталогу исходников **строкой** (не привязан к ФС) |
| `logging_type` | str(32) | Тип логирования: `python_logging`, `sitecustomize`, `custom` |
| `start_command` | text? | Команда запуска процесса (необязательно) |
| `autostart` | bool | Запускать вместе с веб-приложением |

Связанные таблицы: `incidents` (`incident.service_id`), `restart_history`.
При удалении сервиса через API удаляются его инциденты, анализы ИИ и история
перезапусков; каталог `knowledge/<service>/` сохраняется.

Колонки `source_path`, `logging_type`, `start_command`, `autostart`
добавлены миграциями `0002_service_source`, `0003_service_process`; при запуске
`init_db()` проверяет `PRAGMA table_info(services)` и досоздаёт недостающие
колонки в существующей SQLite-БД.

## Запуск и остановка процесса сервиса

`ProcessManager.register_service()` строит `ManagedProcess`:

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
- кнопки ▶/■/↻ на дашборде (и в таблице «Процессы», и в строке сервиса);
- `POST /api/processes/{name}/{start|stop|restart}`;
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
его логи в `logs/` не попадают (runtime-логи пока не собираются отдельным
плагином).

## Демо-сервисы и legacy-супервизор

- `services/svc_auth.py` … `svc_reports.py` — 5 демо-сервисов, пишут
  plain-text в stdout; сценарии заданы списками `SCENARIOS` (вес, уровень,
  шаблон), `_base.py` реализует `emit`/`run_forever`.
- `ecosystem.config.js` — pm2-конфигурация legacy-режима: 5 сервисов
  (`PYTHONPATH=supervisor`, `SERVICE_NAME`, `PROJECT_ROOT`, `DUMP_INTERVAL`),
  `ai_worker` (`--loop`) и `web_api`. Логи — `logs/<name>.out.log`/`.err.log`.
- `manager_services.bat` и `scripts/` — старый способ запуска через pm2
  (start/stop/restart/status, start_llm.ps1, start_all.ps1 и т.д.).
  Новый сценарий (`run.py`) от них не зависит; pm2-процессы при этом видны и
  управляются из дашборда (менеджер не создаёт дубли).

## Подсказки для тестового инцидента

`GET /api/services/{id}/incident-suggestions` формирует список сводок:

1. встроенные пресеты `ai/presets.py` (`INCIDENT_PRESETS`, русские названия
   `PRESET_TITLES`) — если имя сервиса совпадает с демо-`svc_*`;
2. шаблоны из `knowledge/<service>/*_logs.md`, отсортированные по важности
   (`CRITICAL`, `ERROR`, `WARNING`, `INFO`, `DEBUG`), до 8 штук; сводка вида
   «В логах сервиса X появляются сообщения уровня ERROR: … Определи причину и
   что делать.»;
3. если знаний нет — общая подсказка «Проверка сервиса X: …».

На дашборде выбор сервиса → выбор подсказки → редактируемая сводка → создание
инцидента. Так тестовый инцидент всегда привязан к существующему в БД сервису.
