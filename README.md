# manager_services

Скриншот интерфейса (дашборд: процессы, логи, сервисы и инциденты):

![Интерфейс manager_services — дашборд сервисов](assets/services.png)

Локальный «менеджер сервисов»: единая веб-консоль на FastAPI для наблюдения за
сервисами, сбора их логов и разбора инцидентов с помощью RAG и LLM-агента.

- **Три режима сервисов**: `managed` (процесс запускает консоль), `external`
  (health-check по URL) и `push` (сервис сам шлёт heartbeat/логи через
  пакет `manager-client`). Подробнее — [docs/04-services-and-logs.md](docs/04-services-and-logs.md).
- **Сбор логов без правки кода**: `supervisor/sitecustomize.py` через
  `PYTHONPATH` превращает plain-text stdout/stderr в JSONL; для сервисов в
  режимах `external`/`push` логи принимаются по HTTP (`/api/services/<name>/logs`).
- **RAG-конвейер**: чанкинг `knowledge/` → эмбеддинги e5 → гибридный поиск
  (BM25 + вектор, RRF) → реранкинг cross-encoder'ом → оценка на golden set.
  Эмбеддинги и реранкер работают локально на CPU.
- **AI Worker**: очередь инцидентов в SQLite (claim/lease/fencing), агентный
  цикл с инструментами (логи, RAG, статус, история перезапусков, перезапуск),
  отчёты в `ai_analyses`.
- **LLM**: внешняя OpenCode Go, DeepSeek API или локальный `llama-server`
  (OpenAI-совместимый API); переключатель и параметры — на `/settings`.
- **Веб-консоль**: дашборд в стиле монитора процессов, логи, CRUD сервисов,
  плагины, фоновые задачи с прогрессом, настройки, каталог инструментов,
  отчёты, SQLAdmin, `/health`, `/ready`, `/metrics`, `/stats`.
- **Оконный (desktop) режим**: `run.py --desktop` (и собранный exe без
  аргументов) открывает консоль в нативном окне на `pywebview` (WebView2 /
  WKWebView / WebKitGTK): меню, горячие клавиши, внешние ссылки в браузере,
  сохранение геометрии, один экземпляр. Если менеджер уже запущен службой ОС,
  окно подключается к нему и не останавливает его при закрытии; собственный
  сервер окна при закрытии останавливается. Push-сервисы продолжают работать
  (их `manager_client` умеет не спамить ошибками связи).
- **Наблюдаемость и эксплуатация**: Sentry (по `SENTRY_DSN`), Prometheus,
  Telegram-уведомления, авто-инциденты (падение процесса, неудачный
  health-check, отсутствие heartbeat, ошибки в логах), аудит действий,
  защита Host/Origin/токеном, Docker и сборка Windows exe (PyInstaller).

---

## Документация

Подробное описание — в каталоге [`docs/`](docs/README.md) (также доступно в
самом приложении: `/documentation`):

- [Архитектура и поток данных](docs/01-architecture.md)
- [Быстрый старт](docs/02-quickstart.md)
- [Веб-консоль](docs/03-web-console.md)
- [Сервисы, режимы, логи и сбор шаблонов](docs/04-services-and-logs.md)
- [RAG-конвейер](docs/05-rag.md)
- [AI Worker, агент и LLM](docs/06-ai-worker-and-llm.md)
- [Плагины](docs/07-plugins.md)
- [Настройки и `.env`](docs/08-settings.md)
- [Справочник REST API](docs/09-api-reference.md)
- [Эксплуатация и диагностика](docs/10-operations-and-troubleshooting.md)
- [Оконный (desktop) режим](docs/11-desktop.md)

Сайт документации: MkDocs (`mkdocs.yml`, тема Material). Сборка и публикация
на GitHub Pages — `scripts\push_docs.bat` (или `scripts\push_docs.py`):

```bat
scripts\push_docs.bat                # собрать и запушить gh-pages
scripts\push_docs.bat --build-only   # только собрать site/
```

В CI (`.github/workflows/pages.yml`) сайт собирается и деплоится через
GitHub Actions; если Pages ещё не включены, workflow включает их
(`configure-pages` с `enablement: true`). Альтернативно в настройках
репозитория: *Settings → Pages → Build and deployment → Source: GitHub Actions*.

---

## Быстрый старт

```bat
@rem зависимости (один раз)
scripts\setup_env.bat
@rem или с dev-зависимостями:
scripts\setup_env.bat --dev
@rem или вручную:
python scripts\setup_env.py --dev
.venv\Scripts\python.exe -m pip install -r requirements.txt

# запуск: http://127.0.0.1:8000/
.venv\Scripts\python.exe run.py
# или в нативном окне (pywebview)
.venv\Scripts\python.exe run.py --desktop
```

При старте создаётся/обновляется SQLite-БД (`data/app.db`), поднимаются
AI Worker (`AUTOSTART_WORKER=1`), локальная LLM при `LLM_PROVIDER=local`
(`AUTOSTART_LLM=1`) и сервисы с `autostart=True`. Основные настройки лежат в
`.env` и редактируются на странице `/settings`. По умолчанию приложение
слушает только `127.0.0.1`; для доступа извне задайте `APP_TOKEN` и
`--host`.

### Сборка Windows exe

```bat
scripts\build_exe.bat
@rem или:
.venv\Scripts\python.exe scripts\build_exe.py
```

Скрипт при необходимости доустановит `pyinstaller`/`pillow`/`build`,
перегенерирует иконки, соберёт wheel push-клиента
`dist/client/manager_client-*.whl`, `dist/manager_services.exe` по
`manager_services.spec` и упакует `dist/manager_services-windows.zip` (exe +
`knowledge/` + `docs/` + wheel `manager_client` + каталоги `plugins/`,
`ai_tools/`). Рядом с exe создаются рабочие каталоги `data/`, `logs/`, `.env`.
Запуск `manager_services.exe` без аргументов открывает веб-консоль в нативном
окне (`--desktop`), а CLI/установка службы работают с явными аргументами
(`service ...`, `--host/--port`).
В CI wheel клиента дополнительно прикладывается к GitHub Release рядом с zip.

Push-клиент для внешних сервисов — отдельный пакет `manager-client` (`client/`):
`scripts\build_client.bat` собирает wheel, установка — `pip install
manager_client-*.whl` в venv сервиса. Подробнее — `docs/04-services-and-logs.md`.

### Установка менеджера как службы ОС

Менеджер можно установить службой Windows (через WinSW) или systemd-службой
Linux — автозапуск без консоли, управление через `run.py service <install|
uninstall|start|stop|restart|status>`:

```bat
scripts\install_service.bat          @rem Windows, из терминала администратора
scripts\uninstall_service.bat
```

```bash
bash scripts/install_service.sh      @rem Linux, сам вызовет sudo
bash scripts/uninstall_service.sh
```

По умолчанию служба работает от текущей учётной записи пользователя (на
Windows — с запросом пароля, на Linux — `SUDO_USER`/текущий пользователь);
`--account LocalSystem` / `--user USER` и другие опции — в
`docs/10-operations-and-troubleshooting.md`.

---

## Режимы сервисов

| Режим | Как наблюдается | Что заполнять в форме | Что происходит при проблеме |
|---|---|---|---|
| `managed` | Консоль запускает процесс из `source_path`/`start_command`; stdout/stderr → `logs/<name>.out.log`/`.err.log` (JSONL через `sitecustomize`) | Путь к исходникам, тип логирования, команда запуска (опц.), автозапуск | Падение/ошибка → статус `errored`, auto-инцидент, Telegram |
| `external` | Консоль периодически делает GET по `health_url`; процесс не запускает | Только `health_url` | После `SERVICE_HEALTH_FAILURES` неудач → `offline`, инцидент, Telegram |
| `push` | Сервис сам вызывает `POST /api/heartbeat` (или `/api/services/<name>/heartbeat`) и `POST /api/services/<name>/logs` (по умолчанию только ERROR/CRITICAL) | Ничего, кроме имени (URL/путь не нужны) | Нет heartbeat дольше `SERVICE_HEARTBEAT_TTL` → `offline`, инцидент, Telegram |

Для `push` подключите пакет `manager-client` (только stdlib, wheel в GitHub
Releases и в архиве дистрибутива; исходники — `client/`):

```bat
pip install manager_client-*.whl
```

```python
from manager_client import auto_install

client = auto_install("sAuth")  # MANAGER_URL / APP_TOKEN / SERVICE_NAME;
                                  # heartbeat + stderr/logging (по умолчанию только ERROR/CRITICAL)
```

`auto_install` идемпотентен, не запускается в тестах и отключается через
`MANAGER_CLIENT_DISABLED=1`; безусловный вариант — `install("sAuth")` или
`ManagerClient.from_env("sAuth"); client.start()`.

### Структура репозитория

```
run.py                  # единая точка запуска: FastAPI + автозапуск процессов
client/                 # пакет manager-client: клиент push-сервисов (heartbeat + логи)
app_paths.py            # APP_DIR / RESOURCE_DIR (исходники vs PyInstaller)
app_config.py           # совместимый фасад настроек над settings/
settings/               # схема настроек (schema.py), .env/окружение (store.py, env.py)
application/            # прикладной слой: сервисы, инциденты, очередь, воркер, плагины, jobs
domain/                 # доменные ошибки
db/                     # SQLAlchemy 2.0 async + SQLite WAL, модели и репозитории
web/                    # FastAPI: factory, container, routers, Jinja2, SQLAdmin, static
desktop/                # оконный режим: pywebview, встроенный uvicorn, single-instance, состояние окна
ai/                     # AI Worker, агентный цикл, инструменты, LLM-слой (llm/)
rag/                    # RAG: chunking, embeddings, BM25, FAISS/vector, RRF, reranker, evaluate
logscan/                # AST-сбор шаблонов логов: python_logging, sitecustomize, custom
plugins/                # автоподключаемые плагины (rag_index, rag_search, rag_eval, collect_logs, llm_check)
runtime/                # управление процессами: supervisor, backends (managed/pm2), lifecycle, priority
supervisor/             # sitecustomize.py — JSONL-логи для managed-процессов
services/               # 5 демо-сервисов (svc_auth … svc_reports)
knowledge/              # корпус знаний RAG: общие md и каталоги <service>/
data/                   # golden_set.json; app.db/index/ai_requests.jsonl — артефакты
logs/                   # рантайм-логи процессов, ротируемый manager.log и дампы потоков
docs/                   # документация (также доступна на /documentation)
alembic/                # миграции схемы БД
scripts/                # setup_env, install_tools, make_icons, build_exe, push_docs
tests/                  # pytest + fake_services/ (healthy/warning/crash/push)
assets/                 # icon.ico / icon.png; web/static/favicon.*
Dockerfile, docker-compose.yml
ecosystem.config.js     # опциональная конфигурация pm2 (legacy; основной запуск — run.py)
manager_services.spec   # PyInstaller onefile (иконка, шаблоны, статика, supervisor)
mkdocs.yml              # сайт документации (GitHub Pages)
.github/workflows/      # ci.yml, build-exe.yml, pages.yml
```

---

## Возможности подробнее

### Процессы и логи

- Консоль управляет процессами `ai_worker`, `plugin_worker`, `llama_server` и managed-сервисами
  (`▶`/`■`/`↻`), объединяет их в таблице с pm2-процессами (если pm2
  используется), показывает статус, CPU/память, рестарты, uptime, PID и
  живой хвост stdout/stderr по клику.
- Для `push`-сервисов в таблице процессов видны присланные heartbeat-статистика
  (CPU, память, PID, потоки, время последнего heartbeat), для `external` —
  статус health-check и URL.
- Сервисы в режиме `managed` получают `PYTHONPATH=supervisor`, `SERVICE_NAME`,
  `PROJECT_ROOT`; логи открываются в append и структурируются в JSONL.
- Кнопка **«Собрать логи»** запускает фоновый AST-разбор исходников в
  `knowledge/<service>/<service>_logs.md` (и создаёт `manual.md`).

### RAG

```
knowledge/*.md → чанкинг (~400 символов, перекрытие 80)
→ эмбеддинги intfloat/multilingual-e5-small (query:/passage:)
→ гибридный поиск: BM25 + FAISS/вектор → RRF
→ реранкинг cross-encoder (mmarco-mMiniLMv2) → top-k
→ оценка на data/golden_set.json (hit@1/3/5, MRR)
```

Модели загружаются из локального кэша HF (`local_files_only`), поэтому
повторные запуски и оценка не зависят от сети; при отсутствии модели она
скачивается при первом обращении. Тяжёлые фоновые задачи (индексация, оценка,
сбор логов) выполняются с пониженным приоритетом потока, чтобы веб-консоль и
heartbeat-запросы сервисов оставались отзывчивыми.

### AI Worker, агент и LLM

- Очередь — таблица `incidents` в SQLite (`pending → analyzing → done/failed`)
  с lease/claim/fencing и retry/backoff; отдельный процесс `ai_worker`
  (`python -m ai.worker --loop`).
- Агентный цикл с предохранителем `max_steps`; инструменты — классы
  `AgentTool` (каталог на `/tools`): статус сервиса, последние логи, история
  перезапусков, поиск по базе знаний, `restart_service` (по умолчанию выключен).
- LLM-провайдеры: OpenCode Go (`external`), DeepSeek API (`deepseek`),
  локальный `llama-server` (`local`). Клиент: AsyncOpenAI, ретраи, circuit
  breaker, журнал запросов `data/ai_requests.jsonl` с редакцией ключей.

### Наблюдаемость и эксплуатация

- `/health` — liveness; `/ready` — БД и доступность LLM; `/stats` — HTTP и
  бизнес-агрегаты; `/metrics` — формат Prometheus.
- Sentry включается при `SENTRY_DSN`; Prometheus-конфиг —
  `observability/prometheus.yml`, правила — `observability/alerts.yml`.
- Telegram-уведомления (`TELEGRAM_ENABLED`, токен/чат в `/settings`).
- Авто-инциденты: падение managed-процесса, неудачный health-check, отсутствие
  heartbeat, серия ERROR/CRITICAL в `logs/<service>.err.log`.
- Безопасность: проверка `Host`/`Origin`, опциональный `APP_TOKEN` (форма
  `/login`, Bearer, Basic, `X-API-Token`), аудит в `data/audit.jsonl`,
  запрет запуска на не-loopback без токена.

---

## Тесты

```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```
