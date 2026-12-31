"""Преобразование доменных исключений в HTTP-ответы FastAPI."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from domain.errors import (
    ConflictError,
    DomainError,
    NotFoundError,
    ValidationError,
)


def _payload(message: Any) -> dict:
    return {"detail": message}


def install_exception_handlers(app: FastAPI) -> None:
    """Зарегистрировать обработчики доменных ошибок (контракт ``detail``)."""

    @app.exception_handler(ValidationError)
    async def _validation(_request: Request, exc: ValidationError) -> JSONResponse:
        return JSONResponse(status_code=400, content=_payload(str(exc)))

    @app.exception_handler(NotFoundError)
    async def _not_found(_request: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content=_payload(str(exc)))

    @app.exception_handler(ConflictError)
    async def _conflict(_request: Request, exc: ConflictError) -> JSONResponse:
        detail = exc.detail if exc.detail is not None else str(exc)
        return JSONResponse(status_code=409, content=_payload(detail))

    @app.exception_handler(DomainError)
    async def _domain(_request: Request, exc: DomainError) -> JSONResponse:
        detail = exc.detail if exc.detail is not None else str(exc)
        return JSONResponse(status_code=500, content=_payload(detail))
