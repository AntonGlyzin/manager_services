# AI Worker, агент и LLM

## Очередь инцидентов

Отдельного брокера (Redis) нет: очередь — таблица `incidents` в SQLite.
Поля: `id`, `service_id`, `summary`, `status`, `created_at`, `resolved_at`.
Статусы: `pending` → `analyzing` → `done` / `failed`.

- Инцидент создаётся на дашборде (выбор сервиса + подсказка/своя сводка)
  или через `POST /api/incidents`.
- AI Worker — отдельный процесс (`python -m ai.worker --loop`), опрашивает
  очередь каждые `LLM_POLL_INTERVAL` секунд (по умолчанию 2), забирает
  самый ранний готовый `pending`.
- **Атомарный claim**: `UPDATE incidents SET status='analyzing', claimed_by=?,
  claimed_at=?, attempts=attempts+1 WHERE id=? AND status='pending'`; если
  `rowcount != 1`, инцидент забрал другой воркер (`next_retry_at` учитывается
  при выборе: `NULL` или `<= now`).
- **Lease/heartbeat**: пока агент работает, фоновая задача продлевает
  `claimed_at` каждые `LLM_LEASE_SECONDS/3`. На старте воркера (и периодически
  в `--loop`) зависшие `analyzing` с истёкшим lease возвращаются в `pending`
  (или помечаются `failed`, если `attempts >= LLM_MAX_ATTEMPTS`).
- **Retry**: при временной ошибке LLM/невалидном отчёте создаётся
  `AiAnalysis(ai_status="failed", error=..., steps=...)`; инцидент уходит в
  `pending` с `next_retry_at = now + LLM_RETRY_BACKOFF·2^(attempts-1)`, пока
  `attempts < LLM_MAX_ATTEMPTS`, иначе — `failed` (dead-letter). Ошибки
  400/401/403 (`LlmClientError`) не ретраятся в рамках одного запуска.
  `finished=False`, пустой отчёт или отсутствие `ROOT CAUSE` — это `failed`,
  а не `done`.
- **Автовосстановление после сбоя LLM**: failed-инциденты с `last_error`,
  начинающимся на `LLM unavailable` или `LLM request rejected`,
  возвращаются в очередь (`attempts=0`, старые анализы удаляются):
  - при старте/перезапуске AI Worker (`run_once`/`run_loop`) — оба типа
    ошибок (перезапуск также происходит при сохранении настроек LLM/ключа,
    поэтому после исправления ключа старые инциденты разбираются сами);
  - в работающем воркере — только `LLM unavailable`, когда LLM снова доступна
    (`probe_llm`) или уже успешно разобран другой инцидент.
  Прочие `failed` (агент не пришёл к ответу, пустой отчёт) автоматически не
  перезапускаются; для них есть кнопка «Запустить анализ заново» на странице
  инцидента (`POST /api/incidents/{id}/retry`).
- Режимы CLI (`ai/worker.py`): `--loop` — демон, `--once` (по умолчанию) —
  разобрать все `pending` и выйти.

## AI Worker (`ai/worker.py`)

`process_incident(incident_id, config, rag)`:
1. Загружает инцидент и сервис; если статус не `pending` — выходит.
2. Ставит `status=analyzing` и коммитит.
3. Создаёт `ToolContext(session, logs_dir, rag, allow_restart, incident_id)` и
   инструменты `build_tools(ctx)`.
4. `await run_agent(info, llm, tools, max_steps)` — агентный цикл (общий
   `LlmClient` создаётся один раз на процесс воркера).
5. Успех: пишет `AiAnalysis(ai_status="done", root_cause, recommendation,
   tokens_used, steps)`, ставит инциденту `status="done"` и `resolved_at=now`,
   затем (если включено `AUTO_REINDEX_AFTER_INCIDENT=1`, по умолчанию `0`)
   генерирует санитизированную заметку `knowledge/<service>/incidents.md`
   (раздел `## INC-<id> <service>`) и помечает RAG-индекс «грязным»;
   `DebouncedReindexer` пересобирает индекс не чаще раза в
   `INCIDENT_KNOWLEDGE_DEBOUNCE_SECONDS`, коалесcируя пачку инцидентов.
   Финальные записи статусов — fenced (`WHERE claimed_by=... AND
   status='analyzing'`): потерявший lease воркер ничего не дописывает.
6. `LlmUnavailable` или любое исключение: пишет `AiAnalysis(ai_status="failed",
   recommendation="LLM unavailable: ..." / "worker error: ...")`, инцидент
   `status="failed"`. Инцидент не теряется; неожиданные ошибки уходят в Sentry
   (`capture_exception`).

RAG-конвейер берётся из `rag.cache.get_pipeline(RagConfig())` перед каждым
инцидентом — индекс перечитывается по mtime, поэтому переиндексация
подхватывается без рестарта; дополнительно плагин `rag_index` перезапускает
worker (managed-процесс или `pm2 restart ai_worker`).

## Агентный цикл (`ai/agent.py`)

Ручной цикл «LLM решает — Python исполняет» с предохранителем `max_steps`
(по умолчанию 6):

```
messages = [system prompt, user prompt с инцидентом]
для step in 1..max_steps:
    res = llm.chat(messages, tools=схемы инструментов, meta={incident_id, step})
    добавить assistant-сообщение (content и/или tool_calls)
    если tool_calls пуст — это финальный ответ:
        распарсить ROOT CAUSE / RECOMMENDATION → AgentResult(finished=True)
    иначе для каждого tool_call:
        найти инструмент в whitelist; проверить аргументы JSON-объектом;
        оставить только параметры из схемы;
        выполнить tool.run(**kwargs) (ошибки инструмента возвращаются модели);
        добавить сообщение role=tool с результатом
если лимит шагов исчерпан — AgentResult(finished=False, recommendation="Агент не
пришёл к ответу за отведённое число шагов")
```

System prompt требует: собрать факты инструментами (свежие логи, похожие
инциденты/правила из RAG, статус и история перезапусков), не выдумывать факты,
ИИ только рекомендует, финальный ответ строго двумя разделами
`ROOT CAUSE:` и `RECOMMENDATION:` на русском. `parse_report` выделяет эти
разделы регулярными выражениями (допускаются `ПРИЧИНА`/`РЕКОМЕНДАЦИЯ`);
если рекомендация не найдена, весь текст идёт в `recommendation`.

Промпты вынесены в настройки (`/settings` или `.env`), чтобы их можно было
переписать на другом языке без правки кода:

- `AGENT_SYSTEM_PROMPT` — системный промпт. Плейсхолдеры: `{tools}` — каталог
  реально доступных инструментов (количество, имена, категории, описания,
  параметры), `{tool_count}` — количество. Если `{tools}` в тексте нет,
  каталог добавляется в конец автоматически. Пустое значение — промпт по
  умолчанию;
- `AGENT_INCIDENT_PROMPT` — сообщение с инцидентом (`{id}`, `{service}`,
  `{summary}`, `{created_at}`);
- `AGENT_TOOL_LANGUAGE` (`ru`/`en`) — язык описаний инструментов в схемах для
  LLM и в подставляемом каталоге.

В модель передаются только включённые инструменты (`enabled(ctx)`): например,
`restart_service` при `ALLOW_RESTART=0` скрыт из списка LLM. Если пользователь
добавил свой инструмент, он автоматически попадает в каталог с фактическим
количеством — модель понимает, какие инструменты доступны для проверки
гипотез. На `/settings` у текстовых полей (промпты, шаблоны) есть кнопка
сброса к значению по умолчанию.

## Инструменты агента (`ai/tools.py`)

Инструменты — классы-наследники `AgentTool` (ABC) с атрибутами `name`,
`category`, `description`, `parameters` (JSON-схема) и методом
`async def run(self, **kwargs) -> str`. Экземпляр привязан к `ToolContext`
(`session`, `logs_dir`, `rag`, `allow_restart`). Реестр `TOOL_CLASSES`
определяет набор; `build_tools(ctx)` создаёт словарь экземпляров,
`describe_tools()` отдаёт метаданные для `/tools` и `GET /api/tools`.

| Инструмент | Категория | Что делает |
|---|---|---|
| `get_service_status` | diagnostics | Статус сервиса из БД, `last_restart_at`, статус последнего инцидента |
| `get_recent_logs` | logs | Последние JSONL-записи из `logs/<service>.out.log` и `.err.log`: фильтр по минимальному уровню (INFO/WARNING/ERROR), `limit` 1–50 (по умолчанию 20), берутся последние 2000 строк файлов |
| `get_restart_history` | diagnostics | Последние перезапуски сервиса из `restart_history` (лимит 1–50) |
| `search_similar_incidents` | knowledge | Поиск по RAG (`top_k` 1–5, `rerank=True`), возвращает id и текст до 800 символов |
| `restart_service` | actions | Перезапуск сервиса через `pm2 restart`; по умолчанию отключён (`ALLOW_RESTART=0`) и возвращает `{"status": "disabled", ...}`. При включении пишет запись в `restart_history` с `reason="ai: ..."` |

Локализация инструментов: у `AgentTool` есть `description_en`,
`param_descriptions_en` (точечный перевод описаний параметров) и
`parameters_en` (полная EN-схема, опционально). Без перевода используется
обычное `description`/`parameters` (обратная совместимость для внешних
инструментов). Страница `/tools` и `GET /api/tools` отдают описания на языке
интерфейса (`?lang=en` или cookie `lang`), а LLM получает язык
`AGENT_TOOL_LANGUAGE`.

Новый инструмент: наследник `AgentTool` в `ai/tools/` или `ai_tools/` —
реестр подхватывает его автоматически после перезапуска менеджера/AI Worker;
он появится в каталоге `/tools`, в системном промпте (с пересчитанным
количеством) и в схемах `tools` запроса к LLM.

На `/tools` доступна общая форма ручного запуска инструмента (и кнопка
«Выполнить» в карточке): значения параметров проверяются по схеме, запуск идёт
через `POST /api/tools/{name}/run` с теми же ограничениями, что у агента
(выключенные инструменты недоступны, таймаут `TOOL_CALL_TIMEOUT`, внешние —
в изолированном процессе). Инструментам, которым нужен RAG (атрибут класса
`requires_rag = True`, например `search_similar_incidents`), конвейер грузится
лениво только для ручного запуска.

## LLM-клиент (`ai/llm.py`)

`LlmClient` поверх `openai.AsyncOpenAI` (OpenAI-совместимый API), конфигурация —
`AiConfig` (`ai/config.py`). Клиент создаётся **один раз на процесс воркера**,
общий потокобезопасный `_CircuitBreaker` переживает инциденты (half-open после
cooldown); агент вызывает `await llm.chat(...)`, поэтому heartbeat-таск может
тикать во время ожидания LLM. `max_retries=0` у SDK + собственные ретраи только
для временных ошибок (408/409/425/429/5xx, таймауты, обрывы) с backoff; 4xx
вроде 400/401/403 → `LlmClientError` без ретраев и без открытия breaker. В
`chat()` передаётся `max_tokens=LLM_MAX_OUTPUT_TOKENS`; агент ограничен
`LLM_TOTAL_TIMEOUT` и бюджетом контекста `LLM_MAX_PROMPT_TOKENS`.

- `llm_provider`: `external` (OpenCode Go, по умолчанию), `deepseek`
  (DeepSeek API) или `local` (llama-server);
- external: `LLM_EXTERNAL_BASE_URL` (по умолчанию
  `https://opencode.ai/inference/openai/v1`), `LLM_EXTERNAL_MODEL`
  (`opencode-go/deepseek-v4.1-flash`), ключ `LLM_EXTERNAL_API_KEY` или
  `~/.opencode-token`;
- deepseek: `LLM_DEEPSEEK_BASE_URL` (`https://api.deepseek.com/v1`),
  `LLM_DEEPSEEK_MODEL` (`deepseek-chat`), ключ `LLM_DEEPSEEK_API_KEY` (или
  `DEEPSEEK_API_KEY` в окружении); заголовки OpenCode Go не добавляются;
- local: `LLM_LOCAL_BASE_URL` (`http://127.0.0.1:8080/v1`),
  `LLM_LOCAL_MODEL` (`qwen2.5-3b-instruct`), `LLM_LOCAL_API_KEY`
  (`sk-no-key-required`);
- общие: `LLM_TIMEOUT` (120 с), `LLM_TEMPERATURE` (0.1),
  `LLM_MAX_STEPS` (6), `LLM_CIRCUIT_THRESHOLD` (3),
  `LLM_CIRCUIT_COOLDOWN` (30 с), `LLM_POLL_INTERVAL` (2 с),
  `ALLOW_RESTART` (0), `AI_REQUESTS_LOG` (`data/ai_requests.jsonl`),
  `LOGS_DIR` (`logs`).

Особенности:
- **Заголовки OpenCode Go**: для external добавляются
  `User-Agent: opencode/2.6.7`, `Accept: application/json`,
  `x-opencode-session`, `x-opencode-session-id` (генерируется `ses_` + 64 hex),
  `x-opencode-client: cli`, `x-opencode-project: manager_services`.
  Без сессионного заголовка шлюз отвечает `MissingSessionID`.
- **tool calling**: в запрос передаются `tools` (схемы) и `tool_choice="auto"`;
  ответ разбирается в `ChatResult(content, tool_calls, prompt_tokens,
  completion_tokens, total_tokens)`.
- **circuit breaker**: после `threshold` подряд ошибок запросы блокируются на
  `cooldown` секунд с `LlmUnavailable("circuit breaker is open")`; успешный
  запрос сбрасывает счётчик.
- **таймаут** задаётся в клиенте `openai`.
- **журнал** (`data/ai_requests.jsonl`): каждая запись — JSON с полями
  `ts`, `provider`, `model`, `duration_ms`, `meta` (id инцидента, шаг),
  `messages`, `error`, `response` (`content`, `tool_calls`), `tokens`
  (`prompt`, `completion`, `total`).
- `probe_llm(config, timeout, force=False)` — быстрая проверка доступности с
  TTL-кэшем (`LLM_PROBE_CACHE_TTL`, по умолчанию 15 с): для external
  `GET <base_url>/models` с заголовками и Bearer-ключом; для local —
  `GET <host>/health`. Используется в `/ready` и плагине `llm_check`
  (`force=True`). `/metrics` берёт последнее известное значение из кэша
  (`cached_llm_status`) без сетевого вызова.

## Внешняя LLM (OpenCode Go)

- base URL: `https://opencode.ai/inference/openai/v1`;
- модель: `opencode-go/deepseek-v4.1-flash` (в UI можно вести свой список
  названий моделей и выбирать/редактировать его на `/settings`);
- ключ: `oc_sk_...` из `~/.opencode-token`; при сохранении
  ключа в `/settings` он пишется в `.env` (`LLM_EXTERNAL_API_KEY`), а при
  удалении снова используется файл токена;
- видеокарта не нужна; проверено tool calling через `LlmClient`.

## Локальная LLM (`llama-server`)

- OpenAI-совместимый сервер на `http://127.0.0.1:8080/v1` (Qwen2.5-3B
  Q4_K_M по умолчанию, настройки `LLAMA_SERVER_BIN`, `LLAMA_MODEL_PATH`,
  `LLAMA_PORT`, `LLAMA_GPU_LAYERS`, `LLAMA_CONTEXT`); пути по умолчанию
  относительные и считаются от корня приложения:
  `tools/llama.cpp/llama-server.exe` и
  `models/qwen2.5-3b-instruct-q4_k_m.gguf`;
- запускается как managed-процесс `llama_server` (если `LLM_PROVIDER=local`
  и `AUTOSTART_LLM=1`), логи — `logs/llama-server.out.log/.err.log`;
- в интерфейсе переключается кнопкой в шапке дашборда или на `/settings`;
  при переключении AI Worker перезапускается.

## Инструменты и каталог для разработчиков

- Добавить инструмент: создать файл-класс в `ai/tools/` (наследник `AgentTool`),
  он подхватывается реестром автоматически; внешние инструменты можно класть
  в `ai_tools/` рядом с exe/cwd. В `ai_tools/` лежат `README.md` (инструкция
  для пользователя) и `_example_tool.py` (пример read-only инструмента; файлы
  с `_` в начале имени не загружаются — скопируйте его в `my_tool.py` и
  перезапустите менеджер/AI Worker).
- Инструмент `get_recent_logs` читает `logs/<service>.{out,err,snapshot}.log`
  (снимок последних логов push-клиента по запросу при инциденте), сортирует по
  времени и убирает дубли; `min_level` по умолчанию `INFO`, доступны
  `DEBUG`/`INFO`/`WARNING`/`ERROR`.
- У каждого вызова инструмента есть таймаут `TOOL_CALL_TIMEOUT` (по умолчанию
  60 с): при превышении модель получает JSON с ошибкой таймаута, агент
  продолжает работу. Внешние инструменты из `ai_tools/` по умолчанию
  выполняются в отдельном процессе (`isolation = "process"`) и по таймауту
  убиваются — зависший пользовательский код не блокирует event loop AI Worker
  и heartbeat инцидента. Подробности и ограничения — в `ai_tools/README.md`.
- Отладка без веба: `python -m ai.worker --once` (читает те же `.env`/БД);
  инцидент создаётся через дашборд или `POST /api/incidents`.
- Журнал запросов LLM удобно смотреть в `data/ai_requests.jsonl`.
