"""Тесты фейковых сервисов и маршрутизации логов по уровням (WARNING → out.log)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from runtime.process import ManagedProcess, SUPERVISOR_DIR

FAKE_DIR = Path(__file__).resolve().parent / "fake_services"


def _run_script(script: str, tmp_path: Path, name: str, *, timeout: float = 10.0):
    proc = ManagedProcess(
        name=name,
        title=name,
        command=[sys.executable, str(FAKE_DIR / script)],
        cwd=FAKE_DIR,
        env={"PYTHONPATH": str(SUPERVISOR_DIR), "SERVICE_NAME": name},
        out_log=tmp_path / f"{name}.out.log",
        err_log=tmp_path / f"{name}.err.log",
    )
    assert proc.start() is True, proc.last_error
    return proc


def _read_records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            records.append(json.loads(line))
    return records


def test_warning_goes_to_out_log_and_error_to_err_log(tmp_path: Path):
    proc = _run_script("fake_warning.py", tmp_path, "fake_warning")
    try:
        deadline = time.time() + 10
        while proc.is_running() and time.time() < deadline:
            time.sleep(0.05)
    finally:
        proc.stop()
    out_records = _read_records(tmp_path / "fake_warning.out.log")
    err_records = _read_records(tmp_path / "fake_warning.err.log")
    out_levels = {rec["level"] for rec in out_records}
    err_levels = {rec["level"] for rec in err_records}
    assert {"INFO", "WARNING"} <= out_levels
    assert "ERROR" in err_levels and "CRITICAL" in err_levels
    assert "WARNING" not in err_levels and "INFO" not in err_levels
    warning_records = [r for r in out_records if r["level"] == "WARNING"]
    assert warning_records and all(r["stream"] == "stderr" for r in warning_records)
    # out.log содержит валидный JSONL
    assert all("ts" in r and "msg" in r and r["service"] == "fake_warning" for r in out_records)


def test_crashing_fake_service_produces_error_logs(tmp_path: Path):
    proc = _run_script("fake_crash.py", tmp_path, "fake_crash")
    deadline = time.time() + 10
    while proc.is_running() and time.time() < deadline:
        time.sleep(0.05)
    status = proc.status()
    assert status["status"] == "errored"
    assert "кодом" in status["error"]
    out_records = _read_records(tmp_path / "fake_crash.out.log")
    err_records = _read_records(tmp_path / "fake_crash.err.log")
    assert any(r["level"] == "INFO" for r in out_records)
    assert any(r["level"] == "CRITICAL" for r in err_records)
    # строки трейсбека наследуют ERROR и остаются в err.log
    assert any("ZeroDivisionError" in r["msg"] and r["level"] == "ERROR" for r in err_records)
