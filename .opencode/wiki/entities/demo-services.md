---
title: Demo Services
tags: [entity, services]
sourceRefs: [services/_base.py, services/svc_auth.py, services/svc_reports.py]
lastReviewed: 2026-12-27
---

# Demo Services (пять наблюдаемых сервисов)

Пять демо-сервисов на Python, чьи логи позже породят инциденты.
Все используют общий каркас `services/_base.py`.

| Сервис | Тематика | Особенность |
|---|---|---|
| `svc_auth` | логин/токены | ERROR: invalid JWT |
| `svc_orders` | жизненный цикл заказа | ERROR: db timeout |
| `svc_payments` | платежи/возвраты | ERROR: gateway timeout |
| `svc_notifications` | email/push | ERROR: smtp refused |
| `svc_reports` | генерация отчётов | намеренно падает (проверка autorestart) |

`_base.run_forever(scenarios, ...)` печатает plain-text строки с весами
и опционально «падает» (`crash_prob`) — так проверяется перезапуск pm2.

**Смешанные языки:** текст сообщений намеренно смешан (RU + EN), уровень
(`INFO/WARNING/ERROR`) всегда английский. Так имитируется реальность, где в
одном логе соседствуют языки (см. [[entities/rag-pipeline]], раздел «Смешанные
языки»).

См. [[entities/supervisor-layer]] и [[concepts/log-injection-sitecustomize]].
