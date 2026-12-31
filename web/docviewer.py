"""Локальный просмотр документации из каталога ``docs/`` (markdown -> HTML)."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import List, Optional

from app_paths import RESOURCE_DIR

DOCS_DIR = RESOURCE_DIR / "docs"


def docs_dir() -> Path:
    if DOCS_DIR.is_dir():
        return DOCS_DIR
    from app_paths import APP_DIR

    return APP_DIR / "docs"


def list_docs() -> List[dict]:
    """Список markdown-файлов docs/ с заголовками для меню."""
    root = docs_dir()
    items = []
    if not root.is_dir():
        return items
    preferred = ["index.md", "01-architecture.md", "02-quickstart.md", "03-web-console.md",
                 "04-services-and-logs.md", "05-rag.md", "06-ai-worker-and-llm.md",
                 "07-plugins.md", "08-settings.md", "09-api-reference.md",
                 "10-operations-and-troubleshooting.md"]
    files = [root / name for name in preferred if (root / name).is_file()]
    for path in sorted(root.glob("*.md")):
        if path.name not in preferred:
            files.append(path)
    for path in files:
        title = path.stem
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.startswith("# "):
                    title = line[2:].strip()
                    break
        except OSError:
            pass
        items.append({"name": path.name, "title": title})
    return items


def render_doc(name: str) -> Optional[dict]:
    """Прочитать и отрендерить markdown-документ по имени файла."""
    if not re.match(r"^[A-Za-z0-9._-]+\.md$", name or ""):
        return None
    path = docs_dir() / name
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        import markdown

        body = markdown.markdown(text, extensions=["tables", "fenced_code"])
    except Exception:  # noqa: BLE001 — без markdown-пакета показываем как код
        body = "<pre>" + html.escape(text) + "</pre>"
    title = name
    for line in text.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            break
    return {"name": name, "title": title, "html": body}
