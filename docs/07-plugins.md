# Плагины

Каталог `plugins/` — расширяемый функционал веб-консоли. Каждый модуль
`plugins/*.py` с классом-наследником `Plugin` подхватывается автоматически при
старте/первом обращении и появляется на `/plugins` и в REST API. Основные
скрипты из `scripts/` перенесены сюда (RAG-индекс, поиск, оценка).

## Инструкция и пример рядом с exe

В каталоге `plugins/` (и рядом с `manager_services.exe`, и в исходниках)
лежат:
- `README.md` — краткая инструкция для пользователя: как написать плагин,
  параметры, прогресс, режимы `thread`/`process`, ограничения и безопасность;
- `_example_plugin.py` — маленький рабочий пример (файлы с `_` в начале имени
  не загружаются автоматически: скопируйте его в `my_plugin.py` и
  перезапустите менеджер).

## Как устроено

`plugins/base.py`:

- `PluginParam(name, label, type, default, required, help, options)` — описание
  параметра формы. Типы: `str`, `text`, `int`, `float`, `bool`, `select`.
  Для `select` — `options: [{"value": ..., "label": ...}]`.
- `PluginContext(root, knowledge_dir, data_dir, invalidate_rag, restart_worker)` —
  что доступно плагину. Методы `restart_ai_worker()` и `invalidate_rag_cache()`
  вызывают переданные веб-слоем колбэки.
- `Plugin` (ABC):
  - атрибуты `name`, `title`, `description`, `category`, `params`;
  - `execution` — где выполнять плагин: `thread` (по умолчанию, поток
    веб-процесса), `process` (постоянный `plugin_worker`, CPU-тяжёлые задачи),
    `service` (зарезервировано под долгоживущий managed-процесс; через `/run`
    не запускается — 400);
  - `invalidate_rag_after` / `restart_worker_after` — для `execution="process"`:
    после успеха менеджер сам сбросит кэш RAG в веб-процессе и перезапустит
    AI Worker (колбэки `ctx` в отдельном процессе недоступны);
  - `lock_key_for(params)` — ключ блокировки (по умолчанию имя плагина;
    `collect_logs` переопределяет на `collect_logs:<service>`);
  - `coerce_params(raw)` — проверка обязательных полей и приведение типов
    (`int`/`float`/`bool`/`select`), ошибки → `ValueError`;
  - `metadata()` — описание для UI;
  - `run(ctx, params, progress) -> Any` — выполнение; `progress(percent, message)`
    обновляет прогресс 0–100.

`plugins/__init__.py`: `discover_plugins()` обходит модули пакета
(`pkgutil.iter_modules`), пропускает `_*` и `base`, импортирует и собирает
классы-наследники `Plugin`, у которых задан `name` и `__module__` совпадает с
модулем. Реестр — `_REGISTRY`; функции `list_plugins()`,
`get_plugin_class(name)`, `get_plugin(name)`, `plugin_names()`.

## Запуск и задачи

- `GET /api/plugins` — метаданные всех плагинов.
- `POST /api/plugins/{name}/run` с телом `{"params": {...}}` → 202 и снимок
  задачи `{id, kind, title, lock_key, status, progress, message, ...}`.
- Если по тому же `lock_key` уже выполняется задача → 409 с
  `detail: {"message": ..., "job": <активная задача>}`.
- Ошибка валидации параметров → 400; неизвестный плагин → 404.
- `GET /api/jobs?limit=30`, `GET /api/jobs/{job_id}` — история и статус задач.

`application/jobs.py::JobManager` (реэкспорт в `web/jobs.py`):
- выполняет `func(progress)` в отдельном потоке с пониженным приоритетом
  (`runtime/priority.py`), чтобы не блокировать HTTP-цикл консоли;
- статусы `queued` → `running` → `done` / `error`;
- хранит последние 100 задач в памяти процесса (после перезапуска веба история
  задач пуста, результаты плагинов не персистентны — это нормально);
- ошибки задач перехватываются, пишутся в `error` и отправляются в Sentry
  (`capture_exception`), сервер не падает;
- прогресс и сообщения обновляются под замком.

### Отдельный процесс для тяжёлых плагинов (`plugin_worker`)

Плагины с `execution = "process"` (встроенные `rag_index`, `rag_search`,
`rag_eval`) **не выполняются в процессе FastAPI**. Веб-слой отправляет задачу
постоянному процессу `plugin_worker` (`python -m application.plugin_worker`,
managed-процесс супервизора, локальный HTTP `127.0.0.1:8765`) и транслирует
его прогресс/результат в `JobManager`.

- Процесс виден в таблице процессов как `plugin_worker` (логи
  `logs/plugin_worker.out.log/.err.log`). При `AUTOSTART_WORKER=1` он
  запускается вместе с вебом (как `ai_worker`); если остановлен вручную или
  автозапуск выключен — поднимается лениво при первом тяжёлом плагине.
  Кнопки start/stop/restart в таблице процессов — ручное управление
  (перезапуск зависшего воркера или освобождение памяти).
- Модели RAG загружаются в воркере один раз и переиспользуются между
  запусками; падение/зависание воркера не роняет веб-консоль (job получает
  `error`, воркер можно перезапустить из UI).
- Число CPU-потоков моделей ограничивается `RAG_CPU_THREADS` (по умолчанию 2;
  0 — авто), чтобы не занимать все ядра и оставлять CPU FastAPI.
- Параметры и результат process-плагина должны быть JSON-сериализуемыми;
  `ctx.restart_ai_worker()`/`invalidate_rag_cache()` внутри воркера не
  работают — используйте флаги `restart_worker_after`/`invalidate_rag_after`.
- Если пользовательский плагин тоже тяжёлый (CPU/модели), задайте ему
  `execution = "process"`; лёгкие плагины можно оставить `thread`.

## Встроенные плагины

### `collect_logs` — «Собрать логи из кода сервиса»

Параметры:
- `service_name` (str, обязателен) — имя сервиса (папка `knowledge/<service>/`);
- `source_path` (str, обязателен) — файл или каталог исходников;
- `logging_type` (select, обязателен) — `python_logging`, `sitecustomize`,
  `custom`.

Вызывает `logscan.collect_service_logs`: AST-разбор, запись
`knowledge/<service>/<service>_logs.md` и создание `manual.md` при отсутствии.
Возвращает статистику (см. пример в [04-services-and-logs.md](04-services-and-logs.md)).
Кнопка «Собрать логи» у сервиса на дашборде запускает этот же плагин через
`POST /api/services/{id}/collect-logs` с параметрами из БД.

### `rag_index` — «Переиндексировать RAG»

Без параметров:
1. `RagConfig()` → `RagPipeline(config).build(progress)` (прогресс 2–88 %);
2. `rag.cache.invalidate_cache()`;
3. `ctx.restart_ai_worker()` — перезапуск AI Worker (managed или pm2);
4. `progress(100, ...)`.

Результат: `chunks`, `index_dir`, `knowledge_dir`, `embed_model`,
`rerank_model`, `restart_worker`, `duration_s`.

### `rag_search` — «Поиск по RAG-индексу»

Параметры: `query` (str, обязателен), `top_k` (int, 3, ограничение 1–10),
`rerank` (bool, true). Использует `rag.cache.get_pipeline(RagConfig())` и
`pipeline.search`. Результат:

```json
{
  "query": "...",
  "rerank": true,
  "top_k": 3,
  "results": [
    {"rank": 1, "id": "...", "source": "...", "section": "...",
     "score": 0.123, "stage": "rerank", "text": "..."}
  ]
}
```

### `rag_eval` — «Оценка на golden set»

Параметр: `use_rerank` (bool, true). Загружает `data/golden_set.json`, заранее
прогревает модель эмбеддингов/реранкера (из локального кэша HF) и считает
`evaluate` без реранкинга и (опционально) с реранкингом; между запросами
отдаёт GIL. Возвращает:

```json
{
  "golden_set": "...\\data\\golden_set.json",
  "n": 22,
  "without_rerank": {"n": 22, "hit@1": 0.86, "hit@3": 1.0, "hit@5": 1.0,
                     "mrr": 0.92, "misses": [...]},
  "with_rerank": {"n": 22, "hit@1": 0.95, "hit@3": 1.0, "hit@5": 1.0,
                  "mrr": 0.98, "misses": [...]}
}
```

### `llm_check` — «Проверить доступность LLM»

Без параметров; возвращает `provider`, `base_url`, `model`, `api_key_set`,
`available` (результат `probe_llm(config, timeout=5, force=True)`).

## Как написать свой плагин

Создай файл `plugins/my_plugin.py`:

```python
"""Плагин: пример."""

from __future__ import annotations

from typing import Any, Dict

from plugins.base import Plugin, PluginContext, PluginParam


class MyPlugin(Plugin):
    name = "my_plugin"
    title = "Мой плагин"
    description = "Что делает плагин."
    category = "general"
    params = [
        PluginParam(name="text", label="Текст", type="str", required=True,
                    help="Например, имя сервиса"),
        PluginParam(name="count", label="Сколько", type="int", default=3),
        PluginParam(name="flag", label="Флаг", type="bool", default=True),
    ]

    def run(self, ctx: PluginContext, params: Dict[str, Any], progress) -> Any:
        progress(10.0, "Начинаю…")
        # ... полезная работа; тяжёлую лучше делать здесь, в фоновом потоке
        progress(100.0, "Готово")
        return {"echo": params["text"], "count": params["count"], "flag": params["flag"]}
```

После перезапуска `run.py` плагин появится на `/plugins`; можно запустить:

```powershell
curl.exe -X POST http://127.0.0.1:8000/api/plugins/my_plugin/run ^
  -H "Content-Type: application/json" ^
  -d "{\"params\": {\"text\": \"hello\", \"count\": 2, \"flag\": true}}"
```

Правила:
- не импортировать тяжёлые модули на уровне модуля (torch/sentence-transformers
  — только внутри `run`), иначе импорт плагинов при старте веба замедлится;
- использовать `progress` для отображения хода выполнения;
- возвращать JSON-сериализуемый результат;
- если плагин работает с конкретным объектом (сервисом и т.п.) — переопредели
  `lock_key_for(params)`, чтобы параллельные запуски одного объекта
  блокировались, а разные объекты могли выполняться одновременно;
- при ошибке просто брось исключение — задача станет `error`, текст попадёт
  в UI и Sentry.
