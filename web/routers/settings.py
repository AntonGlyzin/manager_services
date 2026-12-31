"""REST API настроек LLM/RAG."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from application.settings_service import SettingsService
from web.deps import get_settings_service
from web.schemas import SettingsUpdate

router = APIRouter()


@router.get("/api/settings")
async def api_get_settings(
    service: SettingsService = Depends(get_settings_service),
):
    """Получить редактируемые настройки LLM/RAG и статус индекса."""
    return service.payload()


@router.put("/api/settings")
async def api_put_settings(
    payload: SettingsUpdate,
    service: SettingsService = Depends(get_settings_service),
):
    """Сохранить настройки в ``.env``, применить и перезапустить AI Worker."""
    return await service.update(
        settings=payload.settings,
        llm_models=payload.llm_models,
        llm_api_key=payload.llm_api_key,
        clear_api_key=payload.clear_api_key,
        llm_deepseek_api_key=payload.llm_deepseek_api_key,
        clear_deepseek_api_key=payload.clear_deepseek_api_key,
        telegram_bot_token=payload.telegram_bot_token,
        clear_telegram_bot_token=payload.clear_telegram_bot_token,
    )


@router.post("/api/telegram/test")
async def api_telegram_test(
    service: SettingsService = Depends(get_settings_service),
):
    """Отправить тестовое сообщение в Telegram (проверка настроек)."""
    return await service.send_telegram_test()
