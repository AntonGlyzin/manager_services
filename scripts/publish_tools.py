"""Публикация архивов tools/llama.cpp.zip и tools/prometheus.zip в GitHub Release.

Архивы сторонних бинарников не коммитятся в git: скрипт (при необходимости)
упаковывает каталоги tools/llama.cpp и tools/prometheus, загружает zip-файлы
в отдельный релиз (по умолчанию тег ``tools-v1``) и печатает URL ассетов.
Оттуда их скачивает ``scripts/install_tools.py``.

Запуск:
    python scripts/publish_tools.py
    python scripts/publish_tools.py --package
    python scripts/publish_tools.py --only llama --tag tools-v1

Токен берётся из ``GH_TOKEN`` / ``GITHUB_TOKEN``, иначе — из git credential
manager (``git credential fill`` для github.com).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPO = "AntonGlyzin/manager_services"
DEFAULT_TAG = "tools-v1"
API = "https://api.github.com"
UPLOAD_API = "https://uploads.github.com"

COMPONENTS = {
    "llama": ("llama.cpp", "tools/llama.cpp.zip", "llama-server.exe"),
    "prometheus": ("prometheus", "tools/prometheus.zip", "prometheus.exe"),
}


def _reconfigure() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass


def _token_from_git() -> str:
    """Получить пароль github.com из git credential manager без вывода на экран."""
    try:
        proc = subprocess.run(
            ["git", "-c", "credential.interactive=never", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except Exception:  # noqa: BLE001
        return ""
    for line in proc.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    return ""


def _resolve_token(explicit: str = "") -> str:
    if explicit:
        return explicit
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return _token_from_git()


def package_component(subdir: str, zip_path: Path) -> Path:
    """Упаковать tools/<subdir> в zip с верхней папкой <subdir>/."""
    source_dir = ROOT / "tools" / subdir
    if not source_dir.is_dir():
        raise FileNotFoundError(f"не найден каталог: {source_dir}")
    files = sorted(p for p in source_dir.rglob("*") if p.is_file())
    if not files:
        raise FileNotFoundError(f"каталог пуст: {source_dir}")
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = zip_path.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            rel = path.relative_to(source_dir).as_posix()
            zf.write(path, f"{subdir}/{rel}")
    tmp.replace(zip_path)
    return zip_path


def _api(
    method: str,
    url: str,
    token: str,
    payload: dict | None = None,
    *,
    raw: bytes | None = None,
    content_type: str = "application/json",
) -> tuple[int, object]:
    data = raw
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "manager_services-publish_tools",
    }
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            body = response.read()
            status = int(getattr(response, "status", 200))
    except urllib.error.HTTPError as exc:
        body = exc.read()
        status = exc.code
    parsed: object = None
    if body:
        try:
            parsed = json.loads(body.decode("utf-8"))
        except Exception:  # noqa: BLE001
            parsed = body.decode("utf-8", errors="replace")
    return status, parsed


def _ensure_release(repo: str, tag: str, token: str) -> dict:
    status, data = _api(
        "GET", f"{API}/repos/{repo}/releases/tags/{urllib.parse.quote(tag)}", token
    )
    if status == 200 and isinstance(data, dict):
        return data
    if status != 404:
        raise SystemExit(f"GitHub API GET release: HTTP {status}: {data}")
    status, data = _api(
        "POST",
        f"{API}/repos/{repo}/releases",
        token,
        {
            "tag_name": tag,
            "target_commitish": "main",
            "name": f"Tools ({tag})",
            "body": (
                "Сторонние бинарники для manager_services (не входят в git):\n"
                "- `llama.cpp.zip` — локальная LLM (llama-server.exe);\n"
                "- `prometheus.zip` — Prometheus (prometheus.exe).\n\n"
                "Установка: `scripts\\install_tools.bat` или "
                "`python scripts/install_tools.py`."
            ),
            "draft": False,
            "prerelease": False,
        },
    )
    if status not in (200, 201) or not isinstance(data, dict):
        raise SystemExit(f"GitHub API create release: HTTP {status}: {data}")
    return data


def _upload_asset(repo: str, release: dict, token: str, path: Path) -> str:
    release_id = release["id"]
    assets = release.get("assets") or []
    for asset in assets:
        if asset.get("name") == path.name:
            _api(
                "DELETE",
                f"{API}/repos/{repo}/releases/assets/{asset['id']}",
                token,
            )
    size = path.stat().st_size
    print(f"Загружаю {path.name} ({size / (1024 * 1024):.1f} МБ)…")
    raw = path.read_bytes()
    status, data = _api(
        "POST",
        f"{UPLOAD_API}/repos/{repo}/releases/{release_id}/assets"
        f"?name={urllib.parse.quote(path.name)}",
        token,
        raw=raw,
        content_type="application/zip",
    )
    if status not in (200, 201) or not isinstance(data, dict):
        raise SystemExit(f"GitHub API upload {path.name}: HTTP {status}: {data}")
    url = str(data.get("browser_download_url") or "")
    print(f"  → {url}")
    return url


def main(argv: list[str] | None = None) -> int:
    _reconfigure()
    parser = argparse.ArgumentParser(
        description="Загрузить tools/llama.cpp.zip и tools/prometheus.zip в GitHub Release"
    )
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--tag", default=DEFAULT_TAG)
    parser.add_argument("--token", default="", help="токен (по умолчанию env/git credential)")
    parser.add_argument("--only", choices=("llama", "prometheus"))
    parser.add_argument(
        "--package",
        action="store_true",
        help="пересобрать zip из каталогов tools/llama.cpp и tools/prometheus",
    )
    args = parser.parse_args(argv)

    token = _resolve_token(args.token)
    if not token:
        print(
            "Не найден токен GitHub: задайте GH_TOKEN/GITHUB_TOKEN "
            "или авторизуйтесь через git credential manager.",
            file=sys.stderr,
        )
        return 1

    zip_paths: list[Path] = []
    for key, (subdir, rel_zip, marker) in COMPONENTS.items():
        if args.only and args.only != key:
            continue
        zip_path = ROOT / rel_zip
        source_dir = ROOT / "tools" / subdir
        if args.package:
            package_component(subdir, zip_path)
        elif not zip_path.is_file():
            if source_dir.is_dir():
                package_component(subdir, zip_path)
            else:
                raise SystemExit(f"не найден архив или каталог: {zip_path}")
        if not marker:
            raise SystemExit("marker не задан")
        zip_paths.append(zip_path)

    release = _ensure_release(args.repo, args.tag, token)
    for zip_path in zip_paths:
        _upload_asset(args.repo, release, token, zip_path)
    print(f"Готово: https://github.com/{args.repo}/releases/tag/{args.tag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
