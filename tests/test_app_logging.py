"""Тесты ротируемого логирования FastAPI/uvicorn менеджера."""

from __future__ import annotations

import logging

from app_logging import (
    is_manager_logging_configured,
    setup_manager_logging,
    teardown_manager_logging,
)


def test_manager_logging_writes_uvicorn_and_app_logs_with_rotation(tmp_path):
    log_path = tmp_path / "manager.log"
    try:
        result = setup_manager_logging(
            "INFO",
            log_path=log_path,
            max_bytes=300,
            backup_count=2,
            console=False,
            force=True,
        )
        assert result == log_path
        assert is_manager_logging_configured()
        uvicorn_access = logging.getLogger("uvicorn.access")
        root_logger = logging.getLogger("web.test")
        for i in range(40):
            uvicorn_access.info("request %d %s", i, "x" * 40)
        root_logger.warning("app warning")
    finally:
        teardown_manager_logging()

    assert log_path.exists()
    assert (tmp_path / "manager.log.1").exists()
    assert not (tmp_path / "manager.log.3").exists()
    combined = log_path.read_text(encoding="utf-8") + (
        (tmp_path / "manager.log.1").read_text(encoding="utf-8")
        if (tmp_path / "manager.log.1").exists()
        else ""
    )
    assert "app warning" in combined
    assert "uvicorn.access" in combined


def test_manager_logging_is_idempotent(tmp_path):
    log_path = tmp_path / "manager.log"
    try:
        setup_manager_logging(
            "INFO", log_path=log_path, console=False, force=True
        )
        root = logging.getLogger()
        count = len(root.handlers)
        again = setup_manager_logging("DEBUG", log_path=log_path, console=False)
        assert again == log_path
        assert len(root.handlers) == count
    finally:
        teardown_manager_logging()
