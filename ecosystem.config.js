// Конфигурация процессов pm2 для проекта «менеджер сервисов».
//
// Цель Недели 1: pm2 запускает 5 наблюдаемых Python-сервисов, перезапускает их
// при падении, собирает stdout/stderr в logs/ и внедряет supervisor/sitecustomize.py
// через PYTHONPATH — без правки самих сервисов.
//
// Запуск:  pm2 start ecosystem.config.js
// Стоп:    pm2 stop ecosystem.config.js
// Удалить: pm2 delete ecosystem.config.js

const path = require('path');

const ROOT = __dirname;
const SUPERVISOR = path.join(ROOT, 'supervisor');
const SERVICES_DIR = path.join(ROOT, 'services');
const LOGS = path.join(ROOT, 'logs');

// можно переопределить интерпретатор, напр. PYTHON_BIN=C:\Python313x64\python.exe
const PYTHON = process.env.PYTHON_BIN || 'python';

const SERVICE_NAMES = ['auth', 'orders', 'payments', 'notifications', 'reports'];

const apps = SERVICE_NAMES.map((name) => {
  const app = `svc_${name}`;
  return {
    name: app,
    script: path.join(SERVICES_DIR, `svc_${name}.py`),
    interpreter: PYTHON,
    cwd: SERVICES_DIR,
    exec_mode: 'fork',        // cluster-режим на Windows ненадёжен
    instances: 1,
    autorestart: true,
    restart_delay: 2000,
    max_restarts: 20,
    min_uptime: '5s',
    windowsHide: true,
    time: false,              // метку времени ставит sitecustomize (в JSON), а не pm2
    merge_logs: true,
    out_file: path.join(LOGS, `${app}.out.log`),
    error_file: path.join(LOGS, `${app}.err.log`),
    env: {
      PYTHONPATH: SUPERVISOR,       // <-- внедряет sitecustomize.py
      PYTHONUNBUFFERED: '1',
      PYTHONIOENCODING: 'utf-8',
      PYTHONUTF8: '1',
      SERVICE_NAME: app,
      PROJECT_ROOT: ROOT,
      DUMP_INTERVAL: process.env.DUMP_INTERVAL || '60',
    },
  };
});

// Неделя 3: AI Worker — отдельный процесс, который разбирает очередь инцидентов
// (таблица incidents в SQLite), вызывает локальную LLM (llama-server) и пишет
// результат в ai_analyses. Запускается вместе с остальными процессами проекта.
apps.push({
  name: 'ai_worker',
  script: path.join(ROOT, 'scripts', 'run_worker.py'),
  interpreter: PYTHON,
  cwd: ROOT,
  args: '--loop',
  exec_mode: 'fork',
  instances: 1,
  autorestart: true,
  restart_delay: 3000,
  max_restarts: 20,
  min_uptime: '5s',
  windowsHide: true,
  time: false,
  merge_logs: true,
  out_file: path.join(LOGS, 'ai_worker.out.log'),
  error_file: path.join(LOGS, 'ai_worker.err.log'),
  env: {
    PYTHONPATH: SUPERVISOR,       // <-- внедряет sitecustomize.py
    PYTHONUNBUFFERED: '1',
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
    LLM_BASE_URL: process.env.LLM_BASE_URL || 'http://127.0.0.1:8080/v1',
    LLM_MODEL: process.env.LLM_MODEL || 'qwen2.5-3b-instruct',
    LLM_MAX_STEPS: process.env.LLM_MAX_STEPS || '6',
    ALLOW_RESTART: process.env.ALLOW_RESTART || '0',
    SENTRY_DSN: process.env.SENTRY_DSN || '',
    SENTRY_ENVIRONMENT: process.env.SENTRY_ENVIRONMENT || 'local',
    SENTRY_RELEASE: process.env.SENTRY_RELEASE || 'manager_services@0.4.0',
  },
});

// Неделя 4: FastAPI-приложение — дашборд (Jinja2), REST API, SQLAdmin,
// /health /ready /metrics /stats. Всегда доступен на 127.0.0.1:8000.
apps.push({
  name: 'web_api',
  script: path.join(ROOT, 'scripts', 'run_web.py'),
  interpreter: PYTHON,
  cwd: ROOT,
  args: '--host 127.0.0.1 --port 8000',
  exec_mode: 'fork',
  instances: 1,
  autorestart: true,
  restart_delay: 3000,
  max_restarts: 20,
  min_uptime: '5s',
  windowsHide: true,
  time: false,
  merge_logs: true,
  out_file: path.join(LOGS, 'web_api.out.log'),
  error_file: path.join(LOGS, 'web_api.err.log'),
  env: {
    PYTHONUNBUFFERED: '1',
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
    LLM_HEALTH_URL: process.env.LLM_HEALTH_URL || 'http://127.0.0.1:8080/health',
    SENTRY_DSN: process.env.SENTRY_DSN || '',
    SENTRY_ENVIRONMENT: process.env.SENTRY_ENVIRONMENT || 'local',
    SENTRY_RELEASE: process.env.SENTRY_RELEASE || 'manager_services@0.4.0',
  },
});

module.exports = { apps };
