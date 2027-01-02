# Эксплуатация и диагностика

## Запуск и остановка

### Новый способ (рекомендуется)

```powershell
.venv\Scripts\python.exe run.py
# или другой порт:
.venv\Scripts\python.exe run.py --port 8010
```

Остановка — `Ctrl+C` в консоли. Вместе с веб-приложением запускаются и при
выходе останавливаются управляемые процессы (`ai_worker`, при local-провайдере
`llama_server`, сервисы с `autostart`).

Типовые параметры запуска:

```powershell
.venv\Scripts\python.exe run.py --host 127.0.0.1 --port 8000 --log-level info
# --color включает цветные ANSI-логи uvicorn (по умолчанию выключены,
# потому что в cmd.exe они выглядят как ←[32m)
```

### Опциональный запуск через pm2

В репозитории есть `ecosystem.config.js` (5 демо-сервисов + `ai_worker` +
`web_api`) — его можно использовать, если pm2 уже установлен:

```powershell
pm2 start ecosystem.config.js
```

Если pm2-стек уже запущен, не запускайте одновременно второй `run.py` на том
же порту — либо остановите pm2-процесс `web_api`. Если запущен только `run.py`,
а pm2-процессов `ai_worker` нет, дублей не будет; если `ai_worker` есть в pm2,
`run.py` не станет запускать свой managed-worker, а `restart_ai_worker()` будет
перезапускать его через `pm2 restart ai_worker`. Основной сценарий — `run.py`,
скрипты `scripts/` для pm2-стека в репозиторий не входят.

## Менеджер как служба ОС (автозапуск)

Менеджер можно установить службой Windows или systemd-службой Linux — тогда он
стартует при загрузке/входе без открытой консоли, а управление идёт штатными
средствами ОС (`services.msc` / `sc.exe` / `systemctl`). Установка, удаление и
управление доступны через `run.py service <команда>` (или
`manager_services.exe service <команда>` в собранном комплекте):

| Команда | Что делает |
|---|---|
| `install` | идемпотентно установить службу (существующую остановить и переустановить), включить автозагрузку и запустить, проверить `/health` |
| `uninstall` | остановить и удалить службу; `data/`, `logs/`, `.env`, `knowledge/` не трогаются |
| `start` / `stop` / `restart` | запустить / остановить / перезапустить службу |
| `status` | состояние службы + проверка `http://<host>:<port>/health` |

Общие опции: `--name NAME` (по умолчанию `manager_services`), `--host`/`--port`
(по умолчанию `127.0.0.1:8000`), `--timeout СЕК` (ожидание `/health`, по
умолчанию 60), для `install` — `--exe PATH` (явный путь к собранному exe) и
`--dry-run` (только показать конфиг службы, ничего не менять; права
администратора/root и пароль не нужны).

Если порт отличается от 8000, его нужно передавать и в `status`/`start`/`restart`
(они проверяют `/health` по этому адресу), например `run.py service status --port 8010`.
Остановка службы штатная: `run.py` завершает lifespan и
`process_manager.shutdown()` останавливает управляемые процессы (`ai_worker`,
`llama_server`, managed-сервисы с `autostart`); push/PID-сервисы, работающие
вне менеджера, не убиваются.

### Windows (WinSW)

```powershell
# из репозитория — PowerShell/cmd от имени администратора:
scripts\install_service.bat
# из собранного комплекта manager_services-windows — install_service.bat рядом с exe
# другие команды:
.venv\Scripts\python.exe run.py service status
.venv\Scripts\python.exe run.py service restart
scripts\uninstall_service.bat
```

- Скрипты и `run.py service install|uninstall|start|stop|restart` сами запрашивают
  повышение прав через UAC, если консоль запущена без прав администратора:
  открывается отдельное окно администратора (с запросом пароля учётной записи
  службы), исходная консоль ждёт завершения и печатает код возврата. Если UAC
  отклонить — будет ошибка «запрос прав администратора отклонён»; при ошибке в
  окне администратора оно остаётся открытым до нажатия Enter. `status` и
  `install --dry-run` работают без повышения прав. Можно запустить и вручную из
  терминала от имени администратора.
- Хост службы — [WinSW](https://github.com/winsw/winsw) 2.15.0 (`WinSW.NET462.exe`,
  нужен .NET Framework 4.6.2+ — есть на Windows 10 1607+/Server 2016+/Windows 11).
  Бинарник автоматически скачивается в `data/service/manager_services.exe`
  (SHA-256 проверяется) при первой установке; свой файл можно указать через
  `--winsw PATH`.
- По умолчанию служба запускается **от текущей учётной записи Windows**
  (определяется через `whoami` на конкретной машине); при установке спросит
  пароль, передаст его SCM и выдаст право «Log on as a service». В XML-конфиге
  пароль и блок `serviceaccount` после установки удаляются — SCM хранит
  учётные данные сам. Явно задать аккаунт: `--account "DOMAIN\user"`; без
  пароля (от SYSTEM): `--account LocalSystem`.
- Для неинтерактивной установки пароль можно взять из переменной окружения:
  `install_service.bat --password-env SERVICE_PASSWORD`.
- Учётная запись `LocalSystem` проще (не нужен пароль), но у неё свой профиль:
  HF-кэш моделей RAG и `pm2` пользователя не видны, а запускаемые менеджером
  сервисы будут работать от SYSTEM. Для домашней/рабочей машины разработчика
  лучше текущая учётная запись.
- Что создаётся: `data/service/<name>.exe` (WinSW), `data/service/<name>.xml`
  (конфиг без пароля), логи stdout/stderr WinSW —
  `logs/service/<name>.out.log`/`.err.log` с ротацией (10 МБ × 5 файлов);
  основные логи приложения — `logs/manager.log` (ротация `MANAGER_LOG_*`).
- Конфиг: автозапуск `Automatic`, восстановление при падении
  `onfailure restart 5 sec`, остановка с `stopparentprocessfirst` (аналог
  Ctrl+C для graceful shutdown). Опции установки: `--no-start` (не запускать
  сейчас), `--dry-run`.
- Из собранного onefile exe (`manager_services.exe service install`) WinSW
  запускает exe; первичная распаковка PyInstaller не мешает SCM, потому что
  службой владеет WinSW, а не сам exe.

### Linux (systemd)

```bash
# из репозитория; скрипт сам вызовет sudo при необходимости:
bash scripts/install_service.sh
# либо:
sudo .venv/bin/python run.py service install
# управление:
.venv/bin/python run.py service status
sudo .venv/bin/python run.py service restart
bash scripts/uninstall_service.sh
```

- Создаётся `/etc/systemd/system/<name>.service` (unit `manager_services.service`):
  `Type=simple`, `Restart=on-failure`, `RestartSec=5`, `TimeoutStopSec=30`,
  `KillMode=mixed`, `WantedBy=multi-user.target`. stdout/stderr идут в journald
  (`journalctl -u manager_services -f`), логи приложения — `logs/manager.log`.
- Пользователь службы по умолчанию: `SUDO_USER` (если установка через `sudo`)
  или текущий пользователь; группа — его основная группа. Явно:
  `--user USER --group GROUP`; путь unit-файлов для нестандартных систем —
  `--unit-dir DIR`. Установка/удаление/start/stop/restart требуют root
  (`sudo`), `status` — нет.
- `install` выполняет `systemctl daemon-reload`, `systemctl enable`,
  `systemctl start` (или `restart`, если служба уже была активна), затем ждёт
  `/health`. `uninstall` — `stop`, `disable`, удаление unit-файла и
  `daemon-reload`.

## База данных и миграции

SQLite `data/app.db`, SQLAlchemy 2.0 async + aiosqlite, WAL:
на каждом соединении `PRAGMA journal_mode=WAL`, `synchronous=NORMAL`,
`busy_timeout=5000`.

Таблицы: `services`, `incidents`, `ai_analyses`, `restart_history`.

Alembic:
- `0001_initial` — начальная схема;
- `0002_service_source` — `services.source_path`, `services.logging_type`;
- `0003_service_process` — `services.start_command`, `services.autostart`;
- `0004_incident_lease` — lease/claim/retry полей очереди и `ai_analyses.steps/error`;
- `0005_service_mode_health` — `services.mode`, `services.health_url`;
- `0006_service_heartbeat` — `services.last_heartbeat_at`, `services.heartbeat_payload`.

`init_db()` при старте `run.py` вызывает `Base.metadata.create_all` и затем
досоздаёт недостающие колонки `services` через `ALTER TABLE` (для уже
существующей БД). Для «чистой» истории схемы можно использовать Alembic:

```powershell
.venv\Scripts\python.exe -m alembic upgrade head
```

`DB_PATH` переопределяет путь к БД. При переключении на другую БД просто
стартуйте `run.py` — таблицы создадутся, а сервисы добавляются через UI.

## Порты

| Порт | Что |
|---|---|
| 8000 | Веб-консоль (`run.py`) |
| 8080 | Локальный LLM `llama-server` (при `LLM_PROVIDER=local`) |
| 9090 | Prometheus (legacy-скрипт) |

## Процессы: как читать статусы

Заголовок таблицы — «Процессы» (без привязки к pm2): статистика собирается из
разных источников.

- **pm2-процессы** (`source: "pm2"`): статус `online`/`stopped`/`errored`,
  CPU/память из `pm2 jlist`, кнопки управления из веба отсутствуют (управление
  через pm2). Клик по строке показывает логи из путей pm2.
- **managed-процессы** (`source: "managed"`): `ai_worker`, `llama_server`,
  managed-сервисы из БД. Кнопки ▶/■/↻; CPU/память для managed-процессов не
  измеряются (`—`). Статусы:
  - `online` — процесс запущен;
  - `stopped` — не запущен (или нормально остановлен);
  - `errored` — ошибка запуска (нет пути/команды/бинаря) или процесс завершился
    с ненулевым кодом; текст ошибки показывается под именем;
  - `disabled` — `llama_server` при `LLM_PROVIDER=external`.
- **external-сервисы** (`source/mode: "external"`): виртуальная строка со
  статусом health-check (`online`/`offline`), URL в примечании; управление
  процессом через консоль запрещено.
- **push-сервисы** (`source/mode: "push"`): виртуальная строка со статусом из
  heartbeat и статистикой из `heartbeat_payload` (CPU, память из `memory_mb`,
  PID, потоки, время последнего heartbeat). При отсутствии heartbeat дольше
  `SERVICE_HEARTBEAT_TTL` — `offline` + авто-инцидент (кроме `status=stopped` и
  окна тишины `SERVICE_CONTROL_GRACE`). Если задано управление
  (`windows_service`/`systemd`/`pm2`/`pid`), доступны кнопки ▶/■/↻.
- `ai_worker` перезапускается автоматически после переиндексации RAG;
  `restart_ai_worker()`: managed → pm2 → запуск заново.

## Частые проблемы и решения

### Сайт не открывается, а в логах `GET /v1/models 404` / `GET /health 200`

`/v1/models` — путь OpenAI-совместимого API, а не веб-консоли; такого маршрута
у веб-приложения нет, 404 ожидаем. Открывайте именно
`http://127.0.0.1:8000/` (без пути, без `https`). Проверить сервер можно:

```powershell
curl.exe -i http://127.0.0.1:8000/
```

Если браузер не открывает localhost — попробуйте инкогнито/другой браузер
(расширения/прокси) или другой порт (`--port 8010`).

### Порт занят (`[Errno 10048]` / address already in use)

Найдите процесс на порту и остановите его либо запустите на другом порту:

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen
.venv\Scripts\python.exe run.py --port 8010
```

### Файлы `data\app.db` / `logs\ai_worker.out.log` заняты другим процессом

Причина — осиротевшие дочерние процессы (`ai_worker`, `llama_server`, сервисы),
если веб-приложение закрыли аварийно (например, крестиком консоли), и
`shutdown()` не успел выполниться. В текущей версии дочерние процессы
привязаны к Windows Job Object с `KILL_ON_JOB_CLOSE` — при завершении
веб-процесса ОС убивает их автоматически; при штатной остановке используется
`taskkill /T /F`, чтобы завершить и дочерний процесс venv-лаунчера.

Если процессы остались от старой версии (или процесс запущен вне консоли) —
найдите и остановите их вручную:

```powershell
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'manager_services-main' -and $_.CommandLine -match 'ai\.worker' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

Проверить, что файлы больше не заблокированы (и порт 8000 свободен):

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
```

Не запускайте несколько экземпляров веба на одном порту; старые воркеры
(запущенные до исправления) могли остаться после каждого закрытия консоли.

### Сервис не запускается

Смотрите текст ошибки под именем процесса в таблице «Процессы» и stderr в
панели логов:
- «не указан путь к исходникам» — заполните `source_path` у сервиса;
- «путь к исходникам не найден» — проверьте строку пути (абсолютный путь на
  этой машине/в контейнере);
- «не найден main.py/app.py…» — укажите явную «Команду запуска», например
  `C:\Python39\python.exe main.py`;
- процесс стартует и сразу падает — не хватает зависимостей в `.venv` проекта.
  Укажите в команде запуска интерпретатор окружения сервиса;
- сервис уже запущен внешне — не запускайте второй экземпляр либо остановите
  внешний; для сбора логов достаточно кнопки «Собрать логи» (если runtime-логи
  не нужны).

### `sqlite3.OperationalError: database is locked`

- В обычном запуске используется пул соединений SQLAlchemy; `busy_timeout=5000`
  выставляется ПЕРВЫМ на каждом соединении, `journal_mode=WAL` включается один
  раз (только если БД ещё не в WAL). `NullPool` — только для тестов
  (`APP_ENV=test`/`APP_TESTING=1`), где соединения живут в разных event loop.
- Воркер перехватывает кратковременные `database is locked` в цикле опроса и
  повторяет попытку через `LLM_POLL_INTERVAL`, не падая.
- Если ошибка повторяется: проверьте, что не запущено несколько экземпляров
  воркера/веба на одну БД, и что путь `DB_PATH` не на сетевом диске;
  перезапустите `run.py`.

### Доступ к веб-консоли / токен `APP_TOKEN`

- Если в `.env`/окружении задан `APP_TOKEN`, все страницы и API требуют вход:
  браузер перенаправляется на `/login`, API — `Authorization: Bearer <token>`,
  `X-API-Token` или `Basic`. Выход — `/logout`.
- Пустой `APP_TOKEN` допустим только на loopback (`127.0.0.1`/`localhost`/`::1`);
  `run.py --host 0.0.0.0` без токена завершится с ошибкой (код 2).
- Запросы с чужим `Host` отклоняются с 400 (`invalid host header`), с чужим
  `Origin`/`Sec-Fetch-Site` для POST/PUT/PATCH/DELETE — с 403.
- `LLM_EXTERNAL_BASE_URL`, `APP_TOKEN`, `APP_ALLOWED_HOSTS` через `/settings` не
  меняются — только вручную в `.env`. Опасные изменения путей (`LLAMA_SERVER_BIN`,
  `LLAMA_MODEL_PATH`, каталоги RAG) спрашивают подтверждение и пишутся в
  `data/audit.jsonl`.

### Инцидент долго в `analyzing` / повторные попытки

- Воркер держит lease (`claimed_at`) и продлевает его heartbeat'ом, пока агент
  работает; при падении воркера инцидент с истёкшим `LLM_LEASE_SECONDS` вернётся
  в `pending` при старте/периодической проверке другого воркера.
- При временной ошибке LLM/невалидном отчёте инцидент уходит в retry с паузой
  `LLM_RETRY_BACKOFF·2^(attempts-1)`; после `LLM_MAX_ATTEMPTS` попыток —
  терминальный `failed`. Причина последней ошибки — в `incidents.last_error` и
  `ai_analyses.error`, шаги — в `ai_analyses.steps`.
- 400/401/403 от LLM (`LlmClientError`) не ретраятся — проверьте ключ/модель.

### LLM недоступна / инцидент `failed`

- Проверьте `/plugins` → `llm_check` и `/ready`.
- Внешняя LLM: нужен действующий ключ OpenCode Go и модель с доступом
  (например, `opencode-go/deepseek-v4.1-flash`); при 403/404 проверьте ключ и
  имя модели в `/settings`. Клиент сам добавляет обязательный заголовок
  `x-opencode-session`.
- Локальная LLM: проверьте `LLAMA_SERVER_BIN`, `LLAMA_MODEL_PATH`, порт 8080,
  что процесс `llama_server` в статусе `online`; при отсутствии видеокарты
  используйте `LLM_PROVIDER=external`.
- После 3 подряд ошибок (`LLM_CIRCUIT_THRESHOLD`) срабатывает circuit breaker
  на 30 с (`LLM_CIRCUIT_COOLDOWN`) — запросы временно блокируются.
- Причина отказа сохраняется в `ai_analyses.recommendation` (`LLM unavailable:
  ...`), детали запроса — в `data/ai_requests.jsonl`.

### Инцидент висит в `pending`

AI Worker не запущен или не может опрашивать БД:
- в таблице «Процессы» `ai_worker` должен быть `online`; если `stopped` —
  нажмите ▶ или проверьте `AUTOSTART_WORKER=1` и перезапустите `run.py`;
- если `errored` — смотрите stderr в логах `ai_worker` (например, ошибка
  импорта зависимостей — проверьте `.venv`).

### RAG-поиск пустой или «индекс не найден»

Соберите индекс: дашборд → «Переиндексировать RAG» (или `/plugins` →
`rag_index`). При первом запуске скачиваются модели e5-small и реранкера
(нужен доступ к huggingface.co). Проверьте каталог
`RAG_INDEX_DIR` (`data/index/`): должны быть `chunks.jsonl` и `vectors.npy`.
После правки `knowledge/` индекс нужно пересобирать вручную/кнопкой (кроме
смены `INDEX_AFFECTING_KEYS` в `/settings` — тогда запускается автоматически).

### Оценка RAG зависла на 2% / во время оценки таймаутятся heartbeat и логи

- Раньше `sentence-transformers` при каждом старте проверял HuggingFace Hub за
  метаданными: при 429/offline это давало долгие ретраи, хотя модели уже в
  кэше. Теперь `Embedder` и `Reranker` сначала грузят модель с
  `local_files_only=True` и только при отсутствии кэша идут в сеть. Если
  задача всё ещё долго стоит на «Загружаю модель…» — проверьте кэш
  `~/.cache/huggingface` и при необходимости один раз дайте доступ к Hub.
- Тяжёлые фоновые задачи (`JobManager`) идут с пониженным приоритетом потока
  (`runtime/priority.py`), а `rag.evaluate` отдаёт GIL между запросами, поэтому
  HTTP-консоль и heartbeat-логи других сервисов не должны ловить таймауты.
- `manager_client` при недоступном/медленном менеджере больше не печатает
  ошибку на каждую строку: диагностика троттлится (раз в 60 с на текст ошибки,
  настраивается `MANAGER_LOG_ERROR_INTERVAL`), а отправка делает короткую паузу
  (backoff), при этом диагностика пишется в исходный stderr, а не в перехватчик
  (иначе была рекурсия). Если менеджер закрывают вместе с окном (`--desktop`),
  ошибки связи можно полностью выключить: `MANAGER_LOG_CONNECT=0` и
  `MANAGER_LOG_CONNECT_ERRORS=0` (см. `docs/11-desktop.md`).

### FastAPI перестал принимать новые подключения (Windows, WinError 64/10054)

Симптом: в `logs/manager.log` появляется `Accept failed on a socket` /
`WinError 64` или `ConnectionResetError`, после чего старые keep-alive
соединения ещё работают, но новый браузер/клиент не подключается (порт 8000
пропадает из `netstat`), хотя процесс `run.py` жив. Причина — поведение
`ProactorEventLoop`: единичная ошибка `accept` закрывает слушающий сокет.
В `run.py` для веб-процесса на Windows теперь используется
`SelectorEventLoop` (`loop="none"` + `WindowsSelectorEventLoopPolicy`), поэтому
ошибка `accept` не убивает приём соединений. После обновления кода нужно
перезапустить `run.py` (старый процесс остаётся без слушающего сокета).

### Ошибка GitHub Pages: `Get Pages site failed` / `Not Found`

- В workflow `pages.yml` для `actions/configure-pages@v5` включён
  `enablement: true` — он включает Pages (Source: GitHub Actions), если они
  ещё не были включены.
- Если токену не хватает прав, включите вручную: *Settings → Pages → Build
  and deployment → Source: GitHub Actions*, затем перезапустите workflow.
- Локально собрать и запушить сайт в `gh-pages`:
  `scripts\push_docs.bat` (или `.venv\Scripts\python.exe scripts\push_docs.py`;
  требует `requirements-docs.txt`; `--build-only` — только собрать `site/`).

### Сборка Windows exe

```bat
scripts\build_exe.bat
@rem или .venv\Scripts\python.exe scripts\build_exe.py [--skip-icons] [--no-zip]
```

Скрипт сам ставит `pyinstaller`/`pillow`/`build` при отсутствии, перегенерирует
иконки (`scripts/make_icons.py` — латинские `MC`, без tofu-глифов «??»),
собирает wheel клиента `dist/client/manager_client-*.whl`, затем
`dist/manager_services.exe` и `dist/manager_services-windows.zip`
(exe + `knowledge/` + `docs/` + wheel `manager_client` + каталоги `plugins/`,
`ai_tools/`). В CI wheel дополнительно прикладывается к GitHub Release рядом
с zip. Если exe нужен без сети — заранее установите зависимости в `.venv` и
запускайте с `--no-install`.

### Админка `/admin`: белые кнопки / синяя боковая панель

Исправлено: `web/admin_templates/sqladmin/base.html` включает тёмную тему
Tabler (`data-bs-theme="dark"`), а `layout.html` переопределяет фон боковой
панели, карточек, таблиц, полей и кнопок (`btn-light`/`btn-secondary` тёмные,
`btn-primary` синий). Если видите старые стили — обновите страницу с Ctrl+F5
или проверьте, что шаблоны попали в сборку exe (`web/admin_templates` в
`manager_services.spec`).

### «Собрать логи» завершилось с ошибкой

- проверьте `source_path` и тип логирования (`python_logging` для `logging.*` /
  `logger.*`, `sitecustomize` для `print`/`stdout`/`stderr`/`SCENARIOS`,
  `custom` — только ручной `manual.md`);
- посмотрите поле `errors` в результате задачи на `/plugins` или в блоке
  «Задачи» (например, синтаксическая ошибка в одном файле — остальные
  обрабатываются);
- полностью динамические сообщения не извлекаются намеренно и считаются в
  `skipped_dynamic` — допишите их в `manual.md`.

### Push-сервис не показывает статистику

- Проверьте, что сервис создан с `mode=push` (для него не нужны `health_url` и
  `source_path`), а в коде сервиса вызван `ManagerClient.from_env("имя").start()`.
- `GET /api/services` покажет `last_heartbeat_at` и `heartbeat`; в таблице
  процессов push-сервис появляется отдельной строкой со статистикой (CPU,
  память, PID, потоки). Если строка есть, а цифр нет — сервис не прислал
  соответствующие поля (`cpu`, `memory_mb`/`memory`, `pid`).
- Если heartbeat не приходит дольше `SERVICE_HEARTBEAT_TTL`, сервис переходит
  в `offline` и создаётся инцидент — проверьте `MANAGER_URL`, `APP_TOKEN` и
  доступность менеджера с машины сервиса.

### Тестовый инцидент не создаётся

На дашборде выберите сервис из списка (это реальные записи БД); если сервисов
нет — добавьте сервис. Старые пресеты демо-сервисов (`svc_*`) работают, только
если соответствующие сервисы есть в БД. Ошибка API показывается toast-ом с
текстом `detail`.

### Прокрутка результата плагина «прыгает» вверх

Исправлено: страница `/plugins` и страница настроек перерисовывают блок
результата только при изменении задачи (`dataset.sig`), поэтому прокрутка
сохраняется. Если всё же прыгает — обновите страницу (Ctrl+F5), чтобы
подтянулся новый шаблон.

### `GET /api/processes` отвечает медленно

Каждый вызов запускает `pm2 jlist`, если pm2 установлен; результат кэшируется
на 2 секунды. Если pm2 не нужен — он не мешает (проверка `shutil.which`).

## Где смотреть логи

- Дашборд → «Логи процесса» (stdout + stderr, автообновление 2.5 с);
- файлы в `logs/`: `<service>.out.log`, `<service>.err.log` (JSONL для
  сервисов под `sitecustomize`), `ai_worker.*`, `plugin_worker.*`,
  `llama-server.*`, `web_api.*` (если запущено через pm2);
- `logs/manager.log` (+ `manager.log.1…N`) — логи FastAPI/uvicorn и
  HTTP-запросов с ротацией (настраивается `MANAGER_LOG_MAX_BYTES` и
  `MANAGER_LOG_BACKUP_COUNT`); дублируются в консоль `run.py`;
- `logs/dumps/` — дампы потоков от `faulthandler` (интервал `DUMP_INTERVAL`);
- `data/ai_requests.jsonl` — журнал обращений к LLM.

## Наблюдаемость (Sentry, Prometheus)

- Sentry включается только при `SENTRY_DSN`; опционально `SENTRY_ENVIRONMENT`,
  `SENTRY_RELEASE`, `SENTRY_TRACES_SAMPLE_RATE`. Необработанные ошибки FastAPI и
  ошибки фоновых задач/воркера отправляются через `capture_exception`.
- Prometheus-метрики доступны на `/metrics`; конфиг для скрейпа —
  `observability/prometheus.yml`, правила алертов — `observability/alerts.yml`.
  Бинарь Prometheus ставится в `tools/prometheus/` скриптом
  `scripts/install_tools.py` (или `scripts\install_tools.bat`): он скачивает
  `llama.cpp.zip`/`prometheus.zip` из отдельного GitHub Release `tools-v1`
  (бинарники не входят в git); запускать его можно вручную с этим конфигом
  (порт 9090, TSDB — `data/prometheus/`). Обновить архивы в `tools-v1`:
  `scripts\publish_tools.bat --package`.

## Тесты

```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

Тесты (`tests/`) используют временную БД/каталоги и `APP_ENV=test` (только в
этом режиме разрешён `Host: testserver`); проверяют валидацию имён/путей,
Host/Origin/токен, защищённые настройки, очередь с fencing/lease/retry,
бюджет контекста, санитизацию заметок инцидентов и circuit breaker.

## Безопасность и ограничения

- Приложение слушает `127.0.0.1`; при необходимости доступа извне включите
  `APP_TOKEN` (Bearer/Basic/X-API-Token/форма `/login`) и не публикуйте порт
  без reverse-proxy/защиты.
- `.env` содержит ключи API — не коммитить (файл в `.gitignore`); в
  `GET /api/settings` секрет не возвращается.
- Путь `source_path` и команда запуска — доверенные данные локального
  администратора; веб-консоль исполняет указанную команду как процесс.
- ИИ по умолчанию только рекомендует: `restart_service` отключён
  (`ALLOW_RESTART=0`); включение даёт агенту право выполнять `pm2 restart`.
- Runtime-логи managed-сервисов собираются, если сервис запущен через консоль
  (тогда внедряется `sitecustomize`); push-сервисы присылают логи по HTTP, а
  внешние лог-файлы автоматически не подключаются.
- Демо-сервисы `services/*` и `ecosystem.config.js` — опциональный слой для
  pm2; основной функционал работает через `run.py` и веб-консоль.
