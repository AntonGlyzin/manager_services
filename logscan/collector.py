"""Обход исходников сервиса, дедупликация шаблонов и запись в knowledge/.

Результат сборки:
- ``knowledge/<service>/<service>_logs.md`` — автосгенерированные шаблоны
  (перезаписывается при каждом сборе);
- ``knowledge/<service>/manual.md`` — ручной файл для заметок и логов,
  которые не извлекаются из кода (создаётся один раз и не перезаписывается).
"""

from __future__ import annotations

import ast
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

from .base import LogSourceParser, LogTemplate, ScanResult, merge_templates

ProgressFn = Callable[[float, str], None]

from app_paths import APP_DIR

ROOT = APP_DIR

# Каталоги, которые не являются исходниками сервиса.
EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", "__pycache__",
    "node_modules", ".idea", ".vscode", ".mypy_cache", ".pytest_cache",
    "site-packages", "dist", "build", ".tox", "logs",
}
# Файлы больше этого размера не читаем (сгенерированный/минифицированный код).
MAX_FILE_BYTES = 5 * 1024 * 1024


def safe_service_name(name: str) -> str:
    """Безопасное имя каталога/файла для названия сервиса (без ``..``)."""
    cleaned = re.sub(r"[^\w.-]+", "_", (name or "").strip(), flags=re.UNICODE)
    cleaned = cleaned.strip("._")
    return cleaned or "service"


def safe_service_dir(knowledge_root: Path, service_name: str) -> Path:
    """Каталог знаний сервиса: ``<knowledge>/<safe_name>``."""
    return Path(knowledge_root) / safe_service_name(service_name)


def iter_python_files(source_path: Path) -> List[Path]:
    """Найти .py-файлы по пути (файл или каталог) с исключением мусора."""
    path = Path(source_path)
    if not path.exists():
        raise FileNotFoundError(f"путь не найден: {path}")
    if path.is_file():
        return [path] if path.suffix.lower() == ".py" else []

    files: List[Path] = []
    for root, dirs, names in os.walk(path):
        # in-place фильтрация, чтобы os.walk не заходил в исключённые каталоги
        dirs[:] = sorted(
            d for d in dirs
            if d not in EXCLUDED_DIRS and not d.startswith(".")
        )
        for name in sorted(names):
            if name.endswith(".py"):
                files.append(Path(root) / name)
    return files


def _read_source(path: Path) -> str:
    """Прочитать исходник: utf-8, затем cp1251, затем utf-8 с заменой."""
    raw = path.read_bytes()
    for encoding in ("utf-8", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def render_markdown(scan: ScanResult, generated_at: Optional[datetime] = None) -> str:
    """Сформировать markdown с шаблонами логов сервиса (разделы по файлам)."""
    generated_at = generated_at or datetime.now().astimezone()
    lines: List[str] = [
        f"# {scan.service} — шаблоны логов (автосгенерировано)",
        "",
        f"- Источник: `{scan.source_path}`",
        f"- Тип логирования: `{scan.logging_type}`",
        f"- Файлов просканировано: {scan.files_scanned}",
        f"- Шаблонов найдено: {len(scan.templates)}",
        f"- Пропущено динамических сообщений: {scan.skipped_dynamic}",
        f"- Сгенерировано: {generated_at.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
    ]
    if scan.errors:
        lines.append("## Ошибки чтения/разбора")
        lines.append("")
        for err in scan.errors[:50]:
            lines.append(f"- `{err}`")
        lines.append("")

    by_file: dict = {}
    for tpl in scan.templates:
        by_file.setdefault(tpl.file, []).append(tpl)

    for file, items in by_file.items():
        lines.append(f"## {file}")
        lines.append("")
        for tpl in items:
            msg = tpl.message.replace("`", "'")
            suffix = f" — строка {tpl.line}" if tpl.line else ""
            if tpl.occurrences > 1:
                suffix += f", повторов: {tpl.occurrences}"
            lines.append(f"- **{tpl.level}** `{msg}`{suffix}")
        lines.append("")
    if not by_file:
        lines.append("Автоматически шаблоны не найдены — заполните `manual.md` вручную.")
        lines.append("")
    return "\n".join(lines)


def render_manual_template(service: str) -> str:
    """Заготовка ручного файла ``manual.md`` для сервиса."""
    return (
        f"# {service} — ручные заметки о логах\n"
        "\n"
        "Файл для описаний логов, которые не извлекаются из кода автоматически\n"
        "(например, `logging.info(tbl_name)`), и пояснений, что делает сервис.\n"
        "Этот файл не перезаписывается при сборе логов из кода — дописывайте вручную.\n"
        "\n"
        "## Ручные шаблоны и пояснения\n"
        "\n"
        "- INFO `tbl_name` — пример: сервис пишет имя таблицы при создании/удалении.\n"
        "  Замените эту строку своими заметками: уровень, шаблон, что означает.\n"
    )


def write_service_logs(
    scan: ScanResult,
    knowledge_root: Path,
    progress: Optional[ProgressFn] = None,
) -> dict:
    """Записать автосбор в ``knowledge/<service>/`` и создать ``manual.md``."""
    def report(frac: float, msg: str) -> None:
        if progress is not None:
            progress(frac, msg)

    svc_dir = safe_service_dir(knowledge_root, scan.service)
    svc_dir.mkdir(parents=True, exist_ok=True)
    name = safe_service_name(scan.service)
    logs_path = svc_dir / f"{name}_logs.md"
    manual_path = svc_dir / "manual.md"

    report(0.92, "Записываю markdown с шаблонами…")
    _atomic_write(logs_path, render_markdown(scan))

    manual_created = False
    if not manual_path.exists():
        report(0.97, "Создаю ручной файл manual.md…")
        _atomic_write(manual_path, render_manual_template(scan.service))
        manual_created = True

    return {
        "service_dir": str(svc_dir),
        "logs_path": str(logs_path),
        "manual_path": str(manual_path),
        "manual_created": manual_created,
    }


def scan_source(
    source_path: str,
    parser: LogSourceParser,
    *,
    service: str = "",
    progress: Optional[ProgressFn] = None,
) -> ScanResult:
    """Просканировать исходники сервиса и вернуть результат без записи на диск."""
    def report(frac: float, msg: str) -> None:
        if progress is not None:
            progress(frac, msg)

    path = Path(source_path).expanduser()
    scan = ScanResult(
        service=service or (path.stem if path.is_file() else path.name),
        source_path=str(path),
        logging_type=parser.name,
    )
    files = iter_python_files(path)
    if not files:
        report(0.85, "Python-файлы не найдены")
        return scan
    base = path.parent if path.is_file() else path

    total = len(files)
    for index, file_path in enumerate(files):
        try:
            rel = file_path.relative_to(base).as_posix()
        except ValueError:
            rel = file_path.name
        report(
            0.05 + 0.80 * (index / max(total, 1)),
            f"Сканирую {rel} ({index + 1}/{total})",
        )
        try:
            if file_path.stat().st_size > MAX_FILE_BYTES:
                scan.errors.append(f"{rel}: файл слишком большой, пропущен")
                scan.files_failed += 1
                continue
            text = _read_source(file_path)
            tree = ast.parse(text, filename=rel)
            templates, skipped = parser.scan_ast(tree, rel)
        except SyntaxError as exc:
            scan.errors.append(f"{rel}: синтаксическая ошибка ({exc.msg}, строка {exc.lineno})")
            scan.files_failed += 1
            continue
        except Exception as exc:  # noqa: BLE001 — битый файл не должен ронять сбор
            scan.errors.append(f"{rel}: {type(exc).__name__}: {exc}")
            scan.files_failed += 1
            continue
        scan.files_scanned += 1
        scan.templates.extend(templates)
        scan.skipped_dynamic += skipped

    scan.templates = merge_templates(scan.templates)
    # сортировка по файлу и строке — стабильный diff при повторной генерации
    scan.templates.sort(key=lambda t: (t.file, t.line, t.level, t.message))
    report(0.9, f"Шаблонов найдено: {len(scan.templates)}")
    return scan


def collect_service_logs(
    service: str,
    source_path: str,
    logging_type: str,
    *,
    knowledge_dir: Optional[Path] = None,
    progress: Optional[ProgressFn] = None,
) -> dict:
    """Полный цикл: скан исходников → запись ``knowledge/<service>/``."""
    # импорт внутри функции, чтобы избежать циклического импорта пакета
    from . import get_parser

    def report(frac: float, msg: str) -> None:
        if progress is not None:
            progress(frac, msg)

    report(0.02, "Проверяю путь и тип логирования…")
    parser = get_parser(logging_type)
    scan = scan_source(
        source_path, parser, service=service, progress=progress
    )
    root = Path(knowledge_dir) if knowledge_dir else ROOT / "knowledge"
    written = write_service_logs(scan, root, progress=progress)
    report(1.0, "Готово")
    return {
        "service": service,
        "source_path": scan.source_path,
        "logging_type": scan.logging_type,
        "files_scanned": scan.files_scanned,
        "files_failed": scan.files_failed,
        "templates_found": len(scan.templates),
        "skipped_dynamic": scan.skipped_dynamic,
        "errors": scan.errors,
        **written,
    }
