---
title: Process Supervision with pm2
tags: [concept, pm2, windows, supervisor]
sourceRefs: [ecosystem.config.js, scripts/install_pm2.ps1, README.md]
lastReviewed: 2026-12-27
---

# Process Supervision with pm2

## Почему pm2, а не supervisord
Классический `supervisord` работает только на Unix (fork/сигналы).
Под Windows используем **pm2** — кроссплатформенный, автоперезапуск, сбор логов.

## Решения по конфигурации
- `exec_mode: 'fork'` (cluster на Windows не надёжен).
- `time: false` — метку времени добавляет `sitecustomize`, а не pm2.
- Логи: `out_file` / `error_file` в `logs/`, `merge_logs: true`.
- `autorestart: true`, `restart_delay: 2000`, `max_restarts: 20`, `min_uptime: '5s'`.
- Ротация: модуль **pm2-logrotate** (10M, retain 7, compress, ежедневно).

## Запуск вместе с проектом
`scripts/start_all.ps1` → `pm2 start ecosystem.config.js` + `pm2 save`.
Глобальный автозапуск при входе (`pm2-windows-startup`) не используется.

## Альтернатива
Собственный лёгкий менеджер на `subprocess` (без Node) — логика захвата
stdout/stderr всё равно своя; см. [[entities/supervisor-layer]].
