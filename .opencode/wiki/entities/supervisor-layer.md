---
title: Supervisor Layer
tags: [entity, supervisor, pm2, logs]
sourceRefs: [ecosystem.config.js, supervisor/sitecustomize.py, scripts/start_all.ps1]
lastReviewed: 2026-12-27
---

# Supervisor Layer

Нижний уровень проекта: запуск наблюдаемых сервисов, перезапуск, сбор логов.
Верхний уровень — FastAPI-консоль + AI Worker + RAG — описан в [[architecture]].

## Состав
- **pm2** — менеджер процессов (см. [[concepts/process-supervision-pm2]]).
- **`ecosystem.config.js`** — описывает 5 приложений (`svc_auth` … `svc_reports`),
  пути логов в `logs/`, и `env.PYTHONPATH=supervisor`. Сами сервисы — см.
  [[entities/demo-services]].
- **`supervisor/sitecustomize.py`** — внедряется в каждый сервис через `PYTHONPATH`
  (см. [[concepts/log-injection-sitecustomize]]).
- **`scripts/`** — `install_pm2.ps1`, `start_all.ps1`, `stop_all.ps1`, `status.ps1`.

## Поток
```
start_all.ps1 → pm2 start ecosystem.config.js
   → python services/svc_*.py  (PYTHONPATH=supervisor)
      → sitecustomize импортируется на старте → оборачивает stdout/stderr в JSONL
   → pm2 пишет stdout/stderr в logs/svc_*.{out,err}.log
   → pm2-logrotate ротирует логи (10M, 7 копий, сжатие)
```

## Открытые вопросы / следующие шаги
- Дампы потоков: `faulthandler.dump_traceback_later` (таймер, т.к. на Windows нет SIGUSR1);
  основной инструмент по требованию — `py-spy dump` (внешний).
- Захват plain-text логов реальных сервисов — через тот же sitecustomize.
