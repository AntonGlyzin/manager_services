# Интеллектуальный менеджер сервисов (iMS)

![Интерфейс manager_services — дашборд сервисов](assets/services.png)

Локальная веб-консоль «менеджер сервисов»: управление процессами сервисов,
сбор шаблонов логов из исходников, RAG-поиск по базе знаний, AI Worker с
агентным циклом, мониторинг и уведомления.

## Возможности

- единая точка запуска `run.py` (FastAPI + AI Worker + локальная/внешняя LLM);
- три режима сервисов: `managed` (процесс запускает консоль), `external`
  (health-check по URL) и `push` (heartbeat/логи от сервиса через пакет `manager-client`);
- логи JSONL: `out.log` (INFO/WARNING/DEBUG) и `err.log` (ERROR/CRITICAL);
- авто-инциденты при падении/недоступности/таймауте heartbeat и уведомления в Telegram;
- плагины и инструменты агента: один класс — один файл, встроенные и внешние
  каталоги рядом с exe;
- локализация интерфейса RU/EN, Docker, оконный режим (`--desktop` на
  pywebview), сборка exe (PyInstaller, `scripts/build_exe.py`), MkDocs-сайт
  (`scripts/push_docs.py`, GitHub Actions).

Начните с [архитектуры](01-architecture.md) и [быстрого старта](02-quickstart.md).
