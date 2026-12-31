"""Установка архивированных llama.cpp / Prometheus в каталог tools/.

По умолчанию скачивает ассеты последнего GitHub Release репозитория
(``llama.cpp.zip`` / ``prometheus.zip``) и распаковывает в ``tools/``.
Можно передать локальные пути или свои URL через аргументы/переменные:

    python scripts/install_tools.py --llama-url URL_OR_PATH --prometheus-url URL_OR_PATH
    python scripts/install_tools.py --dest ./tools --only llama
"""

from __future__ import annotations

import argparse
import io
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Архивы сторонних бинарников лежат в отдельном релизе tools-v1, а не в
# очередном релизе приложения (их публикует scripts/publish_tools.py).
RELEASE_TAG = "tools-v1"
RELEASE_BASE = (
    f"https://github.com/AntonGlyzin/manager_services/releases/download/{RELEASE_TAG}"
)


def _download(url: str, dest: Path) -> None:
    if url.startswith(("http://", "https://")):
        print(f"Скачиваю {url} ...")
        with urllib.request.urlopen(url, timeout=120) as response:
            with dest.open("wb") as fh:
                shutil.copyfileobj(response, fh)
    else:
        src = Path(url)
        if not src.is_file():
            raise FileNotFoundError(f"локальный архив не найден: {src}")
        shutil.copy2(src, dest)


def _extract(archive: Path, dest: Path, expected_root: str = "") -> None:
    """Распаковать архив в dest, разворачивая единственную верхнюю папку.

    Архивы ``llama.cpp.zip``/``prometheus.zip`` содержат верхний каталог
    ``llama.cpp/``/``prometheus/``; при распаковке в ``tools/<name>`` его нужно
    убрать, иначе бинарники окажутся на уровень глубже.
    """
    dest.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    with tempfile.TemporaryDirectory(prefix="extract_tools_") as tmp:
        tmp_dir = Path(tmp)
        if name.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(tmp_dir)
        elif name.endswith((".tar.gz", ".tgz", ".tar")):
            with tarfile.open(archive) as tf:
                tf.extractall(tmp_dir)
        else:
            raise ValueError(f"неизвестный формат архива: {archive.name}")
        entries = list(tmp_dir.iterdir())
        source = tmp_dir
        if len(entries) == 1 and entries[0].is_dir():
            if not expected_root or entries[0].name.lower() == expected_root.lower():
                source = entries[0]
        for item in source.iterdir():
            target = dest / item.name
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True)
            else:
                shutil.copy2(item, target)


def _already_installed(dest: Path, marker: str) -> bool:
    target = dest / marker
    if target.exists():
        return True
    # архивы могут содержать верхнюю папку llama.cpp-* / prometheus-*
    return any(dest.glob(f"*/{marker}")) if dest.exists() else False


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="Установить llama.cpp и Prometheus в tools/")
    parser.add_argument("--dest", default=str(ROOT / "tools"), help="каталог назначения")
    parser.add_argument("--llama-url", default=f"{RELEASE_BASE}/llama.cpp.zip")
    parser.add_argument("--prometheus-url", default=f"{RELEASE_BASE}/prometheus.zip")
    parser.add_argument(
        "--only", choices=("llama", "prometheus"), help="установить только один компонент"
    )
    parser.add_argument("--force", action="store_true", help="переустановить даже если есть")
    args = parser.parse_args(argv)
    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)

    components = {
        "llama": (args.llama_url, "llama.cpp", "llama-server.exe"),
        "prometheus": (args.prometheus_url, "prometheus", "prometheus.exe"),
    }
    for key, (url, subdir, marker) in components.items():
        if args.only and args.only != key:
            continue
        target_dir = dest / subdir
        if not args.force and _already_installed(target_dir, marker):
            print(f"{key}: уже установлен ({target_dir})")
            continue
        with tempfile.TemporaryDirectory(prefix=f"install_{key}_") as tmp:
            archive_name = Path(url.split("?")[0]).name or f"{key}.zip"
            if archive_name in ("latest", ""):
                archive_name = f"{key}.zip"
            archive = Path(tmp) / archive_name
            try:
                _download(url, archive)
                _extract(archive, target_dir, subdir)
            except Exception as exc:  # noqa: BLE001
                print(f"{key}: не удалось установить: {exc}")
                continue
        print(f"{key}: установлен в {target_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
