"""Собрать документацию MkDocs и опубликовать её на GitHub Pages (gh-pages).

Запуск:
    python scripts/push_docs.py                # собрать и запушить (mkdocs gh-deploy)
    python scripts/push_docs.py --build-only   # только собрать в site/ (без push)

Требуются mkdocs и mkdocs-material (requirements-docs.txt).
"""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _reconfigure() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass


def _ensure_docs_deps(auto_install: bool) -> None:
    if importlib.util.find_spec("mkdocs") is not None:
        return
    if auto_install:
        req = ROOT / "requirements-docs.txt"
        print("Устанавливаю зависимости документации из", req)
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-r", str(req)],
            cwd=str(ROOT),
            check=True,
        )
        return
    print(
        f"mkdocs не установлен. Установите: {sys.executable} -m pip install -r requirements-docs.txt",
        file=sys.stderr,
    )
    raise SystemExit(1)


def _run(cmd: list[str]) -> int:
    print(">", " ".join(cmd))
    return subprocess.run(cmd, cwd=str(ROOT)).returncode


def main() -> int:
    _reconfigure()
    parser = argparse.ArgumentParser(description="MkDocs: сборка и публикация")
    parser.add_argument(
        "--build-only",
        action="store_true",
        help="только собрать site/ (не пушить в gh-pages)",
    )
    parser.add_argument(
        "--message",
        default="Deploy docs",
        help="сообщение коммита gh-pages (для gh-deploy)",
    )
    parser.add_argument(
        "--no-install",
        action="store_true",
        help="не устанавливать mkdocs/mkdocs-material автоматически",
    )
    args = parser.parse_args()

    _ensure_docs_deps(auto_install=not args.no_install)
    if args.build_only:
        return _run(
            [sys.executable, "-m", "mkdocs", "build", "--clean", "--site-dir", "site"]
        )
    return _run(
        [
            sys.executable,
            "-m",
            "mkdocs",
            "gh-deploy",
            "--force",
            "--message",
            args.message,
        ]
    )


if __name__ == "__main__":
    raise SystemExit(main())
