"""Общий экземпляр Jinja2-шаблонов, фильтры и i18n-контекст."""

from __future__ import annotations

from pathlib import Path

from fastapi.templating import Jinja2Templates

from .i18n import get_lang, js_dictionary, translate
from .serializers import fmt_dt

BASE_DIR = Path(__file__).resolve().parent


def _i18n_context(request) -> dict:
    """Контекст перевода для каждого шаблона: t, lang, i18n_js."""
    lang = get_lang(request)
    return {
        "lang": lang,
        "t": lambda text: translate(text, lang),
        "i18n_js": js_dictionary(lang),
    }


templates = Jinja2Templates(
    directory=str(BASE_DIR / "templates"),
    context_processors=[_i18n_context],
)
templates.env.filters["dt"] = fmt_dt

__all__ = ["BASE_DIR", "templates"]
