---
title: Log Injection via sitecustomize
tags: [concept, logging, jsonl, injection]
sourceRefs: [supervisor/sitecustomize.py]
lastReviewed: 2026-12-27
---

# Log Injection via sitecustomize (plain-text → JSONL)

## Проблема
Реальные сервисы пишут **plain-text** в консоль. Для AI Worker нужны
**структурированные** данные. Менять код сервисов нельзя.

## Решение
CPython при старте импортирует модуль `sitecustomize`, если он на `sys.path`.
Кладём `supervisor/sitecustomize.py` и добавляем `supervisor/` в `PYTHONPATH`
(через `ecosystem.config.js`). Тогда до кода сервиса выполняется:

1. `sys.stdout` / `sys.stderr` заменяются на `_JsonLineWriter` — буферизует
   текст и на каждый `\n` печатает одну JSON-запись (JSONL).
2. `level` выводится из текста строки по словам (`INFO/WARNING/ERROR/...`),
   с границами слов, чтобы `information` не ловилось как `INFO`.
3. `faulthandler.dump_traceback_later(interval, repeat=True, file=...)` — дамп потоков
   по таймеру (на Windows нет `SIGUSR1`); интервал задаётся `DUMP_INTERVAL` (по умолчанию 60 c).
4. `sys.excepthook` — необработанные исключения как структурированные записи.
5. Маркер `sitecustomize loaded | service=... | pid=...` для проверки внедрения.

## Формат записи
```json
{"ts":"...","level":"INFO","service":"svc_auth","pid":1234,"stream":"stdout","msg":"INFO     user=42 authenticated"}
```

## Гочи
- `_JsonLineWriter.__getattr__` проксирует `encoding`/`fileno`/`isatty`/`buffer`
  в реальный поток (нужно logging, faulthandler, некоторым библиотекам).
- Ошибки слоя никогда не должны ломать сервис — всё обёрнуто в try/except.
- Дефолт уровня: `stdout` → INFO, `stderr` → WARNING (если токена нет).
