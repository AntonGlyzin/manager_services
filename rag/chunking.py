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


_WHITESPACE = ("\n", " ", "\t", "\r")


def _last_whitespace(text: str, start: int, stop: int) -> int:
    """Позиция последнего пробельного символа в ``text[start:stop]`` (или -1)."""
    best = -1
    for ch in _WHITESPACE:
        pos = text.rfind(ch, start, stop)
        if pos > best:
            best = pos
    return best


def _find_end(text: str, start: int, limit: int) -> int:
    """Подобрать конец окна <= ``limit`` по границе строки/предложения/слова.

    Приоритет: перенос строки → конец предложения → пробел. Граница ищется
    только во второй половине окна, чтобы чанки не получались слишком
    короткими; если пробелов нет вообще (длинный токен) — жёсткий рез.
    """
    min_pos = start + max(1, (limit - start) // 2)
    # 1. Перенос строки (сохраняем markdown-строки/пункты целиком, если можно).
    cut = text.rfind("\n", start, limit)
    if cut > min_pos:
        return cut
    # 2. Конец предложения: знак препинания + пробел/перенос. Маркеры
    # нумерованных списков («1.», «2.») концом предложения не считаем, чтобы
    # чанк не заканчивался висящим «3.» перед своим пунктом.
    best_sentence = -1
    for match in re.finditer(r"[.!?…](?=\s)", text[start:limit]):
        pos = start + match.end()
        if pos <= min_pos:
            continue
        token_start = pos - 1
        while token_start > start and not text[token_start - 1].isspace():
            token_start -= 1
        token = text[token_start:pos]
        if token[:-1].isdigit() and token[-1] in ".)":
            continue
        best_sentence = pos
    if best_sentence != -1:
        return best_sentence
    # 3. Последний пробельный символ во второй половине окна.
    cut = _last_whitespace(text, start, limit)
    if cut > min_pos:
        return cut
    # 4. Пробел в любой части окна (кроме самого начала) — лишь бы не рвать слово.
    cut = _last_whitespace(text, start + 1, limit)
    if cut != -1:
        return cut
    # 5. Одно длинное слово без пробелов — вынужденный жёсткий рез.
    return limit


def _next_start(text: str, end: int, overlap: int, prev_start: int) -> int:
    """Начало следующего окна с перекрытием, выровненное по границе слова."""
    target = end - max(0, overlap)
    # Всегда двигаемся вперёд, иначе возможен бесконечный цикл.
    if target <= prev_start:
        target = prev_start + 1
    start = max(0, min(target, len(text)))
    # Если попали внутрь слова — отступаем к его началу (перекрытие чуть
    # больше заданного, зато слово не разрезано). Если начало слова уже
    # было в предыдущем окне — переходим к следующему слову.
    if (
        0 < start < len(text)
        and not text[start].isspace()
        and not text[start - 1].isspace()
    ):
        sp = _last_whitespace(text, 0, start)
        candidate = sp + 1 if sp != -1 else 0
        if candidate > prev_start:
            start = candidate
        else:
            while start < end and not text[start].isspace():
                start += 1
    while start < end and text[start].isspace():
        start += 1
    if start <= prev_start:
        # Страховка: перейти к началу следующего слова после прошлого старта.
        pos = prev_start + 1
        while pos < end and not text[pos].isspace():
            pos += 1
        while pos < end and text[pos].isspace():
            pos += 1
        start = pos
    return min(start, end)


def _window(text: str, size: int, overlap: int) -> List[str]:
    """Нарезать текст окнами с перекрытием, не разрывая слова."""
    text = text.strip()
    size = max(1, int(size))
    overlap = max(0, int(overlap))
    if len(text) <= size:
        return [text] if text else []
    out: List[str] = []
    n = len(text)
    start = 0
    while start < n:
        end = min(start + size, n)
        if end < n:
            end = _find_end(text, start, end)
            if end <= start:
                end = min(start + size, n)
        piece = text[start:end].strip()
        if piece:
            out.append(piece)
        if end >= n:
            break
        start = _next_start(text, end, overlap, start)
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
