"""Проверка доступности активной LLM (заголовки, TTL-кэш, probe)."""

from __future__ import annotations

import secrets
import threading
import time
import urllib.error
import urllib.request
from typing import Optional

from app_config import get_settings_store

from ..config import AiConfig

OPENCODE_USER_AGENT = "opencode/2.6.7"
_probe_lock = threading.Lock()
_probe_cache: dict = {}


def build_headers(config: AiConfig, session_id: Optional[str] = None) -> dict:
    """Заголовки для внешнего шлюза OpenCode Go (для local/DeepSeek — пусто)."""
    if config.llm_provider != "external":
        return {}
    if session_id is None:
        session_id = "ses_" + secrets.token_hex(32)
    return {
        "User-Agent": OPENCODE_USER_AGENT,
        "Accept": "application/json",
        "x-opencode-session": session_id,
        "x-opencode-session-id": session_id,
        "x-opencode-client": "cli",
        "x-opencode-project": "manager_services",
    }


def _probe_ttl() -> float:
    return max(0.0, get_settings_store().get_float("LLM_PROBE_CACHE_TTL", 15))


def _probe_key(config: AiConfig) -> tuple:
    return (
        config.llm_provider,
        config.llm_base_url,
        config.llm_model,
        bool(config.llm_api_key),
    )


def _do_probe(config: AiConfig, timeout: float) -> bool:
    try:
        if config.is_local:
            base = config.llm_base_url.rstrip("/")
            health_url = (
                base[:-3] + "/health" if base.endswith("/v1") else base + "/health"
            )
            req = urllib.request.Request(
                health_url, headers={"Accept": "application/json"}
            )
        else:
            if not config.llm_api_key:
                return False
            url = config.llm_base_url.rstrip("/") + "/models"
            req = urllib.request.Request(
                url,
                headers={
                    **build_headers(config),
                    "Authorization": "Bearer " + config.llm_api_key,
                },
            )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False
    except Exception:  # noqa: BLE001 — недоступность LLM это нормальная ситуация
        return False


def probe_llm(
    config: Optional[AiConfig] = None,
    timeout: float = 2.0,
    *,
    force: bool = False,
) -> bool:
    """Проверить доступность активной LLM (с TTL-кэшем).

    ``force=True`` — принудительно сходить в сеть (плагин llm_check).
    ``cached_llm_status`` — только последнее известное значение, без сети
    (для /metrics).
    """
    config = config or AiConfig()
    key = _probe_key(config)
    now = time.monotonic()
    ttl = _probe_ttl()
    if not force and ttl > 0:
        with _probe_lock:
            cached = _probe_cache.get(key)
        if cached is not None and now - cached[0] < ttl:
            return bool(cached[1])
    result = _do_probe(config, timeout)
    with _probe_lock:
        _probe_cache[key] = (time.monotonic(), bool(result))
    return result


def cached_llm_status(config: Optional[AiConfig] = None) -> Optional[bool]:
    """Последнее известное состояние LLM из кэша (без сетевого вызова)."""
    config = config or AiConfig()
    with _probe_lock:
        cached = _probe_cache.get(_probe_key(config))
    return bool(cached[1]) if cached is not None else None
