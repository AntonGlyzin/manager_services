"""Низкоуровневое хранилище настроек: ``.env`` + окружение процесса.

Здесь нет бизнес-правил и знания о конкретных ключах, кроме порядка записи
(передаётся из схемы). Все операции с файлом атомарные: пишем во временный
файл и подменяем через ``os.replace``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, MutableMapping, Optional

from .schema import DEFAULTS


def parse_env_line(line: str) -> Optional[tuple[str, str]]:
    """Разобрать строку ``KEY=VALUE`` из ``.env`` (без комментариев)."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if stripped.startswith("export "):
        stripped = stripped[len("export "):].strip()
    if "=" not in stripped:
        return None
    key, _, raw = stripped.partition("=")
    key = key.strip()
    raw = raw.strip()
    if not key:
        return None
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        if raw[0] == '"':
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                raw = raw[1:-1]
        else:
            raw = raw[1:-1]
    return key, raw


def read_env_file(path: Path) -> Dict[str, str]:
    """Прочитать ``.env`` как словарь (без изменения окружения)."""
    data: Dict[str, str] = {}
    if not path.exists():
        return data
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return data
    for line in text.splitlines():
        parsed = parse_env_line(line)
        if parsed:
            data[parsed[0]] = parsed[1]
    return data


def format_env_value(value: str) -> str:
    """Отформатировать значение для записи в ``.env``."""
    if value == "":
        return ""
    if any(ch in value for ch in (" ", "\t", "#", '"', "'", "\n", "\r", "\\")):
        return json.dumps(value, ensure_ascii=False)
    return value


def write_env_file(path: Path, values: Mapping[str, str], ordered_keys: Iterable[str]) -> None:
    """Атомарно записать ``.env``: сначала ключи схемы, затем остальные."""
    lines: List[str] = [
        "# Настройки manager_services — редактируются из веб-интерфейса (/settings).",
        "# Секреты хранятся в этом файле; не коммитить.",
    ]
    written = set()
    for key in ordered_keys:
        if key in values:
            lines.append(f"{key}={format_env_value(values[key])}")
            written.add(key)
    for key, value in values.items():
        if key not in written:
            lines.append(f"{key}={format_env_value(value)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_env(path: Path, environ: Optional[MutableMapping[str, str]] = None) -> None:
    """Подгрузить ``.env`` в окружение (не перезатирая уже заданные ключи)."""
    target = os.environ if environ is None else environ
    for key, value in read_env_file(path).items():
        target.setdefault(key, value)


class SettingsStore:
    """Доступ к настройкам: окружение → умолчания схемы → ``.env``.

    Путь к ``.env`` берётся через ``path_getter`` при каждом обращении —
    это позволяет тестам/вызывающему коду подменять путь без пересоздания
    хранилища.
    """

    def __init__(
        self,
        path_getter: Callable[[], Path],
        defaults: Optional[Mapping[str, str]] = None,
        environ: Optional[MutableMapping[str, str]] = None,
    ) -> None:
        self._path_getter = path_getter
        self._defaults = DEFAULTS if defaults is None else defaults
        self._environ = environ

    @property
    def environ(self) -> MutableMapping[str, str]:
        """Окружение процесса (или подменённое в тестах)."""
        return os.environ if self._environ is None else self._environ

    @property
    def path(self) -> Path:
        """Текущий путь к ``.env``."""
        return Path(self._path_getter())

    def read(self, path: Optional[Path] = None) -> Dict[str, str]:
        """Прочитать ``.env`` без изменения окружения."""
        return read_env_file(Path(path) if path is not None else self.path)

    def load(self, path: Optional[Path] = None) -> None:
        """Подгрузить ``.env`` в окружение."""
        load_env(Path(path) if path is not None else self.path, self.environ)

    def ensure_file(self, path: Optional[Path] = None) -> bool:
        """Создать ``.env`` с умолчаниями схемы, если файла ещё нет.

        Значения загружаются в окружение через ``setdefault``: уже заданные
        переменные процесса имеют приоритет. Возвращает True, если файл создан.
        """
        target = Path(path) if path is not None else self.path
        if target.exists():
            return False
        defaults = {key: str(value) for key, value in self._defaults.items()}
        write_env_file(target, defaults, self._defaults.keys())
        self.load(target)
        return True

    def get(self, key: str, default: Optional[str] = None) -> str:
        """Текущее значение: окружение → умолчание схемы → default."""
        if key in self.environ:
            return self.environ[key]
        if key in self._defaults:
            return self._defaults[key]
        return "" if default is None else default

    def flag(self, key: str, default: str = "0") -> bool:
        """Прочитать булеву настройку из окружения."""
        raw = self.environ.get(key, default)
        return str(raw).strip().lower() in ("1", "true", "on", "yes")

    def get_int(self, key: str, default: int = 0) -> int:
        """Типизированное чтение целого (пустое/некорректное → default)."""
        raw = self.get(key, str(default))
        if raw is None or str(raw).strip() == "":
            return int(default)
        try:
            return int(str(raw).strip())
        except (TypeError, ValueError):
            return int(default)

    def get_float(self, key: str, default: float = 0.0) -> float:
        """Типизированное чтение числа с плавающей точкой."""
        raw = self.get(key, str(default))
        if raw is None or str(raw).strip() == "":
            return float(default)
        try:
            return float(str(raw).strip())
        except (TypeError, ValueError):
            return float(default)

    def get_bool(self, key: str, default: bool = False) -> bool:
        """Типизированное чтение булева флага."""
        return self.flag(key, "1" if default else "0")

    def save(
        self,
        updates: Dict[str, str],
        path: Optional[Path] = None,
        ordered_keys: Optional[Iterable[str]] = None,
    ) -> List[str]:
        """Сохранить настройки в ``.env`` и применить в окружении.

        Возвращает список ключей, эффективные значения которых изменились.
        """
        target = Path(path) if path is not None else self.path
        current = read_env_file(target)
        changed: List[str] = []
        merged = dict(current)
        for key, value in updates.items():
            value = "" if value is None else str(value)
            if self._effective(key, current) != value:
                changed.append(key)
            merged[key] = value
            self.environ[key] = value
        write_env_file(target, merged, ordered_keys or self._defaults.keys())
        return changed

    def _effective(self, key: str, current: Mapping[str, str]) -> str:
        """Эффективное значение до сохранения (как его видел бы ``get``)."""
        if key in self.environ:
            return self.environ[key]
        if key in self._defaults:
            return self._defaults[key]
        return current.get(key, "")
