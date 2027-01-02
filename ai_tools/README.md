# Инструменты AI-агента (ai_tools)

Эта папка — для **пользовательских инструментов (tools)**, которые LLM-агент
может вызывать при разборе инцидентов в AI Worker. Файлы `ai_tools/*.py`
подхватываются автоматически при запуске AI Worker (и менеджера); файлы,
начинающиеся с `_`, не загружаются.

## Быстрый старт

1. Скопируйте `_example_tool.py` в файл **без подчёркивания** в начале имени,
   например `my_tool.py`.
2. Поменяйте `name` (уникальное имя для LLM), `description` (и при желании
   `description_en`) и `parameters`.
3. Перезапустите `run.py` / exe (AI Worker перечитает инструменты). Инструмент
   появится на странице `/tools`, в `GET /api/tools`, в схемах `tools` запроса
   к LLM и в динамическом списке доступных инструментов системного промпта
   (с пересчитанным количеством).

## Как устроен инструмент

Наследник `ai.tools.base.AgentTool`:

```python
from ai.tools.base import AgentTool, _dumps

class MyTool(AgentTool):
    name = "my_tool"
    category = "diagnostics"
    description = "Краткое понятное описание для LLM: что делает и что вернёт."
    description_en = "Short clear description for the LLM: what it does and returns."
    parameters = {
        "type": "object",
        "properties": {
            "service_name": {"type": "string", "description": "Имя сервиса"}
        },
        "required": ["service_name"],
    }
    param_descriptions_en = {"service_name": "Service name"}

    async def run(self, service_name: str) -> str:
        return _dumps({"ok": True, "service": service_name})
```

- **`name`** — уникальное имя (латиница/цифры/`_`), по нему LLM выбирает
  инструмент.
- **`description`** — пишите чётко, для чего инструмент и что возвращает:
  это часть промпта LLM. **`description_en`** / **`param_descriptions_en`**
  (или полная EN-схема `parameters_en`) — необязательная локализация для
  страницы `/tools` и LLM при `AGENT_TOOL_LANGUAGE=en`; без них используется
  исходное описание.
- **`parameters`** — JSON Schema аргументов (`type: "object"` и т.п.).
  LLM видит только эту схему.
- **`async def run(self, **kwargs) -> str`** — всегда возвращайте строку с
  JSON (используйте `_dumps(...)`, чтобы не падать на `date`/объектах).
  Ошибки лучше возвращать как `_dumps({"error": "..."})`, а не бросать
  исключение.
- **`enabled(ctx)`** (classmethod) — можно вернуть `False`, чтобы скрыть
  инструмент от агента при определённых условиях.

## Что доступно в `self.ctx` (`ToolContext`)

- `ctx.session` — `AsyncSession` SQLAlchemy для чтения БД менеджера
  (сервисы, инциденты, история рестартов и т.д.);
- `ctx.logs_dir` — каталог логов (`logs/`), для чтения используйте безопасные
  пути (`app_validation.safe_log_path`);
- `ctx.rag` — RAG-пайплайн (в изолированном внешнем инструменте — `None`);
- `ctx.allow_restart` — можно ли инициировать перезапуск сервисов (по
  настройкам `ALLOW_RESTART`/`ALLOW_RESTART_SERVICES`);
- `ctx.incident_id` — id текущего инцидента.

Примеры работы с БД/логами — встроенные инструменты в пакете `ai/tools/`
(`get_service_status.py`, `get_recent_logs.py` и др.).

## Изоляция и таймаут: `isolation` и `TOOL_CALL_TIMEOUT`

Внешние инструменты из `ai_tools/` по умолчанию имеют
`isolation = "process"`: каждый вызов выполняется в **отдельном процессе** с
жёстким таймаутом настройки `TOOL_CALL_TIMEOUT` (по умолчанию 60 с). При
таймауте процесс принудительно завершается, а LLM получает
`{"error": "tool '...' timed out ..."}` — event loop AI Worker и heartbeat
инцидента продолжают работать. В изолированном процессе у инструмента свой
`ctx.session` (та же БД), `ctx.logs_dir`, `ctx.allow_restart`,
`ctx.incident_id`; `ctx.rag` там `None` — для поиска по знаниям используйте
встроенный `search_similar_incidents` или вызовите менеджер по HTTP.

Можно явно указать `isolation = "inprocess"` (тогда инструмент выполняется в
процессе AI Worker). Это нужно только если инструменту обязательно нужен
`ctx.rag`; помните, что синхронная блокировка (`time.sleep`, тяжёлый цикл,
синхронный HTTP) в таком режиме остановит event loop AI Worker до истечения
таймаута (а синхронный блокирующий код не прерывается `asyncio.wait_for`).
Внутри изолированного процесса `ctx.session` — отдельная сессия: изменения
в БД нужно `await ctx.session.commit()`.

## Правила и безопасность

- Инструмент имеет права менеджера (доступ к файлам/БД/сети) — не выполняйте
  произвольные команды из аргументов LLM и не возвращайте секреты (ключи,
  токены, содержимое `.env`).
- Операции с побочными эффектами (перезапуск, запись) делайте только с
  проверкой `ctx.allow_restart`/настроек и валидацией аргументов.
- Результат инструмента попадает в промпт LLM и затем в отчёт по инциденту —
  не возвращайте слишком большие объёмы данных (ограничивайте `limit`).
- Не пишите долгие/бесконечные циклы: для внешних инструментов сработает
  таймаут и процесс будет убит, но лучше оформлять тяжёлую работу как отдельный
  сервис/плагин.
- Блокирующие вызовы внутри `async def run` оборачивайте в
  `await asyncio.to_thread(...)` — это полезно даже в режиме `inprocess`.

## Отладка

- Синтаксическая ошибка/ошибка импорта: инструмент не загрузится, причина
  будет в логе AI Worker (`logs/ai_worker.err.log` / `logs/ai_worker.out.log`);
- проверить список: `/tools` или `GET /api/tools`;
- запустить AI Worker вручную для проверки: `python -m ai.worker --once`.
