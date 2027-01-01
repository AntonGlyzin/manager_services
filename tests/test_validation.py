"""Тесты валидации имён/путей, Host/токена и безопасных редиректов."""

from __future__ import annotations

from pathlib import Path

import pytest

from app_validation import (
    extract_request_token,
    host_allowed,
    is_valid_service_name,
    safe_log_path,
    safe_next_url,
)


def test_service_name_validation():
    assert is_valid_service_name("sAuth")
    assert is_valid_service_name("svc_auth-1.2")
    assert not is_valid_service_name("")
    assert not is_valid_service_name("../evil")
    assert not is_valid_service_name("a/b")
    assert not is_valid_service_name("a\\b")
    assert not is_valid_service_name("-bad")
    assert not is_valid_service_name("x" * 65)


def test_safe_log_path_blocks_traversal(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    path = safe_log_path(logs, "svc_ok", "err")
    assert path.parent == logs.resolve() and path.name == "svc_ok.err.log"
    snapshot = safe_log_path(logs, "svc_ok", "snapshot")
    assert snapshot.name == "svc_ok.snapshot.log"
    with pytest.raises(ValueError):
        safe_log_path(logs, "../evil", "out")
    with pytest.raises(ValueError):
        safe_log_path(logs, "svc_ok", "bad")


def test_host_allowed_gating(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("APP_TESTING", raising=False)
    monkeypatch.delenv("APP_ALLOWED_HOSTS", raising=False)
    assert host_allowed("127.0.0.1:8000")
    assert host_allowed("localhost:8000")
    assert host_allowed("[::1]:8000")
    assert not host_allowed("testserver")
    assert not host_allowed("evil.example")
    monkeypatch.setenv("APP_ENV", "test")
    assert host_allowed("testserver")


def test_token_extraction_and_next_url():
    assert extract_request_token("Bearer abc", None, None) == "abc"
    assert extract_request_token("Basic dXNlcjp0b2tlbg==", None, None) == "token"
    assert extract_request_token(None, "xyz", None) == "xyz"
    assert extract_request_token(None, None, "cookie") == "cookie"
    assert extract_request_token(None, None, None) is None
    assert safe_next_url("/plugins?x=1") == "/plugins?x=1"
    assert safe_next_url("//evil.example") == "/"
    assert safe_next_url("https://evil.example") == "/"
