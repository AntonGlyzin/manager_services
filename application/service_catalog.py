"""Прикладной сервис управления каталогом сервисов (CRUD + процессы + аудит)."""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app_validation import RESERVED_SERVICE_NAMES, is_valid_service_name
from audit_log import log_audit
from db.models import Service
from db.repositories import ServiceRepository
from domain.errors import ConflictError, NotFoundError, ValidationError
from logscan import LOG_PARSERS
from runtime.service_control import (
    CONTROL_TYPES,
    normalize_control_type,
    validate_control_target,
)

from .knowledge import knowledge_info


class ServiceCatalog:
    """Варианты использования вокруг сервисов, зарегистрированных в консоли."""

    def __init__(
        self,
        session: AsyncSession,
        process_manager,
        *,
        audit=log_audit,
        logging_types=None,
    ) -> None:
        self.session = session
        self.repo = ServiceRepository(session)
        self.process_manager = process_manager
        self._audit = audit
        self._logging_types = LOG_PARSERS if logging_types is None else logging_types

    # --- валидация ---
    def _validate_fields(
        self, name: Optional[str], logging_type: Optional[str]
    ) -> None:
        """Проверить имя и тип логирования (доменные ошибки вместо HTTP)."""
        if name is not None:
            if not name.strip():
                raise ValidationError("имя сервиса не может быть пустым")
            if not is_valid_service_name(name.strip()):
                raise ValidationError(
                    "имя сервиса: латиница/цифры/._-, начинается с буквы или цифры, "
                    "длина до 64 символов"
                )
            if name.strip() in RESERVED_SERVICE_NAMES:
                raise ValidationError(
                    f"имя '{name.strip()}' зарезервировано для процесса консоли"
                )
        if logging_type is not None and logging_type not in self._logging_types:
            raise ValidationError(f"неизвестный тип логирования: {logging_type!r}")

    def _validate_mode_health(self, mode: str, health_url: str) -> None:
        """Проверить режим сервиса и URL health-check."""
        if mode not in ("managed", "external", "push"):
            raise ValidationError("режим сервиса: managed | external | push")
        url = (health_url or "").strip()
        if url and not (url.startswith("http://") or url.startswith("https://")):
            raise ValidationError("health_url должен начинаться с http:// или https://")
        if mode == "external" and not url:
            raise ValidationError("для внешнего сервиса укажите health_url")
        if mode == "push" and url:
            raise ValidationError("для push-сервиса health_url не нужен (он сам шлёт heartbeat)")

    def _validate_control(
        self, mode: str, control_type: str, control_target: str
    ) -> tuple[str, str]:
        """Проверить способ управления сервисом по имени службы/процесса."""
        ctype = normalize_control_type(control_type)
        if ctype not in CONTROL_TYPES:
            raise ValidationError(
                "тип управления: none | windows_service | systemd | pm2 | pid"
            )
        target = (control_target or "").strip()
        if mode != "push":
            if ctype != "none":
                raise ValidationError(
                    "управление сервисом доступно только для push-сервиса"
                )
            if target:
                raise ValidationError(
                    "control_target доступен только для push-сервиса с control_type"
                )
            return "none", ""
        if ctype == "none":
            if target:
                raise ValidationError("control_target указан без control_type")
            return "none", ""
        if ctype == "pid":
            if target:
                raise ValidationError(
                    "для control_type=pid control_target не используется "
                    "(PID берётся из heartbeat)"
                )
            return "pid", ""
        try:
            clean_target = validate_control_target(target)
        except ValueError as exc:
            raise ValidationError(
                f"для управления '{ctype}' укажите корректный control_target: {exc}"
            ) from exc
        return ctype, clean_target

    # --- чтение ---
    async def list(self) -> list[Service]:
        return await self.repo.list()

    async def get(self, service_id: int) -> Service:
        svc = await self.repo.get(service_id)
        if svc is None:
            raise NotFoundError("service not found")
        return svc

    @staticmethod
    def knowledge_info(service_name: str) -> dict:
        """Сведения о файлах знаний сервиса (для представления/API)."""
        return knowledge_info(service_name)

    # --- изменение ---
    async def create(
        self,
        *,
        name: str,
        source_path: str = "",
        logging_type: str = "python_logging",
        start_command: str = "",
        autostart: bool = False,
        mode: str = "managed",
        health_url: str = "",
        control_type: str = "none",
        control_target: str = "",
    ) -> Service:
        clean_name = name.strip()
        clean_mode = (mode or "managed").strip().lower()
        clean_health = (health_url or "").strip()
        self._validate_fields(clean_name, logging_type)
        self._validate_mode_health(clean_mode, clean_health)
        clean_control_type, clean_control_target = self._validate_control(
            clean_mode, control_type, control_target
        )
        if await self.repo.name_taken(clean_name):
            raise ConflictError(f"сервис '{clean_name}' уже существует")
        if clean_mode == "managed" or (
            clean_mode == "push" and clean_control_type == "pid"
        ):
            # для push+pid путь/команда нужны только для start/restart (adopt)
            clean_source = source_path.strip()
            clean_command = start_command.strip()
            clean_autostart = bool(autostart) if clean_mode == "managed" else False
        else:
            # путь к исходникам/команда/автозапуск относятся к managed или push+pid
            clean_source = ""
            clean_command = ""
            clean_autostart = False
        if clean_mode != "external":
            clean_health = ""
        svc = Service(
            name=clean_name,
            status="unknown",
            source_path=clean_source,
            logging_type=logging_type,
            start_command=clean_command,
            autostart=clean_autostart,
            mode=clean_mode,
            health_url=clean_health,
            control_type=clean_control_type,
            control_target=clean_control_target,
        )
        svc = await self.repo.create(svc)
        if svc.mode == "managed":
            await asyncio.to_thread(
                self.process_manager.register_service,
                svc.name,
                svc.source_path or "",
                svc.start_command or "",
                bool(svc.autostart),
            )
        self._audit(
            "service.create",
            service=svc.name,
            source_path=svc.source_path,
            start_command=svc.start_command,
            mode=svc.mode,
            health_url=svc.health_url,
            control_type=svc.control_type,
            control_target=svc.control_target,
        )
        return svc

    async def update(
        self,
        service_id: int,
        *,
        name: Optional[str] = None,
        source_path: Optional[str] = None,
        logging_type: Optional[str] = None,
        start_command: Optional[str] = None,
        autostart: Optional[bool] = None,
        mode: Optional[str] = None,
        health_url: Optional[str] = None,
        control_type: Optional[str] = None,
        control_target: Optional[str] = None,
    ) -> Service:
        """Частичное обновление сервиса (включая режим и способ управления)."""
        svc = await self.get(service_id)
        self._validate_fields(name, logging_type)
        old_name = svc.name
        old_mode = (svc.mode or "managed").strip().lower()
        new_mode = (
            mode.strip().lower() if mode is not None else old_mode
        )
        old_control_type = normalize_control_type(svc.control_type or "none")
        old_control_target = svc.control_target or ""
        if new_mode == "push":
            if control_type is None:
                new_control_type = (
                    old_control_type if old_mode == "push" else "none"
                )
            else:
                new_control_type = normalize_control_type(control_type)
            if new_control_type in ("none", "pid"):
                new_control_target = ""
            elif control_target is None:
                new_control_target = (
                    old_control_target if old_mode == "push" else ""
                )
            else:
                new_control_target = control_target.strip()
            new_control_type, new_control_target = self._validate_control(
                new_mode, new_control_type, new_control_target
            )
        else:
            if control_type is not None and normalize_control_type(control_type) != "none":
                raise ValidationError(
                    "управление сервисом доступно только для push-сервиса"
                )
            if (control_target or "").strip():
                raise ValidationError(
                    "control_target доступен только для push-сервиса с control_type"
                )
            new_control_type, new_control_target = "none", ""
        if new_mode == "external":
            new_health = (
                health_url.strip() if health_url is not None else (svc.health_url or "")
            )
        else:
            new_health = ""
            # явный health_url для не-external режима — ошибка валидации
            if health_url is not None and health_url.strip():
                new_health = health_url.strip()
        self._validate_mode_health(new_mode, new_health)
        if new_mode != "external":
            new_health = ""
        if name is not None:
            new_name = name.strip()
            if new_name != svc.name:
                if await self.repo.name_taken(new_name, exclude_id=svc.id):
                    raise ConflictError(f"сервис '{new_name}' уже существует")
                svc.name = new_name
        if new_mode == "managed":
            if source_path is not None:
                svc.source_path = source_path.strip()
            if logging_type is not None:
                svc.logging_type = logging_type
            if start_command is not None:
                svc.start_command = start_command.strip()
            if autostart is not None:
                svc.autostart = bool(autostart)
        elif new_mode == "push" and new_control_type == "pid":
            # push+pid: команда запуска нужна только для start/restart (adopt)
            if source_path is not None:
                svc.source_path = source_path.strip()
            if start_command is not None:
                svc.start_command = start_command.strip()
            if logging_type is not None:
                svc.logging_type = logging_type
            svc.autostart = False
        else:
            # у external/push без pid не храним путь, команду и автозапуск
            svc.source_path = ""
            svc.start_command = ""
            svc.autostart = False
            if logging_type is not None:
                svc.logging_type = logging_type
        svc.mode = new_mode
        svc.health_url = new_health
        svc.control_type = new_control_type
        svc.control_target = new_control_target
        svc = await self.repo.save(svc)
        if old_name != svc.name or old_mode != "managed":
            await asyncio.to_thread(self.process_manager.unregister_service, old_name)
        if svc.mode == "managed":
            await asyncio.to_thread(
                self.process_manager.register_service,
                svc.name,
                svc.source_path or "",
                svc.start_command or "",
                bool(svc.autostart),
            )
        self._audit(
            "service.update",
            service=svc.name,
            old_name=old_name,
            source_path=svc.source_path,
            start_command=svc.start_command,
            autostart=bool(svc.autostart),
            mode=svc.mode,
            health_url=svc.health_url,
            control_type=svc.control_type,
            control_target=svc.control_target,
        )
        return svc

    async def delete(self, service_id: int) -> dict[str, Any]:
        svc = await self.get(service_id)
        deleted_name = svc.name
        await self.repo.delete_with_related(svc)
        await asyncio.to_thread(self.process_manager.unregister_service, deleted_name)
        self._audit("service.delete", service=deleted_name, service_id=service_id)
        return {"deleted": service_id, "name": deleted_name}
