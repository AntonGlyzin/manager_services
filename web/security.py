"""Безопасность веб-контура и общие HTTP-middleware.

- Host допускается только loopback (+ ``APP_ALLOWED_HOSTS`` и testserver);
- для изменяющих запросов Origin/Sec-Fetch-Site должны быть своими;
- если задан ``APP_TOKEN`` — требуется Bearer/X-API-Token/cookie (или форма
  входа для HTML-страниц).
"""

from __future__ import annotations

import hmac
import time
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app_config import get_settings_store
from app_validation import (
    allowed_host_names,
    extract_request_token,
    host_allowed,
)

# Пути, доступные без токена (liveness и форма входа).
PUBLIC_PATHS = {"/health", "/login", "/logout"}
# Служебные пути, которые не учитываем в HTTP-метриках.
MONITORING_PATHS = {
    "/health",
    "/ready",
    "/stats",
    "/metrics",
    "/docs",
    "/redoc",
    "/openapi.json",
}


def auth_token() -> str:
    """Токен доступа к веб-консоли (пусто — на loopback без авторизации)."""
    return get_settings_store().get("APP_TOKEN", "").strip()


def request_is_authenticated(request: Request) -> bool:
    """Проверить токен из Authorization/X-API-Token/cookie (compare_digest)."""
    expected = auth_token()
    if not expected:
        return True
    provided = extract_request_token(
        request.headers.get("authorization"),
        request.headers.get("x-api-token"),
        request.cookies.get("app_token"),
    )
    if not provided:
        return False
    return hmac.compare_digest(provided, expected)


def origin_allowed(origin: str) -> bool:
    """Разрешён ли Origin для изменяющего запроса (защита от CSRF)."""
    try:
        host = urlsplit(origin).hostname or ""
    except ValueError:
        return False
    return host.lower() in allowed_host_names()


def install_middlewares(app: FastAPI, metrics) -> None:
    """Подключить middleware метрик и проверки безопасности."""

    @app.middleware("http")
    async def measure_latency(request: Request, call_next):
        """Измерять время и ошибки всех запросов, кроме служебных."""
        if request.url.path in MONITORING_PATHS:
            return await call_next(request)
        start = time.perf_counter()
        try:
            response = await call_next(request)
            metrics.observe(time.perf_counter() - start, error=response.status_code >= 500)
            return response
        except Exception:
            metrics.observe(time.perf_counter() - start, error=True)
            raise

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        """Проверить Host/Origin и токен доступа (DNS rebinding/CSRF)."""
        if not host_allowed(request.headers.get("host", "")):
            return JSONResponse(status_code=400, content={"detail": "invalid host header"})

        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and not origin_allowed(origin):
                return JSONResponse(status_code=403, content={"detail": "origin not allowed"})
            fetch_site = request.headers.get("sec-fetch-site")
            if fetch_site and fetch_site not in ("same-origin", "none"):
                return JSONResponse(
                    status_code=403, content={"detail": "cross-site request blocked"}
                )

        expected = auth_token()
        path = request.url.path
        if expected and path not in PUBLIC_PATHS and not path.startswith("/lang/"):
            if not request_is_authenticated(request):
                wants_html = (
                    request.method in ("GET", "HEAD")
                    and not path.startswith("/api/")
                    and "text/html" in request.headers.get("accept", "")
                )
                if wants_html:
                    target = path + (("?" + request.url.query) if request.url.query else "")
                    return RedirectResponse(
                        url="/login?next=" + quote(target, safe="/"), status_code=303
                    )
                return JSONResponse(
                    status_code=401,
                    content={"detail": "authentication required"},
                    headers={"WWW-Authenticate": 'Basic realm="manager_services"'},
                )
        return await call_next(request)
