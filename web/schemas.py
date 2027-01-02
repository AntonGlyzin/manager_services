"""Pydantic-схемы запросов REST API (презентационный слой)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ServiceCreate(BaseModel):
    """Тело запроса на создание сервиса."""

    name: str = Field(..., min_length=1, max_length=64)
    source_path: str = Field("", description="Путь к файлу или каталогу исходников")
    logging_type: str = Field("python_logging", description="Тип логирования")
    start_command: str = Field(
        "", description="Команда запуска (необязательно; по умолчанию python main.py)"
    )
    autostart: bool = Field(False, description="Запускать вместе с веб-приложением")
    mode: str = Field("managed", description="managed | external | push")
    health_url: str = Field("", description="URL health-check для внешнего сервиса")
    control_type: str = Field(
        "none",
        description="Управление push-сервисом: none | windows_service | systemd | pm2",
    )
    control_target: str = Field(
        "", description="Имя Windows-службы / systemd unit / процесса pm2"
    )


class ServiceUpdate(BaseModel):
    """Тело запроса на редактирование сервиса (частичное обновление)."""

    name: Optional[str] = Field(None, min_length=1, max_length=64)
    source_path: Optional[str] = None
    logging_type: Optional[str] = None
    start_command: Optional[str] = None
    autostart: Optional[bool] = None
    mode: Optional[str] = None
    health_url: Optional[str] = None
    control_type: Optional[str] = None
    control_target: Optional[str] = None


class PluginRunRequest(BaseModel):
    """Параметры запуска плагина (произвольный JSON)."""

    params: Dict[str, Any] = Field(default_factory=dict)


class ToolRunRequest(BaseModel):
    """Параметры ручного запуска инструмента агента."""

    params: Dict[str, Any] = Field(default_factory=dict)


class SettingsUpdate(BaseModel):
    """Тело запроса сохранения настроек."""

    settings: Dict[str, Any] = Field(default_factory=dict)
    llm_models: Optional[List[str]] = None
    llm_api_key: Optional[str] = None
    clear_api_key: bool = False
    llm_deepseek_api_key: Optional[str] = None
    clear_deepseek_api_key: bool = False
    telegram_bot_token: Optional[str] = None
    clear_telegram_bot_token: bool = False


class IncidentCreate(BaseModel):
    """Тело запроса на создание инцидента."""

    service_name: str = Field(..., description="Имя сервиса, например svc_payments")
    summary: str = Field(..., min_length=3, description="Текст инцидента")


class TestIncidentCreate(BaseModel):
    """Тело запроса на создание тестового инцидента (сценарий и/или сводка)."""

    preset: Optional[str] = Field(
        None, description="Ключ базового сценария (gateway_timeout, brute_force, ...)"
    )
    service_name: Optional[str] = Field(
        None, description="Сервис (необязательно; по умолчанию — сервис сценария)"
    )
    summary: Optional[str] = Field(
        None, description="Своя сводка (необязательно; по умолчанию — сводка сценария)"
    )
