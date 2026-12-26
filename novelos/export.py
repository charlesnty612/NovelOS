"""Export book chapters & bible into Markdown, plain TXT, or JSON."""

from __future__ import annotations

import json
import re
import sqlite3

from .db import get_book_overview, list_chapters


def _safe_filename(title: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", (title or "novel").strip()).strip("_")
    return cleaned or "novel"


def export_book(conn: sqlite3.Connection, book_id: str, fmt: str = "md") -> tuple[str, str, str]:
    """Return (filename, media_type, content)."""
    overview = get_book_overview(conn, book_id)
    book = overview["book"]
    chapters = list_chapters(conn, book_id, include_content=True)
    stem = _safe_filename(book["title"])
    mode = (fmt or "md").strip().lower()

    if mode == "json":
        payload = {
            "book": book,
            "characters": overview["characters"],
            "lore": overview["lore"],
            "threads": overview["threads"],
            "chapters": chapters,
        }
        return (
            f"{stem}.json",
            "application/json; charset=utf-8",
            json.dumps(payload, ensure_ascii=False, indent=2),
        )

    if mode == "txt":
        parts = [book["title"]]
        if book.get("premise"):
            parts.append(book["premise"].strip())
        parts.append("")
        for ch in chapters:
            heading = f"第{ch['chapter_no']}章 {ch['title']}".strip()
            parts.append(heading)
            parts.append("")
            parts.append((ch.get("content") or ch.get("outline") or "").strip())
            parts.append("\n" + "=" * 24 + "\n")
        return f"{stem}.txt", "text/plain; charset=utf-8", "\n".join(parts).strip() + "\n"

    # Default: Markdown
    lines = [f"# 《{book['title']}》", ""]
    if book.get("genre"):
        lines.append(f"- 题材：{book['genre']}")
    if book.get("premise"):
        lines.append(f"- 简介：{book['premise'].strip()}")
    lines.append(f"- 章节数：{len(chapters)}  |  总字数：{book.get('total_words') or 0}")
    lines.append("")
    for ch in chapters:
        heading = f"## 第{ch['chapter_no']}章 {ch['title']}".strip()
        lines.extend([heading, ""])
        body = (ch.get("content") or "").strip()
        if body:
            lines.append(body)
        elif (ch.get("outline") or "").strip():
            lines.append(f"> 【细纲】\n>\n> {ch['outline'].strip()}")
        lines.append("")
    return f"{stem}.md", "text/markdown; charset=utf-8", "\n".join(lines).strip() + "\n"
