"""Сборка Windows exe (PyInstaller onefile) и упаковка архива рядом с exe.

Запуск:
    python scripts/build_exe.py
    python scripts/build_exe.py --skip-icons --no-zip --no-install

Что делает:
1. (опционально) перегенерирует иконки из scripts/make_icons.py;
2. собирает wheel клиента dist/client/manager_client-*.whl (пакет client/);
3. запускает PyInstaller по manager_services.spec;
4. собирает dist/manager_services-windows/: exe, knowledge/, docs/,
   пустые plugins/ и ai_tools/, а также wheel manager_client для push-сервисов;
5. (если не --no-zip) пакует всё в dist/manager_services-windows.zip.
"""

from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _reconfigure() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass


def _ensure_build_deps(auto_install: bool) -> None:
    """Проверить pyinstaller/pillow; при --no-install просто подсказать."""
    missing = [
        name
        for name, module in (
            ("pyinstaller", "PyInstaller"),
            ("pillow", "PIL"),
            ("build", "build"),
        )
        if importlib.util.find_spec(module) is None
    ]
    if not missing:
        return
    if auto_install:
        print("Устанавливаю зависимости сборки:", ", ".join(missing))
        pip_ok = subprocess.run(
            [sys.executable, "-m", "pip", "--version"],
            capture_output=True,
            check=False,
        ).returncode == 0
        if pip_ok:
            cmd = [sys.executable, "-m", "pip", "install", *missing]
        else:
            # venv, созданный через uv, может не содержать pip
            cmd = ["uv", "pip", "install", "--python", sys.executable, *missing]
        subprocess.run(cmd, check=True)
        return
    print(
        "Не хватает зависимостей сборки: "
        + ", ".join(missing)
        + f"\nУстановите: {sys.executable} -m pip install pyinstaller pillow build",
        file=sys.stderr,
    )
    raise SystemExit(1)


def _run_icons() -> bool:
    """Перегенерировать иконки, если установлен Pillow."""
    if importlib.util.find_spec("PIL") is None:
        print("Pillow не установлен — использую существующие assets/icon.ico")
        return False
    script = ROOT / "scripts" / "make_icons.py"
    print("Генерирую иконки:", script)
    subprocess.run([sys.executable, str(script)], cwd=str(ROOT), check=True)
    return True


def _build_client_wheel() -> Path:
    """Собрать wheel пакета manager-client из client/ в dist/client."""
    client_dir = ROOT / "client"
    if not (client_dir / "pyproject.toml").is_file():
        raise SystemExit(f"не найден пакет клиента: {client_dir}")
    out_dir = ROOT / "dist" / "client"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("manager_client-*.whl"):
        old.unlink()
    print("Собираю wheel manager-client…")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "build",
            "--wheel",
            "--outdir",
            str(out_dir),
            str(client_dir),
        ],
        cwd=str(ROOT),
        check=True,
    )
    wheels = sorted(out_dir.glob("manager_client-*.whl"))
    if not wheels:
        raise SystemExit("wheel manager-client не найден после сборки")
    return wheels[-1]


def _package(make_zip: bool = True) -> Path:
    """Собрать рабочий каталог рядом с exe и (опционально) zip-архив."""
    exe_path = ROOT / "dist" / "manager_services.exe"
    if not exe_path.is_file():
        raise SystemExit(f"exe не найден после сборки: {exe_path}")

    bundle = ROOT / "dist" / "manager_services-windows"
    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir(parents=True)

    shutil.copy2(exe_path, bundle / exe_path.name)

    for source_name, target_name in (
        ("knowledge", "knowledge"),
        ("docs", "docs"),
        ("web/static", "static"),
    ):
        src = ROOT / source_name
        if src.is_dir():
            shutil.copytree(src, bundle / target_name)
    for empty_dir in ("plugins", "ai_tools", "logs", "data", "models"):
        (bundle / empty_dir).mkdir(parents=True, exist_ok=True)
    # Инструкции и примеры для пользовательских плагинов/инструментов рядом с exe.
    user_templates = {
        "plugins": ("README.md", "_example_plugin.py"),
        "ai_tools": ("README.md", "_example_tool.py"),
    }
    for folder, names in user_templates.items():
        for name in names:
            src = ROOT / folder / name
            if src.is_file():
                shutil.copy2(src, bundle / folder / name)
    wheels = sorted((ROOT / "dist" / "client").glob("manager_client-*.whl"))
    if not wheels:
        raise SystemExit("не найден wheel manager-client в dist/client")
    shutil.copy2(wheels[-1], bundle / wheels[-1].name)
    readme = ROOT / "README.md"
    if readme.is_file():
        shutil.copy2(readme, bundle / readme.name)
    # Скрипты установки/удаления менеджера как службы Windows — рядом с exe.
    for name in ("install_service.bat", "uninstall_service.bat"):
        src = ROOT / "scripts" / name
        if src.is_file():
            shutil.copy2(src, bundle / name)

    zip_path = ROOT / "dist" / "manager_services-windows.zip"
    if make_zip:
        if zip_path.exists():
            zip_path.unlink()
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(bundle.rglob("*")):
                if path.is_file():
                    zf.write(path, path.relative_to(bundle).as_posix())
    print("Готово:")
    print("  exe:     ", exe_path)
    print("  каталог: ", bundle)
    if make_zip:
        print("  архив:   ", zip_path)
    return zip_path if make_zip else bundle


def main() -> int:
    _reconfigure()
    parser = argparse.ArgumentParser(description="Сборка manager_services в exe")
    parser.add_argument(
        "--skip-icons",
        action="store_true",
        help="не перегенерировать иконки перед сборкой",
    )
    parser.add_argument(
        "--no-zip", action="store_true", help="не создавать zip-архив"
    )
    parser.add_argument(
        "--no-install",
        action="store_true",
        help="не ставить недостающие pyinstaller/pillow автоматически",
    )
    args = parser.parse_args()

    _ensure_build_deps(auto_install=not args.no_install)
    if not args.skip_icons:
        try:
            _run_icons()
        except Exception as exc:  # noqa: BLE001 — иконки не должны ломать сборку
            print(f"Не удалось перегенерировать иконки: {exc}")

    spec = ROOT / "manager_services.spec"
    if not spec.is_file():
        raise SystemExit(f"не найден spec-файл: {spec}")
    _build_client_wheel()
    print("Запускаю PyInstaller…")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            str(spec.name),
        ],
        cwd=str(ROOT),
        check=True,
    )
    _package(make_zip=not args.no_zip)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
