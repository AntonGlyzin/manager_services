"""Внедряется в каждый сервис при старте через PYTHONPATH.

Договорённость проекта:

    сервисы пишут PLAIN-TEXT в консоль;
    за структуру отвечает слой супервизора.

Этот модуль автоматически импортируется CPython при старте интерпретатора
(модуль `site` ищет модуль с именем `sitecustomize` на sys.path). Так как мы
добавляем каталог этого файла в PYTHONPATH для каждого сервиса, код ниже
выполняется ДО кода сервиса -- БЕЗ правки самих сервисов.

Что он делает:

1. Оборачивает sys.stdout / sys.stderr JSON-писателем, поэтому каждая
   plain-text строка сервиса превращается в одну структурированную
   JSON-запись (JSONL). Так мы «добавляем порядок / JSON» поверх plain-text.
2. Помечает каждую запись полями ts / level / service / pid / stream / msg.
3. Ставит таймер дампа потоков через faulthandler (на Windows нет SIGUSR1,
   поэтому используем таймер, а не сигнал).
4. Логирует необработанные исключения как структурированные записи.

Задайте SERVICE_NAME в окружении (это делает pm2), чтобы пометить записи.
"""

from __future__ import annotations

import atexit
import faulthandler
import json
import os
import re
import sys
import traceback
from datetime import datetime
from pathlib import Path

_INSTALLED = False

# ---------------------------------------------------------------------------
# где что лежит
# ---------------------------------------------------------------------------
# этот файл: <проект>/supervisor/sitecustomize.py
PROJECT_ROOT = Path(
    os.environ.get("PROJECT_ROOT")
    or Path(__file__).resolve().parent.parent
)
DUMPS_DIR = PROJECT_ROOT / "logs" / "dumps"

# ---------------------------------------------------------------------------
# определение уровня: сервисы печатают plain-text, уровень выводим из текста.
# Сопоставление по границам слов, чтобы "information" не ловилось как "INFO".
# Побеждает САМЫЙ РАННИЙ совпавший токен (поэтому ведущий "WARNING" важнее
# более позднего "failed" в той же строке); при равенстве позиции — по важности.
# ---------------------------------------------------------------------------
_LEVEL_MAP = {
    "CRITICAL": "CRITICAL", "FATAL": "CRITICAL",
    "ERROR": "ERROR", "ERR": "ERROR", "EXCEPTION": "ERROR",
    "FAIL": "ERROR", "FAILED": "ERROR", "TRACEBACK": "ERROR",
    "WARNING": "WARNING", "WARN": "WARNING",
    "INFO": "INFO", "NOTICE": "INFO",
    "DEBUG": "DEBUG", "TRACE": "DEBUG",
}
_SEVERITY = {"CRITICAL": 0, "ERROR": 1, "WARNING": 2, "INFO": 3, "DEBUG": 4}
_TOKEN_RE = re.compile(
    r"\b(" + "|".join(sorted(_LEVEL_MAP, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)


def _service_name() -> str:
    """Имя сервиса из SERVICE_NAME, иначе из argv[0], иначе 'unknown'."""
    name = os.environ.get("SERVICE_NAME")
    if name:
        return name
    try:
        if sys.argv and sys.argv[0]:
            return Path(sys.argv[0]).stem
    except Exception:
        pass
    return "unknown"


_TIMESTAMP_RE = re.compile(r"^\d{4}[-/]\d{2}[-/]\d{2}")


def _guess_level(line: str, stream: str, prev_level: str = "") -> str:
    """Вывести уровень из текста строки (или дефолт по потоку).

    Строки продолжения (отступы/трейсбек после ERROR) наследуют уровень
    предыдущей записи потока, если не начинаются с новой метки времени.
    """
    matches = list(_TOKEN_RE.finditer(line))
    if matches:
        best = min(
            matches,
            key=lambda m: (m.start(), _SEVERITY[_LEVEL_MAP[m.group(1).upper()]]),
        )
        return _LEVEL_MAP[best.group(1).upper()]
    if (
        stream == "stderr"
        and prev_level in ("ERROR", "CRITICAL")
        and (line[:1].isspace() or not _TIMESTAMP_RE.match(line))
    ):
        return prev_level
    # нет явного токена: stdout считаем INFO, stderr — WARNING
    return "INFO" if stream == "stdout" else "WARNING"


def _now_iso() -> str:
    """Текущее время с часовым поясом, миллисекундная точность."""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


# ---------------------------------------------------------------------------
# JSON-писатель построчно
# ---------------------------------------------------------------------------
class _JsonLineWriter:
    """Буферизует текст и выдаёт одну JSON-запись на строку в реальный поток.

    Поток ошибок (stderr) разделяется по уровню: WARNING/INFO/DEBUG пишутся
    в основной out-поток (чтобы err.log не разрастался), а ERROR/CRITICAL —
    в err-поток. Поле ``stream`` сохраняет исходный поток сервиса.
    """

    def __init__(self, stream, stream_name: str, service: str, out_stream=None):
        self._stream = stream
        self._out_stream = out_stream
        self._stream_name = stream_name
        self._service = service
        self._pid = os.getpid()
        self._buf = ""
        self._last_level = ""

    def write(self, data):
        if not isinstance(data, str):
            data = str(data)
        self._buf += data
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._emit(line)
        return len(data)

    def _emit(self, line: str) -> None:
        line = line.rstrip("\r")
        if not line:
            return
        level = _guess_level(line, self._stream_name, self._last_level)
        self._last_level = level
        record = {
            "ts": _now_iso(),
            "level": level,
            "service": self._service,
            "pid": self._pid,
            "stream": self._stream_name,
            "msg": line,
        }
        target = self._stream
        if (
            self._stream_name == "stderr"
            and level not in ("ERROR", "CRITICAL")
            and self._out_stream is not None
        ):
            target = self._out_stream
        target.write(json.dumps(record, ensure_ascii=False) + "\n")
        target.flush()

    def flush(self) -> None:
        if self._buf:
            self._emit(self._buf)
            self._buf = ""
        self._stream.flush()
        if self._out_stream is not None and self._out_stream is not self._stream:
            self._out_stream.flush()

    def __getattr__(self, name):
        # пробрасываем encoding / fileno / isatty / buffer / ... в реальный поток
        return getattr(self._stream, name)


# ---------------------------------------------------------------------------
# дамп потоков по таймеру (в Windows нет SIGUSR1)
# ---------------------------------------------------------------------------
_dump_file = None


def _install_faulthandler() -> None:
    global _dump_file
    try:
        DUMPS_DIR.mkdir(parents=True, exist_ok=True)
        path = DUMPS_DIR / f"{_service_name()}.{os.getpid()}.dump"
        _dump_file = open(path, "a", encoding="utf-8")
        interval = int(os.environ.get("DUMP_INTERVAL", "60"))
        # каждые `interval` секунд выгружаем стеки всех потоков (дескриптор держим открытым)
        faulthandler.dump_traceback_later(interval, repeat=True, file=_dump_file)
    except Exception:
        # слой супервизора никогда не должен ломать сервис
        pass


# ---------------------------------------------------------------------------
# необработанные исключения -> структурированные записи
# ---------------------------------------------------------------------------
def _excepthook(exc_type, exc, tb) -> None:
    try:
        sys.stderr.write("CRITICAL unhandled exception: "
                         + "".join(traceback.format_exception_only(exc_type, exc)).strip()
                         + "\n")
        for chunk in traceback.format_exception(exc_type, exc, tb):
            sys.stderr.write(chunk)
        sys.stderr.flush()
    except Exception:
        # откатываемся к поведению по умолчанию
        sys.__excepthook__(exc_type, exc, tb)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _install_raw_rotate(service: str) -> bool:
    """Режим raw_rotate: обычный текст в ротируемые stdio.*.log файлы.

    Нужен для локального PID-запуска push-сервиса в режиме ``push_errors``:
    stdout/stderr пишутся в ограниченные по размеру raw-логи, а логику
    ERROR/снимков контекста ведёт ``manager_client`` (он перехватывает
    stderr поверх этого писателя).
    """
    out_path = os.environ.get("SUPERVISOR_STDIO_OUT_PATH")
    err_path = os.environ.get("SUPERVISOR_STDIO_ERR_PATH")
    if not out_path or not err_path:
        return False
    try:
        from stdio_rotate import RotatingTextWriter
    except Exception:  # noqa: BLE001
        return False
    try:
        max_bytes = _env_int("SUPERVISOR_STDIO_MAX_BYTES", 5 * 1024 * 1024)
        backups = _env_int("SUPERVISOR_STDIO_BACKUP_COUNT", 2)
        sys.stdout = RotatingTextWriter(out_path, max_bytes, backups)
        sys.stderr = RotatingTextWriter(err_path, max_bytes, backups)
        atexit.register(sys.stdout.flush)
        atexit.register(sys.stderr.flush)
        _install_faulthandler()
        return True
    except Exception:  # noqa: BLE001 — слой супервизора не должен ломать сервис
        return False


def _install() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True

    service = _service_name()
    os.environ.setdefault("SERVICE_NAME", service)

    if os.environ.get("SUPERVISOR_STDIO_MODE", "").strip().lower() == "raw_rotate":
        if _install_raw_rotate(service):
            sys.excepthook = _excepthook
            return

    real_out = sys.__stdout__ or sys.stdout
    real_err = sys.__stderr__ or sys.stderr

    sys.stdout = _JsonLineWriter(real_out, "stdout", service)
    sys.stderr = _JsonLineWriter(real_err, "stderr", service, out_stream=real_out)
    sys.excepthook = _excepthook

    atexit.register(sys.stdout.flush)
    atexit.register(sys.stderr.flush)

    _install_faulthandler()

    # маркер, по которому проверяем, что внедрение сработало
    sys.stdout.write(
        f"sitecustomize loaded | service={service} | pid={os.getpid()} | "
        f"argv={sys.argv}\n"
    )


_install()
