# manager-client

Push-клиент для сервисов `manager_services`: heartbeat со статистикой процесса
(`cpu`, `memory_mb`, `threads`, `pid`, `client_version`) и пересылка логов
`stderr`/`logging.StreamHandler` в менеджер. Только стандартная библиотека
Python (3.9+), без зависимостей.

## Установка

```bat
pip install manager_client-0.1.0-py3-none-any.whl
```

Wheel собирается в CI и прикладывается к GitHub Releases рядом с
`manager_services-windows.zip` (а также лежит в архиве дистрибутива).

## Использование

```python
from manager_client import ManagerClient

client = ManagerClient.from_env("sAuth")  # MANAGER_URL, APP_TOKEN, SERVICE_NAME
client.start()                            # heartbeat в фоне + stderr -> менеджер
```

В сервисе должен быть создан сервис с `mode=push` (см. `/api/services` или
веб-консоль). Если сервис запускается менеджером (`mode=managed`), клиент не
нужен — логи и процесс собираются супервизором.
