"""Валидация имён/путей и проверки безопасности веб-контура.

Имена сервисов участвуют в путях к логам и аргументах pm2, поэтому допускаем
только безопасный алфавит. Пути к логам дополнительно нормализуются и
проверяются на выход за пределы каталога ``logs/``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional, Set

SERVICE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
# Имена процессов самой веб-консоли — зарезервированы для сервисов из БД.
RESERVED_SERVICE_NAMES = {"ai_worker", "llama_server", "plugin_worker"}
# TestClient использует Host: testserver — разрешаем только в тестовом режиме
# (APP_ENV=test / APP_TESTING=1), в обычном запуске этот Host запрещён.
TEST_HOSTS = {"testserver"}
STREAMS = {"out", "err", "snapshot"}


def is_valid_service_name(name: str) -> bool:
    """Проверить имя сервиса (безопасный алфавит, длина, без обхода путей)."""
    return bool(name and SERVICE_NAME_RE.match(name))


def validate_service_name(name: str) -> str:
    """Вернуть имя или бросить ``ValueError`` с понятным текстом."""
    if not is_valid_service_name(name):
        raise ValueError(
            "имя сервиса: латиница/цифры/._-, начинается с буквы или цифры, "
            "длина до 64 символов"
        )
    return name


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def safe_log_path(logs_dir: Path, service_name: str, stream: str = "out") -> Path:
    """Безопасный путь ``logs/<name>.<out|err|snapshot>.log`` внутри ``logs_dir``."""
    validate_service_name(service_name)
    if stream not in STREAMS:
        raise ValueError("stream: out | err | snapshot")
    root = Path(logs_dir).resolve()
    path = (root / f"{service_name}.{stream}.log").resolve()
    if not _is_relative_to(path, root):
        raise ValueError("путь к логу выходит за пределы каталога logs")
    return path


def is_loopback_host(host: str) -> bool:
    """Является ли адрес/имя loopback-интерфейсом."""
    value = (host or "").strip().lower()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return value in LOOPBACK_HOSTS


def normalize_host_header(host_header: str) -> str:
    """Выделить имя хоста из заголовка ``Host`` (без порта, в нижнем регистре)."""
    value = (host_header or "").strip().lower()
    if not value:
        return ""
    if value.startswith("["):
        end = value.find("]")
        return value[1:end] if end != -1 else value
    return value.split(":", 1)[0]


def allowed_host_names() -> Set[str]:
    """Допустимые Host: loopback (+ testserver только в тестовом режиме) + env."""
    from app_config import get_settings_store
    from settings.env import is_testing_mode

    hosts = set(LOOPBACK_HOSTS)
    if is_testing_mode():
        hosts |= set(TEST_HOSTS)
    extra = get_settings_store().get("APP_ALLOWED_HOSTS", "")
    for part in extra.split(","):
        item = part.strip().lower()
        if item:
            hosts.add(item)
    return hosts


def host_allowed(host_header: str) -> bool:
    """Разрешён ли такой ``Host`` (защита от DNS rebinding)."""
    name = normalize_host_header(host_header)
    return bool(name) and name in allowed_host_names()


def extract_request_token(
    authorization: Optional[str],
    api_token: Optional[str],
    cookie_token: Optional[str],
) -> Optional[str]:
    """Достать токен из Authorization (Bearer/Basic), X-API-Token или cookie."""
    import base64
    import binascii

    if authorization:
        scheme, _, value = authorization.partition(" ")
        scheme = scheme.strip().lower()
        value = value.strip()
        if scheme == "bearer" and value:
            return value
        if scheme == "basic" and value:
            try:
                decoded = base64.b64decode(value).decode("utf-8", errors="replace")
            except (binascii.Error, ValueError):
                return None
            username, sep, password = decoded.partition(":")
            if sep:
                # допускаем и «token:» и «user:token»
                return password if password else username
            return decoded or None
    if api_token:
        return api_token.strip()
    if cookie_token:
        return cookie_token.strip()
    return None


def safe_next_url(next_url: Optional[str], default: str = "/") -> str:
    """Разрешить только локальный путь для редиректа после логина."""
    value = (next_url or "").strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return default
    return value
