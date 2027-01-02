# Быстрый старт

## 1. Окружение

Проект рассчитан на Python 3.9+ (Windows/Linux/macOS). Быстрый способ создать
`.venv`, установить зависимости и (опционально) Node.js/pm2:

```bat
scripts\setup_env.bat
@rem с dev-зависимостями (pytest) и портативным Node.js в tools/node:
scripts\setup_env.bat --dev --with-node
@rem legacy pm2 (необязательно, основной запуск — run.py):
scripts\setup_env.bat --with-pm2
```

Или напрямую через Python (Windows/Linux/macOS):

```powershell
python scripts\setup_env.py --dev --with-node
```

Скрипт использует `uv`, если он есть, иначе `python -m venv` + `pip`; Node.js
ставится портативно в `tools/node` (если `node` нет в PATH), pm2 — опционален.
Сторонние бинарники (`tools/llama.cpp`, `tools/prometheus`) не хранятся в git:
их ставит `scripts\install_tools.bat` из GitHub Release `tools-v1`.
Без скрипта вручную:

```powershell
uv venv .venv --python C:\Python39x64\python.exe
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

Без `uv` можно использовать обычный venv и pip:

```powershell
C:\Python39x64\python.exe -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Тяжёлые зависимости — `torch` (CPU), `sentence-transformers`, `faiss-cpu`,
`rank-bm25`; они нужны для локальных эмбеддингов и реранкера RAG. Видеокарта
не требуется — по умолчанию `RAG_DEVICE=cpu`. Модели `intfloat/multilingual-e5-small`
и `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` скачиваются один раз при первом
сборе индекса/поиске и кэшируются в `~/.cache/huggingface`.

## 2. Запуск

```powershell
.venv\Scripts\python.exe run.py
```

Опции: `--host 127.0.0.1`, `--port 8000`, `--log-level info`, `--color`
(цветные логи uvicorn; по умолчанию выключены), `--desktop` (нативное окно на
`pywebview`) и `--desktop-debug` (окно с DevTools).

Открой в браузере: <http://127.0.0.1:8000/>. Или запусти в нативном окне:

```powershell
.venv\Scripts\python.exe run.py --desktop
```

Собранный `manager_services.exe` без аргументов также открывает окно
(подробности, горячие клавиши и поведение при закрытии — в
[11-desktop.md](11-desktop.md)).

При старте приложение:
- создаёт/обновляет схему SQLite (`data/app.db`);
- запускает `ai_worker` (если `AUTOSTART_WORKER=1`);
- при `LLM_PROVIDER=local` — запускает `llama-server` (если `AUTOSTART_LLM=1`
  и заданы существующие пути к бинарю/модели);
- запускает сервисы с включённым `autostart`.

## 3. LLM: внешняя или локальная

По умолчанию используется внешняя модель OpenCode Go:

- Base URL: `https://opencode.ai/inference/openai/v1`
- Модель: `opencode-go/deepseek-v4.1-flash`
- Ключ: `LLM_EXTERNAL_API_KEY` из `.env`, иначе `~/.opencode-token`.

Проверить: `/plugins` → **«Проверить доступность LLM»** (плагин `llm_check`)
или `/ready` (поле `llm`).

Сменить провайдера/модель/ключ можно:
- на странице `/settings`;
- кнопкой **«Переключить на локальную/внешнюю»** в шапке дашборда.

Для локального `llama-server` в `/settings` задаются пути `LLAMA_SERVER_BIN`,
`LLAMA_MODEL_PATH`, порт и параметры; запуск/остановка — в таблице процессов
дашборда (`llama_server`).

## 4. Первый сценарий: добавить сервис и проверить его

### 4.1. Добавить сервис

На дашборде в разделе **«Сервисы и база знаний»** нажми **«+ Добавить сервис»**.
Сначала выбери **режим сервиса** — от него зависит набор полей:

| Поле | Режим | Пример | Пояснение |
|---|---|---|---|
| Имя сервиса | все | `sAuth` | Уникальное имя; используется в UI, логах, `knowledge/<service>/` |
| Режим сервиса | все | `managed` | `managed` — процесс запускает консоль; `external` — health-check URL; `push` — сервис сам шлёт heartbeat/логи |
| Путь к исходникам | `managed` | `C:\services\service-A` | Строка; файл `.py` или каталог |
| Тип логирования | `managed` | `python_logging` | Как парсить исходники (см. [04-services-and-logs.md](04-services-and-logs.md)) |
| Команда запуска | `managed` | пусто | Необязательно; если пусто — `python main.py` (или `app.py`/`__main__.py`/`run.py`) из каталога |
| Автозапуск | `managed` | выкл | Запускать вместе с веб-приложением |
| Health URL | `external` | `http://127.0.0.1:8101/health` | Консоль периодически опрашивает URL; путь к исходникам не нужен |

Для **`push`** никаких дополнительных полей нет: сервис ставит пакет
`manager-client` (wheel из GitHub Releases / `client/`) и вызывает
`ManagerClient.from_env("sAuth").start()` — шлёт heartbeat/логи в менеджер. Подробное описание всех трёх режимов, настроек и
примеров — в [04-services-and-logs.md](04-services-and-logs.md#режимы-сервисов).

После сохранения сервис появляется в таблице «Процессы» (managed — как процесс
консоли, external/push — как наблюдаемая строка со статусом и статистикой) и в
таблице «Сервисы».

### 4.2. Запустить процесс managed-сервиса (если нужно)

В таблице «Процессы» или в строке сервиса нажми **▶ Запустить**:

- для каталога с `main.py` запустится `python main.py` в этом каталоге;
- если у сервиса своё окружение с зависимостями — укажи явную команду
  в поле «Команда запуска» при редактировании (✎), например
  `C:\Python39\python.exe main.py`;
- у процесса будут `PYTHONPATH=supervisor` (внедряется `sitecustomize`),
  `SERVICE_NAME=<имя>`, `PROJECT_ROOT=<корень проекта>`;
- stdout/stderr пишутся в `logs/<service>.out.log` и `logs/<service>.err.log`
  в JSONL-формате;
- клик по строке процесса открывает живой хвост логов.

Кнопки: `▶` — запустить, `■` — остановить, `↻` — перезапустить.
Если процесс не запустился, под именем в таблице процессов будет текст ошибки.

### 4.3. Собрать логи из кода

В строке сервиса нажми **«Собрать логи»** (или `/plugins` → «Собрать логи из
кода сервиса»). Это фоновый AST-разбор исходников:

- `python_logging` — вызовы `logging.*`, `logger.*`, `self.logger.*`,
  `self._logger.*`, `logging.exception`; литералы, f-строки, `%`, `.format`,
  конкатенация; все уровни;
- полностью динамические сообщения (`logging.info(tbl_name)`) пропускаются
  и учитываются в счётчике `skipped_dynamic`;
- результат:
  - `knowledge/<service>/<service>_logs.md` — автосгенерированные шаблоны
    (перезаписывается при каждом сборе);
  - `knowledge/<service>/manual.md` — ручной файл (создаётся один раз и не
    перезаписывается): сюда дописывают смысл ошибок и логи, которые не
    извлекаются из кода.

Прогресс виден в блоке «Задачи» на дашборде и на `/plugins`. Повторный запуск
того же сбора, пока первый выполняется, вернёт 409 (защита от дублей).

### 4.4. Переиндексировать RAG

Нажми **«Переиндексировать RAG»** на дашборде или `/plugins`. Задача:

1. читает все `*.md` из `knowledge/` рекурсивно (включая `<service>/`);
2. режет на чанки (~400 символов, перекрытие 80);
3. считает эмбеддинги локальной моделью e5-small;
4. сохраняет `data/index/chunks.jsonl` и `data/index/vectors.npy`;
5. сбрасывает кэш RAG и перезапускает AI Worker
   (managed-процесс или `pm2 restart ai_worker`).

Проверка: `/plugins` → **«Поиск по RAG-индексу»**, например запрос
`Cannot connect to DB` — в результатах должен быть `id` вида
`sAuth/sAuth_logs.md#main-py`.

### 4.5. Создать тестовый инцидент

На дашборде в разделе **«Инциденты»**:

1. выбери сервис из списка (например, `sAuth`);
2. выбери подсказку — сводка заполнится автоматически из шаблонов логов
   сервиса (или впиши свою);
3. нажми **«Создать (в очередь)»**.

Инцидент получит `status=pending`. AI Worker (должен быть `online` в таблице
процессов) заберёт его, выполнит агентный цикл и запишет отчёт; страница
`/incidents/{id}` покажет `ROOT CAUSE` и `RECOMMENDATION`.

Если worker в статусе `stopped` — нажми `▶` в таблице процессов или перезапусти
`run.py` (при `AUTOSTART_WORKER=1` он поднимется сам).

## 5. Где что смотреть

- `/` — дашборд: процессы, логи, сервисы, задачи, инциденты;
- `/plugins` — переиндексация, поиск, оценка, сбор логов, проверка LLM;
- `/settings` — LLM и RAG-настройки, список моделей, API-ключ;
- `/tools` — каталог инструментов агента;
- `/reports` — агрегаты по сервисам из БД (без ИИ);
- `/admin` — SQLAdmin (CRUD по таблицам);
- `/docs` — Swagger по REST API;
- `/health`, `/ready`, `/stats`, `/metrics` — мониторинг.

## 6. Сборка exe и документации

```bat
@rem Windows exe + zip (dist/manager_services.exe, dist/manager_services-windows.zip)
@rem + wheel клиента (dist/client/manager_client-*.whl)
scripts\build_exe.bat
@rem или: .venv\Scripts\python.exe scripts\build_exe.py

@rem только wheel push-клиента manager-client:
scripts\build_client.bat

@rem MkDocs: собрать и опубликовать на GitHub Pages (gh-pages)
scripts\push_docs.bat
@rem только собрать в site/:
scripts\push_docs.bat --build-only
```

Скрипт сборки exe сам доустановит `pyinstaller`/`pillow`/`build` при
необходимости, перегенерирует иконки (`scripts/make_icons.py`, буквы `MC` —
без проблем со шрифтами), соберёт wheel `dist/client/manager_client-*.whl` и
onefile по `manager_services.spec`, положит рядом с exe `knowledge/`, `docs/`,
wheel `manager_client` и каталоги `plugins/`, `ai_tools/`. Запуск
`manager_services.exe` без аргументов открывает окно (`--desktop`), а CLI и
установка службы передают аргументы явно. В CI
(`build-exe.yml`) exe и wheel клиента собираются вместе и публикуются в
GitHub Release; сайт документации — `pages.yml`.
