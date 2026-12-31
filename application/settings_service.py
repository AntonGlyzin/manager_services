"""Прикладной сервис настроек: чтение для UI, валидация и применение изменений."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, Dict, List, Mapping, Optional

from app_config import (
    DEFAULTS,
    get_settings_store,
    read_api_key,
    read_deepseek_api_key,
    saved_models,
)
from audit_log import log_audit
from plugins.rag_index import RagIndexPlugin
from rag.cache import invalidate_cache
from rag.config import RagConfig
from rag.pipeline import RagPipeline
from settings.schema import (
    HIDDEN_FROM_PAYLOAD_KEYS,
    INDEX_AFFECTING_KEYS,
    build_settings_groups,
    normalize_updates,
    validate_context_budget,
)
from settings.store import SettingsStore

from .jobs import JobConflict, JobManager, jobs as default_jobs
from .plugin_context import build_plugin_context


class SettingsService:
    """Чтение настроек для API/страницы /settings и их применение."""

    def __init__(
        self,
        store: Optional[SettingsStore] = None,
        process_manager=None,
        job_manager: Optional[JobManager] = None,
        *,
        audit=log_audit,
        invalidate_rag: Callable[[], None] = invalidate_cache,
        read_api_key_fn: Callable[[], str] = read_api_key,
        read_deepseek_api_key_fn: Callable[[], str] = read_deepseek_api_key,
        saved_models_fn: Callable[[], List[str]] = saved_models,
        rag_config_factory: Callable[[], RagConfig] = RagConfig,
        rag_pipeline_factory: Callable[[RagConfig], RagPipeline] = RagPipeline,
    ) -> None:
        self.store = store if store is not None else get_settings_store()
        self.process_manager = process_manager
        self.job_manager = job_manager if job_manager is not None else default_jobs
        self._audit = audit
        self._invalidate_rag = invalidate_rag
        self._read_api_key = read_api_key_fn
        self._read_deepseek_api_key = read_deepseek_api_key_fn
        self._saved_models = saved_models_fn
        self._rag_config_factory = rag_config_factory
        self._rag_pipeline_factory = rag_pipeline_factory

    # --- чтение ---
    @property
    def auth_token(self) -> str:
        """Токен доступа к веб-консоли (пусто — без авторизации)."""
        return self.store.get("APP_TOKEN", "").strip()

    def groups(self) -> List[dict]:
        """Описание групп/полей формы /settings из единой схемы."""
        return build_settings_groups(self.store.get)

    def rag_status(self) -> dict:
        """Сведения об индексе RAG (или ошибка, если его нет)."""
        try:
            config = self._rag_config_factory()
            return self._rag_pipeline_factory(config).index_meta()
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}

    def payload(self) -> dict:
        """Текущие настройки для формы (без раскрытия секретов)."""
        flat: Dict[str, str] = {}
        for key in DEFAULTS:
            if key in HIDDEN_FROM_PAYLOAD_KEYS:
                continue
            flat[key] = self.store.get(key)
        api_key = self._read_api_key()
        source = "none"
        if self.store.get("LLM_EXTERNAL_API_KEY").strip():
            source = "env"
        elif api_key:
            source = "token_file"
        return {
            "settings": flat,
            "llm_models": self._saved_models(),
            "llm_api_key_set": bool(api_key),
            "llm_api_key_source": source,
            "llm_deepseek_api_key_set": bool(self._read_deepseek_api_key()),
            "telegram_bot_token_set": bool(
                self.store.get("TELEGRAM_BOT_TOKEN", "").strip()
            ),
            "auth_enabled": bool(self.auth_token),
            "index_affecting_keys": list(INDEX_AFFECTING_KEYS),
            "llm_provider": self.store.get("LLM_PROVIDER", "external"),
            "rag_index": self.rag_status(),
        }

    # --- изменение ---
    def _normalize_updates(
        self,
        raw_settings: Mapping[str, Any],
        *,
        llm_models: Optional[List[str]],
        llm_api_key: Optional[str],
        clear_api_key: bool,
        llm_deepseek_api_key: Optional[str],
        clear_deepseek_api_key: bool,
        telegram_bot_token: Optional[str] = None,
        clear_telegram_bot_token: bool = False,
    ) -> tuple[Dict[str, str], Optional[str]]:
        """Собрать словарь обновлений и действие с API-ключами (как раньше)."""
        updates = normalize_updates(raw_settings, lambda key: self.store.get(key, ""))
        if llm_models is not None:
            models = [str(m).strip() for m in llm_models if str(m).strip()]
            deduped: List[str] = []
            for item in models:
                if item not in deduped:
                    deduped.append(item)
            updates["LLM_MODELS"] = json.dumps(deduped, ensure_ascii=False)

        api_key_actions: List[str] = []
        if clear_api_key:
            updates["LLM_EXTERNAL_API_KEY"] = ""
            api_key_actions.append("external:clear")
        elif llm_api_key is not None and llm_api_key.strip():
            updates["LLM_EXTERNAL_API_KEY"] = llm_api_key.strip()
            api_key_actions.append("external:set")
        if clear_deepseek_api_key:
            updates["LLM_DEEPSEEK_API_KEY"] = ""
            api_key_actions.append("deepseek:clear")
        elif llm_deepseek_api_key is not None and llm_deepseek_api_key.strip():
            updates["LLM_DEEPSEEK_API_KEY"] = llm_deepseek_api_key.strip()
            api_key_actions.append("deepseek:set")
        if clear_telegram_bot_token:
            updates["TELEGRAM_BOT_TOKEN"] = ""
            api_key_actions.append("telegram:clear")
        elif telegram_bot_token is not None and telegram_bot_token.strip():
            updates["TELEGRAM_BOT_TOKEN"] = telegram_bot_token.strip()
            api_key_actions.append("telegram:set")
        api_key_action = ", ".join(api_key_actions) or None
        return updates, api_key_action

    def _validate_budget(self, updates: Mapping[str, str]) -> None:
        """Проверить бюджет контекста для локальной LLM."""
        provider = str(
            updates.get("LLM_PROVIDER", self.store.get("LLM_PROVIDER", "external"))
        ).strip().lower()
        if provider != "local":
            return

        def _val_int(key: str, default: int) -> int:
            raw = updates.get(key, self.store.get(key, str(default)))
            try:
                return int(raw)
            except (TypeError, ValueError):
                return default

        validate_context_budget(
            provider,
            _val_int("LLAMA_CONTEXT", 4096),
            _val_int("LLM_MAX_OUTPUT_TOKENS", 1024),
            _val_int("LLM_MAX_PROMPT_TOKENS", 0),
        )

    def _start_reindex(self) -> Optional[dict]:
        """Запустить фоновую переиндексацию RAG (или вернуть активную задачу)."""
        plugin_cls = RagIndexPlugin
        try:
            ctx = build_plugin_context(self.process_manager)
            plugin = plugin_cls()
            return self.job_manager.submit(
                plugin_cls.name,
                plugin_cls.title,
                lambda progress: plugin.run(ctx, {}, progress),
                lock_key=plugin_cls.lock_key_for({}),
            )
        except JobConflict as exc:
            return exc.active_job.to_dict()

    async def update(
        self,
        *,
        settings: Mapping[str, Any],
        llm_models: Optional[List[str]] = None,
        llm_api_key: Optional[str] = None,
        clear_api_key: bool = False,
        llm_deepseek_api_key: Optional[str] = None,
        clear_deepseek_api_key: bool = False,
        telegram_bot_token: Optional[str] = None,
        clear_telegram_bot_token: bool = False,
    ) -> dict:
        """Сохранить настройки в ``.env``, применить и перезапустить AI Worker."""
        updates, api_key_action = self._normalize_updates(
            settings,
            llm_models=llm_models,
            llm_api_key=llm_api_key,
            clear_api_key=clear_api_key,
            llm_deepseek_api_key=llm_deepseek_api_key,
            clear_deepseek_api_key=clear_deepseek_api_key,
            telegram_bot_token=telegram_bot_token,
            clear_telegram_bot_token=clear_telegram_bot_token,
        )
        self._validate_budget(updates)

        old_embed = self._rag_config_factory().embed_model
        changed = self.store.save(updates, ordered_keys=DEFAULTS.keys())
        self._invalidate_rag()
        manager = self.process_manager
        if manager is not None:
            manager.refresh_llm_process()
            restart = await asyncio.to_thread(manager.restart_ai_worker)
        else:
            restart = {"ok": False, "detail": "process_manager не настроен"}

        reindex_job: Optional[dict] = None
        index_changed = [k for k in changed if k in INDEX_AFFECTING_KEYS]
        if index_changed:
            reindex_job = self._start_reindex()

        self._audit(
            "settings.update",
            changed=changed,
            llm_models_changed="LLM_MODELS" in updates,
            api_key=api_key_action,
            restart_ok=bool(
                isinstance(restart, dict)
                and (restart.get("ok") or restart.get("status") == "online")
            ),
            reindex_job_id=(
                (reindex_job or {}).get("id") if isinstance(reindex_job, dict) else None
            ),
        )
        return {
            "changed": changed,
            "settings": self.payload(),
            "restart_worker": restart,
            "reindex_job": reindex_job,
            "embed_model_changed": self._rag_config_factory().embed_model != old_embed,
        }

    async def send_telegram_test(self) -> dict:
        """Отправить тестовое сообщение с текущими токеном/chat_id."""
        from .notifications import TelegramNotifier

        notifier = TelegramNotifier(self.store)
        return await asyncio.to_thread(notifier.send_test)
