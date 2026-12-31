"""Развёртывание окружения manager_services: .venv, зависимости, Node/pm2.

Запуск (Windows/Linux/macOS):

    python scripts/setup_env.py                 # только .venv + requirements.txt
    python scripts/setup_env.py --dev           # + requirements-dev.txt (pytest)
    python scripts/setup_env.py --with-node     # + портативный Node.js в tools/node (если нет node)
    python scripts/setup_env.py --with-pm2      # + pm2 (legacy-супервизор, необязателен)

Node.js и pm2 нужны только для legacy-режима pm2; основной запуск — run.py.
Скрипт идемпотентен: повторный запуск обновляет зависимости.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE_DIST_INDEX = "https://nodejs.org/dist/index.json"


def _run(cmd: list[str], *, cwd: Path | None = None, check: bool = True) -> int:
    print("$ " + " ".join(str(part) for part in cmd))
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None)
    if check and proc.returncode != 0:
        raise SystemExit(proc.returncode)
    return proc.returncode


def _venv_python(venv: Path) -> Path:
    if os.name == "nt":
        return venv / "Scripts" / "python.exe"
    return venv / "bin" / "python"


def ensure_venv(root: Path) -> Path:
    """Создать .venv (через uv, если есть, иначе python -m venv)."""
    venv = root / ".venv"
    py = _venv_python(venv)
    if py.exists():
        print(f"[setup] venv уже есть: {venv}")
        return py
    uv = shutil.which("uv")
    if uv:
        print(f"[setup] создаю venv через uv ({uv})")
        try:
            _run([uv, "venv", str(venv), "--python", sys.executable])
        except SystemExit:
            print("[setup] uv не сработал — пробую python -m venv")
            if venv.exists():
                shutil.rmtree(venv, ignore_errors=True)
    if not py.exists():
        print("[setup] создаю venv через python -m venv")
        _run([sys.executable, "-m", "venv", str(venv)])
    if not py.exists():
        raise SystemExit(f"[setup] не удалось создать venv: {venv}")
    return py


def _install_requirements_file(py: Path, requirements: Path) -> None:
    """Установить requirements: через uv (если есть), иначе через pip."""
    print(f"[setup] ставлю зависимости: {requirements.name}")
    uv = shutil.which("uv")
    if uv:
        try:
            _run(
                [
                    uv,
                    "pip",
                    "install",
                    "--python",
                    str(py),
                    "-r",
                    str(requirements),
                ]
            )
            return
        except SystemExit:
            print("[setup] uv pip install не сработал — перехожу на pip")
    # venv, созданный uv, может не содержать pip — пробуем поднять ensurepip
    if subprocess.run([str(py), "-c", "import pip"], capture_output=True).returncode != 0:
        _run([str(py), "-m", "ensurepip", "--upgrade"], check=False)
    _run([str(py), "-m", "pip", "install", "-r", str(requirements)])


def install_requirements(py: Path, root: Path, *, dev: bool) -> None:
    _install_requirements_file(py, root / "requirements.txt")
    if dev:
        dev_file = root / "requirements-dev.txt"
        if dev_file.exists():
            _install_requirements_file(py, dev_file)
    # .env с умолчаниями (если ещё нет)
    _run(
        [
            str(py),
            "-c",
            "from app_config import ensure_env_file; print('env created' if ensure_env_file() else 'env exists')",
        ],
        cwd=root,
        check=False,
    )


def _node_platform() -> tuple[str, str]:
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    if system == "windows":
        return f"win-{arch}", "zip"
    if system == "darwin":
        return f"darwin-{arch}", "tar.gz"
    return f"linux-{arch}", "tar.xz"


def _latest_lts() -> str:
    try:
        with urllib.request.urlopen(NODE_DIST_INDEX, timeout=30) as response:
            items = json.loads(response.read().decode("utf-8"))
        for item in items:
            if item.get("lts"):
                return str(item["version"])
    except Exception as exc:  # noqa: BLE001 — сеть может быть недоступна
        print(f"[setup] не удалось получить список версий Node.js: {exc}")
    raise SystemExit("[setup] укажите --node-version вручную (например v22.11.0)")


def install_node(root: Path, node_version: str | None = None) -> Path | None:
    """Установить портативный Node.js в tools/node (если node ещё нет)."""
    system_node = shutil.which("node")
    if system_node and not node_version:
        print(f"[setup] Node.js уже установлен: {system_node}")
        return Path(system_node).parent
    version = node_version or _latest_lts()
    if not version.startswith("v"):
        version = "v" + version
    plat, ext = _node_platform()
    archive_name = f"node-{version}-{plat}.{ext}"
    url = f"https://nodejs.org/dist/{version}/{archive_name}"
    target_root = root / "tools" / "node"
    if target_root.exists() and any(target_root.iterdir()):
        print(f"[setup] портативный Node.js уже есть: {target_root}")
        return target_root
    print(f"[setup] скачиваю Node.js {version} ({plat}) -> {target_root}")
    target_root.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="ms_node_") as tmp:
            archive = Path(tmp) / archive_name
            with urllib.request.urlopen(url, timeout=180) as response:
                with archive.open("wb") as fh:
                    shutil.copyfileobj(response, fh)
            extract_to = Path(tmp) / "x"
            extract_to.mkdir()
            if ext == "zip":
                with zipfile.ZipFile(archive) as zf:
                    zf.extractall(extract_to)
            else:
                with tarfile.open(archive) as tf:
                    tf.extractall(extract_to)
            entries = [p for p in extract_to.iterdir() if p.is_dir()]
            src = entries[0] if entries else extract_to
            for item in src.iterdir():
                dest = target_root / item.name
                if dest.exists():
                    if dest.is_dir():
                        shutil.rmtree(dest)
                    else:
                        dest.unlink()
                shutil.move(str(item), str(dest))
    except Exception as exc:  # noqa: BLE001
        print(f"[setup] не удалось установить Node.js: {exc}")
        print("[setup] установите Node.js вручную: https://nodejs.org/")
        return None
    print(f"[setup] Node.js установлен в {target_root}")
    return target_root


def _npm_from_node_dir(node_dir: Path | None) -> str | None:
    if node_dir is not None:
        candidates = (
            node_dir / "npm.cmd",
            node_dir / "bin" / "npm",
            node_dir / "npm",
        )
        for candidate in candidates:
            if candidate.exists():
                return str(candidate)
    return shutil.which("npm")


def install_pm2(root: Path, node_dir: Path | None) -> None:
    npm = _npm_from_node_dir(node_dir)
    if not npm:
        print("[setup] npm не найден — pm2 не установлен (он необязателен)")
        return
    env = os.environ.copy()
    if node_dir is not None:
        env["PATH"] = str(node_dir) + os.pathsep + env.get("PATH", "")
        if (node_dir / "bin").is_dir():
            env["PATH"] = str(node_dir / "bin") + os.pathsep + env["PATH"]
    print("[setup] устанавливаю pm2 (глобально через npm)")
    proc = subprocess.run([npm, "install", "-g", "pm2"], env=env)
    if proc.returncode != 0:
        print("[setup] pm2 не установлен; основной запуск через run.py не требует pm2")
    else:
        print("[setup] pm2 установлен")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="Развернуть .venv и зависимости manager_services")
    parser.add_argument("--root", default=str(ROOT), help="корень проекта")
    parser.add_argument("--dev", action="store_true", help="установить requirements-dev.txt (pytest)")
    parser.add_argument("--with-node", action="store_true", help="установить портативный Node.js в tools/node, если нет node")
    parser.add_argument("--with-pm2", action="store_true", help="установить pm2 через npm (legacy-режим, необязательно)")
    parser.add_argument("--node-version", default="", help="версия Node.js, например v22.11.0")
    parser.add_argument("--skip-deps", action="store_true", help="только создать .venv без установки пакетов")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if not (root / "requirements.txt").exists():
        raise SystemExit(f"[setup] не найден requirements.txt в {root}")

    py = ensure_venv(root)
    if args.skip_deps:
        print(f"[setup] .venv готов: {py}")
    else:
        install_requirements(py, root, dev=args.dev)

    node_dir = None
    if args.with_node or args.with_pm2:
        node_dir = install_node(root, args.node_version.strip() or None)
    if args.with_pm2:
        install_pm2(root, node_dir)

    print()
    print("[setup] готово. Запуск:")
    print(f"  {py} run.py")
    print("  (Node.js/pm2 нужны только для legacy-режима pm2 и необязательны)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
