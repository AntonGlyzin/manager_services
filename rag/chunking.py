"""Чанкинг корпуса знаний по разделам markdown.

Индексируем не сырые логи, а знания — шаблоны
логов, исторические инциденты, деплои и правила. Режем по разделам (~400
символов, перекрытие ~80), чтобы чанк был осмысленным, а не обрывком.

Корпус читается рекурсивно: знания по сервису лежат в
``knowledge/<service>/`` (автособранный ``<service>_logs.md`` и ручной
``manual.md``), общие файлы — в корне ``knowledge/``.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Tuple

from .config import RagConfig

_HEADER_RE = re.compile(r"^(#{1,6})\s+(.*)$")
# \w в Unicode сохраняет кириллицу в id чанка (важно для manual.md с русскими заголовками)
_SLUG_RE = re.compile(r"[^\w]+", re.UNICODE)
# служебные/скрытые каталоги внутри корпуса не индексируем
_SKIP_PARTS = {".git", "__pycache__", ".obsidian", ".idea"}


@dataclass
class Chunk:
    """Один фрагмент корпуса, пригодный для индексации."""

    id: str        # стабильный идентификатор: <source>#<section-slug>[-<n>]
    source: str    # путь файла корпуса относительно knowledge/
    section: str   # заголовок раздела
    text: str      # текст чанка

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict) -> "Chunk":
        return cls(**d)


def slug(title: str) -> str:
    """Превратить заголовок раздела в безопасный для ссылок слаг."""
    s = _SLUG_RE.sub("-", title.strip().lower()).strip("-")
    return s or "section"


def iter_knowledge_files(knowledge_dir: Path) -> List[Path]:
    """Все markdown-файлы корпуса (рекурсивно), в стабильном порядке."""
    root = Path(knowledge_dir)
    if not root.exists():
        return []
    files: List[Path] = []
    for path in sorted(root.rglob("*.md")):
        rel_parts = path.relative_to(root).parts
        if any(part in _SKIP_PARTS or part.startswith(".") for part in rel_parts):
            continue
        if path.is_file():
            files.append(path)
    return files


def _sections(md_text: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Разбить markdown на (заголовок документа, [(заголовок раздела, текст)]).

    Заголовок раздела включается в текст раздела — это помогает и BM25,
    и векторному поиску.
    """
    doc_title = ""
    sections: List[Tuple[str, str]] = []
    cur_head = ""
    cur_buf: List[str] = []

    for line in md_text.splitlines():
        m = _HEADER_RE.match(line)
        if m:
            if cur_buf:
                sections.append((cur_head, "\n".join(cur_buf).strip()))
                cur_buf = []
            cur_head = m.group(2).strip()
            if not doc_title:
                doc_title = cur_head
            cur_buf.append(line)
        else:
            cur_buf.append(line)
    if cur_buf:
        sections.append((cur_head, "\n".join(cur_buf).strip()))
    return doc_title, sections


def _window(text: str, size: int, overlap: int) -> List[str]:
    """Нарезать текст окнами с перекрытием, не разрывая слова."""
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []
    out: List[str] = []
    n = len(text)
    start = 0
    while start < n:
        end = min(start + size, n)
        if end < n:
            # стараемся не рвать по середине слова
            sp = text.rfind(" ", start, end)
            if sp != -1 and sp > start + size // 2:
                end = sp
        piece = text[start:end].strip()
        if piece:
            out.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return out


def build_chunks(config: RagConfig) -> List[Chunk]:
    """Собрать чанки из всех markdown-файлов каталога знаний."""
    chunks: List[Chunk] = []
    root = Path(config.knowledge_dir)
    for path in iter_knowledge_files(root):
        try:
            md = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        source = path.relative_to(root).as_posix()
        _doc_title, sections = _sections(md)
        for head, body in sections:
            if not body.strip():
                continue
            windows = _window(body, config.chunk_size, config.chunk_overlap)
            base = f"{source}#{slug(head)}"
            for i, text in enumerate(windows):
                cid = base if len(windows) == 1 else f"{base}-{i}"
                chunks.append(
                    Chunk(id=cid, source=source, section=head, text=text)
                )
    return chunks
