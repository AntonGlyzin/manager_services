"""Локализация интерфейса (RU/EN): cookie ``lang`` + словарь строк.

Ключом словаря служит русская строка (она же текст по умолчанию) — так
шаблоны и JS остаются читаемыми, а отсутствующий перевод безопасно
откатывается на русский.
"""

from __future__ import annotations

from typing import Dict

LANGS = ("ru", "en")
DEFAULT_LANG = "ru"
COOKIE_NAME = "lang"

EN: Dict[str, str] = {
    # --- navigation / base ---
    "Сервисы": "Services",
    "Плагины": "Plugins",
    "Настройки": "Settings",
    "Инструменты ИИ": "AI tools",
    "Инструменты агента": "Agent tools",
    "Доступно инструментов": "Tools available",
    "Отчёты": "Reports",
    "Документация": "Documentation",
    "Документация не найдена (каталог docs/ отсутствует).": "Documentation not found (docs/ directory is missing).",
    "Админка": "Admin",
    "МС": "MS",
    "iMS": "iMS",
    "Вход — iMS": "Sign in — iMS",
    "Вход": "Sign in",
    "Выйти": "Log out",
    "Токен доступа": "Access token",
    "Токен": "Token",
    "Войти": "Sign in",
    "Неверный токен": "Invalid token",
    "Введите токен доступа (переменная APP_TOKEN в .env или окружении).": "Enter the access token (APP_TOKEN in .env or environment).",
    "токенов": "tokens",
    "шагов": "steps",
    "Ошибка": "Error",
    "Сервис:": "Service:",
    "Сводка:": "Summary:",
    "Создан:": "Created:",
    "Закрыт:": "Resolved:",
    "Отчёт ИИ": "AI report",
    "Анализа ИИ ещё нет (инцидент в очереди или LLM была недоступна).": "No AI analysis yet (incident queued or LLM unavailable).",
    "← К сервисам": "← Back to services",
    "Запустить анализ заново": "Run analysis again",
    "Показан последний отчёт (всего попыток:": "Showing latest report (total attempts:",
    "Инцидент снова в очереди": "Incident queued again",
    "Отчёты по сервисам": "Service reports",
    "(агрегаты по БД, без ИИ)": "(DB aggregates, no AI)",
    "Сервисов": "Services",
    "Инцидентов всего": "Total incidents",
    "Перезапусков": "Restarts",
    "Токенов LLM": "LLM tokens",
    "Инцидентов": "Incidents",
    "в работе": "in progress",
    "Рестартов": "Restarts",
    "Токенов": "Tokens",
    "Параметр": "Parameter",
    "Тип": "Type",
    "Обязательный": "Required",
    "Описание": "Description",
    "да": "yes",
    "нет": "no",
    "Параметров нет.": "No parameters.",
    "включён": "enabled",
    "выключен": "disabled",
    "Инструменты агента": "Agent tools",
    "Инструменты ИИ — МС": "AI tools — MS",
    "Инструменты — классы-наследники ": "Tools are subclasses of ",
    " из ": " from ",
    ". Модель не выполняет код: она просит вызвать инструмент по имени, а Python исполняет его по whitelist. Новый инструмент добавляется классом в ": ". The model does not execute code: it requests a tool by name and Python executes an allowlisted tool. Add a new tool as a class in ",
    " (один инструмент — один файл; встроенные и внешние каталоги рядом с exe) и он появится здесь.": " (one tool per file; built-in and external folders next to the exe) and it will appear here.",
    "Инструмент ": "Tool ",
    " выключен (MVP: ИИ только рекомендует).\n  Включить можно на странице ": " is disabled (AI only recommends).\n  Enable it on the ",
    " («Разрешить ИИ перезапуск сервисов»)\n  или переменной ": " page (\"Allow AI to restart services\")\n  or with ",
    "Плагины — iMS": "Plugins — iMS",
    "Плагины": "Plugins",
    "Функционал подключается автоматически из каталога ": "Features are auto-loaded from ",
    ": новый файл-плагин появляется на этой странице и в API без правки веб-слоя.\n  Тяжёлые операции выполняются в фоне с прогрессом и защитой от повторного запуска.": ": a new plugin file appears on this page and in the API without touching the web layer.\n  Heavy operations run in background with progress and duplicate-run protection.",
    "Запустить": "Run",
    "Выполнить": "Run",
    "Выполнить инструмент": "Run tool",
    "Инструмент": "Tool",
    "Результат": "Result",
    "Выполняется…": "Running…",
    "Заполните обязательный параметр: ": "Fill in the required parameter: ",
    "Параметр должен быть числом: ": "Parameter must be a number: ",
    "Некорректный JSON в параметре: ": "Invalid JSON in parameter: ",
    "готово": "done",
    "ошибка": "error",
    # --- dashboard / processes / logs ---
    "Процессы": "Processes",
    "Имя": "Name",
    "Статус": "Status",
    "Память": "Memory",
    "Рестарты": "Restarts",
    "Действия": "Actions",
    "Загрузка…": "Loading…",
    "Лог процесса": "Process log",
    "Копировать": "Copy",
    "Автопрокрутка": "Auto-scroll",
    "Логи скопированы в буфер обмена": "Logs copied to clipboard",
    "Не удалось скопировать логи: ": "Failed to copy logs: ",
    "хвост, до ": "tail, up to ",
    "строк)": "lines)",
    "строк": "lines",
    "Сервисы и база знаний": "Services and knowledge base",
    "+ Добавить сервис": "+ Add service",
    "Клик по процессу — смотреть логи; тип логирования определяет сбор шаблонов": "Click a process to view logs; logging type controls template extraction",
    "Путь к исходникам": "Source path",
    "Тип логирования": "Logging type",
    "Знания (knowledge/)": "Knowledge (knowledge/)",
    "Инциденты": "Incidents",
    "Сводка": "Summary",
    "ИИ": "AI",
    "Создан": "Created",
    "Инцидентов пока нет — создайте тестовый.": "No incidents yet — create a test one.",
    "Новый сервис": "New service",
    "Редактировать сервис": "Edit service",
    "Имя сервиса": "Service name",
    "Путь к исходникам (файл или каталог)": "Source path (file or directory)",
    "Тип логирования": "Logging type",
    "Команда запуска (необязательно)": "Start command (optional)",
    "Режим сервиса": "Service mode",
    "managed — процесс запускает консоль": "managed — process started by console",
    "external — внешний сервис (health-check по URL)": "external — external service (URL health-check)",
    "push — сервис сам шлёт heartbeat на /api/services/<name>/heartbeat": "push — service sends heartbeat to /api/services/<name>/heartbeat",
    "Health URL (для внешнего сервиса)": "Health URL (for external service)",
    "Для external консоль не запускает процесс, а периодически опрашивает URL;\n      при недоступности создаётся инцидент. Для managed поле можно не заполнять.": "For external the console does not start a process; it polls the URL periodically\n      and creates an incident when unavailable. For managed this field is optional.",
    "Запускать автоматически вместе с веб-приложением": "Start automatically with the web console",
    "Отмена": "Cancel",
    "Сохранить": "Save",
    "Ошибка": "Error",
    "Ошибка сети: ": "Network error: ",
    "Сервис сохранён: ": "Service saved: ",
    "Сервис удалён: ": "Service deleted: ",
    "Удалить сервис \"": "Delete service \"",
    "Введите имя сервиса": "Enter service name",
    # --- settings ---
    "Токен Telegram-бота": "Telegram bot token",
    "Проверить Telegram": "Test Telegram",
    "Отправляю…": "Sending…",
    "Сообщение отправлено": "Message sent",
    "Телеграм: тестовое сообщение отправлено": "Telegram: test message sent",
    "Telegram: тестовое сообщение отправлено": "Telegram: test message sent",
    "Сбросить по умолчанию": "Reset to default",
    "Подставлено значение по умолчанию — нажмите «Сохранить настройки»": "Default value inserted — click \"Save settings\"",
    "Сохранить настройки": "Save settings",
    "Сохраняю…": "Saving…",
    "Сохранено": "Saved",
    "Настройки сохранены и применены": "Settings saved and applied",
    "Ошибка сохранения: ": "Save error: ",
    "Ошибка сохранения": "Save error",
    "Переиндексировать RAG сейчас": "Reindex RAG now",
    "RAG-индекс": "RAG index",
    "Результат применения": "Apply result",
    # --- plugins / tools / reports / incident ---
    "Каталог инструментов агента": "Agent tools catalog",
    "Каталог плагинов": "Plugins catalog",
    "Запустить": "Run",
    "Задачи": "Jobs",
    "Статус": "Status",
    "Результат": "Result",
    "Отчёты по сервисам": "Service reports",
    "Сервис": "Service",
    "Инцидентов всего": "Total incidents",
    "Открытых": "Open",
    "Перезапусков": "Restarts",
    "Токенов ИИ": "AI tokens",
    "Назад": "Back",
    "Инцидент": "Incident",
    "Создать тестовый инцидент": "Create test incident",
    "Отправить": "Submit",
    "используется в промпте": "used in prompt",
    "Переключить на": "Switch to",
    "локальную": "local",
    "внешнюю": "external",
    "Переключить внешняя ↔ локальная и перезапустить AI Worker": "Switch external ↔ local and restart AI Worker",
    "Переиндексировать RAG": "Reindex RAG",
    "В очереди / в работе": "Queued / running",
    "Инцидентов done": "Incidents done",
    "(статус, CPU, память, рестарты; клик по строке — логи)": "(status, CPU, memory, restarts; click row for logs)",
    "Режим": "Mode",
    "managed: консоль запускает процесс из пути к исходникам, собирает stdout/stderr и умеет автозапуск.": "managed: the console starts the process from source path, captures stdout/stderr and supports autostart.",
    "external: консоль не запускает процесс, а периодически опрашивает Health URL; при недоступности создаёт инцидент.": "external: the console does not start the process; it polls the Health URL and creates an incident when unavailable.",
    "push: сервис сам шлёт heartbeat и логи в менеджер (manager_client.py, POST /api/heartbeat и /api/services/<name>/logs).": "push: the service sends heartbeat and logs to the manager itself (manager_client.py, POST /api/heartbeat and /api/services/<name>/logs).",
    "выберите процесс в таблице выше": "select a process in the table above",
    "автопрокрутка": "auto-scroll",
}

_JS_EN = {key: value for key, value in EN.items()}


def normalize_lang(value: str | None) -> str:
    """Допустимый код языка (иначе язык по умолчанию)."""
    code = (value or "").strip().lower()[:2]
    return code if code in LANGS else DEFAULT_LANG


def translate(text: str, lang: str) -> str:
    """Перевести строку (EN) или вернуть исходную русскую."""
    if normalize_lang(lang) != "en":
        return text
    return EN.get(text, text)


def get_lang(request) -> str:
    """Язык из cookie ``lang`` (по умолчанию ru)."""
    try:
        return normalize_lang(request.cookies.get(COOKIE_NAME))
    except Exception:  # noqa: BLE001
        return DEFAULT_LANG


def js_dictionary(lang: str) -> dict:
    """Словарь для клиентского ``tr()`` (пустой для ru)."""
    return dict(_JS_EN) if normalize_lang(lang) == "en" else {}
