"""Вход по токену ``APP_TOKEN`` (форма, cookie, выход)."""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app_validation import safe_next_url
from audit_log import log_audit
from web.i18n import COOKIE_NAME, normalize_lang
from web.security import auth_token
from web.templating import templates

router = APIRouter()


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, next: str = "/"):
    """Форма входа по APP_TOKEN (если токен не задан — редирект на дашборд)."""
    if not auth_token():
        return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse(
        request, "login.html", {"next": safe_next_url(next), "error": None}
    )


@router.post("/login")
async def login_submit(request: Request):
    """Проверить токен и установить HttpOnly/SameSite=Strict cookie."""
    form = await request.form()
    provided = str(form.get("token", ""))
    next_url = safe_next_url(str(form.get("next", "/")))
    expected = auth_token()
    client_host = request.client.host if request.client else None
    if expected and hmac.compare_digest(provided, expected):
        log_audit("auth.login", source=client_host)
        response = RedirectResponse(url=next_url, status_code=303)
        response.set_cookie(
            "app_token",
            expected,
            httponly=True,
            samesite="strict",
            path="/",
            max_age=7 * 24 * 3600,
        )
        return response
    log_audit("auth.login_failed", source=client_host)
    return templates.TemplateResponse(
        request,
        "login.html",
        {"next": next_url, "error": "Неверный токен"},
        status_code=401,
    )


@router.get("/logout")
async def logout():
    """Выйти: удалить cookie и вернуться на форму входа."""
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie("app_token", path="/")
    return response


@router.get("/lang/{code}")
async def set_language(code: str, next: str = "/"):
    """Переключить язык интерфейса (cookie lang) и вернуться на страницу."""
    safe_lang = normalize_lang(code)
    response = RedirectResponse(url=safe_next_url(next), status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        safe_lang,
        max_age=365 * 24 * 3600,
        samesite="lax",
        path="/",
    )
    return response
