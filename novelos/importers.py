"""Zero-LLM TXT / Markdown manuscript parser and atomic importer."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

_VOLUME_CN_RE = re.compile(
    r"^(?:#\s*)?第\s*([零一二三四五六七八九十百千万0-9]+)\s*[卷部篇]\s*(?:[:：\-—·]\s*|\s+)?(.*)$"
)
_CHAPTER_CN_RE = re.compile(
    r"^(?:##\s*)?第\s*([零一二三四五六七八九十百千万0-9]+)\s*[章回节]\s*(?:[:：\-—·]\s*|\s+)?(.*)$"
)
_CHAPTER_EN_RE = re.compile(
    r"^(?:##\s*)?Chapter\s+([0-9]+)\s*(?:[:：\-—·]\s*|\s+)?(.*)$",
    re.IGNORECASE,
)
_MD_H1_RE = re.compile(r"^#\s+(.+)$")
_MD_H2_RE = re.compile(r"^##\s+(.+)$")


def _clean_heading_title(raw: str) -> str:
    return re.sub(r"^[《「\s]+|[》」\s]+$", "", (raw or "").strip())


def parse_manuscript_text(text: str, *, default_title: str = "导入作品") -> dict[str, Any]:
    """Split a TXT or Markdown manuscript into volumes and chapters without LLM calls."""
    from .db import count_words

    normalized = (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")

    detected_title = (default_title or "").strip() or "导入作品"
    premise_lines: list[str] = []
    volumes: list[dict[str, Any]] = []
    chapters: list[dict[str, Any]] = []
    warnings: list[str] = []

    current_vol_idx: int | None = None
    current_ch: dict[str, Any] | None = None
    saw_heading = False

    def _flush_chapter() -> None:
        nonlocal current_ch
        if current_ch is None:
            return
        body = "\n".join(current_ch["lines"]).strip()
        wc = count_words(body)
        chapters.append(
            {
                "chapter_no": len(chapters) + 1,
                "title": current_ch["title"],
                "content": body,
                "word_count": wc,
                "volume_index": current_ch["volume_index"],
            }
        )
        current_ch = None

    for raw_line in lines:
        stripped = raw_line.strip()

        # Check volume heading first
        m_vol = _VOLUME_CN_RE.match(stripped)
        if m_vol and len(stripped) <= 60:
            _flush_chapter()
            saw_heading = True
            vol_label = _clean_heading_title(m_vol.group(2)) or f"第{m_vol.group(1)}卷"
            current_vol_idx = len(volumes)
            volumes.append(
                {
                    "volume_no": len(volumes) + 1,
                    "title": vol_label,
                }
            )
            continue

        # Check chapter heading
        m_ch = _CHAPTER_CN_RE.match(stripped) or _CHAPTER_EN_RE.match(stripped)
        if m_ch and len(stripped) <= 80:
            _flush_chapter()
            saw_heading = True
            ch_title = _clean_heading_title(m_ch.group(2)) or f"第{len(chapters) + 1}章"
            current_ch = {
                "title": ch_title,
                "volume_index": current_vol_idx,
                "lines": [],
            }
            continue

        # Check Markdown H2 as chapter heading
        m_h2 = _MD_H2_RE.match(stripped)
        if m_h2 and len(stripped) <= 80:
            _flush_chapter()
            saw_heading = True
            raw_h2 = _clean_heading_title(m_h2.group(1))
            ch_sub = _CHAPTER_CN_RE.match(raw_h2) or _CHAPTER_EN_RE.match(raw_h2)
            ch_title = _clean_heading_title(ch_sub.group(2)) if ch_sub else raw_h2
            current_ch = {
                "title": ch_title or f"第{len(chapters) + 1}章",
                "volume_index": current_vol_idx,
                "lines": [],
            }
            continue

        # Check Markdown H1 before any chapter as book title
        if not saw_heading:
            m_h1 = _MD_H1_RE.match(stripped)
            if m_h1 and len(stripped) <= 80 and not premise_lines:
                candidate = _clean_heading_title(m_h1.group(1))
                if candidate and (not default_title or default_title == "导入作品"):
                    detected_title = candidate
                continue
            premise_lines.append(raw_line)
            continue

        if current_ch is not None:
            current_ch["lines"].append(raw_line)

    _flush_chapter()

    premise = "\n".join(premise_lines).strip()
    if not chapters:
        full_body = normalized.strip()
        if full_body:
            chapters.append(
                {
                    "chapter_no": 1,
                    "title": "正文",
                    "content": full_body,
                    "word_count": count_words(full_body),
                    "volume_index": None,
                }
            )
            premise = ""
            warnings.append("未识别到明显章标题（如「第1章 ...」或「## ...」），已作为单章导入")
        else:
            warnings.append("稿件内容为空")
    elif len(premise) > 800:
        warnings.append("首个章标题前有较长文本，已截取前 800 字作为作品简介")
        premise = premise[:800].strip()

    total_words = sum(int(c["word_count"]) for c in chapters)
    return {
        "title": detected_title,
        "premise": premise,
        "volumes": volumes,
        "chapters": chapters,
        "total_words": total_words,
        "warnings": warnings,
    }


def preview_manuscript_import(text: str, *, title: str = "") -> dict[str, Any]:
    """Return a lightweight preview of parsed volumes and chapters before committing import."""
    parsed = parse_manuscript_text(text, default_title=title or "导入作品")
    preview_chapters = [
        {
            "chapter_no": c["chapter_no"],
            "title": c["title"],
            "word_count": c["word_count"],
            "volume_index": c["volume_index"],
            "excerpt": re.sub(r"\s+", " ", c["content"])[:80],
        }
        for c in parsed["chapters"]
    ]
    return {
        "title": (title or "").strip() or parsed["title"],
        "premise": parsed["premise"],
        "volumes": parsed["volumes"],
        "chapter_count": len(parsed["chapters"]),
        "total_words": parsed["total_words"],
        "chapters": preview_chapters,
        "warnings": parsed["warnings"],
    }


def import_manuscript(
    conn: sqlite3.Connection,
    *,
    text: str,
    title: str = "",
    genre: str = "",
    pov: str = "第三人称限知",
    target_chapter_words: int = 2800,
    book_id: str | None = None,
) -> dict[str, Any]:
    """Atomically import a TXT/Markdown manuscript into a new book or append to an existing book."""
    from .db import _next_chapter_no, _touch_book, create_book, create_chapter, get_book
    from .longform import upsert_volume

    parsed = parse_manuscript_text(text, default_title=title or "导入作品")
    if not parsed["chapters"]:
        raise ValueError("稿件内容为空，无法导入")

    final_title = (title or "").strip() or parsed["title"]
    try:
        if book_id:
            book = get_book(conn, book_id)
            target_book_id = book["id"]
            vol_no_offset = int(
                conn.execute(
                    "SELECT COALESCE(MAX(volume_no), 0) AS m FROM volumes WHERE book_id = ?",
                    (target_book_id,),
                ).fetchone()["m"]
            )
            ch_no_offset = _next_chapter_no(conn, target_book_id) - 1
        else:
            book = create_book(
                conn,
                {
                    "title": final_title,
                    "genre": (genre or "").strip(),
                    "premise": parsed["premise"],
                    "pov": (pov or "第三人称限知").strip() or "第三人称限知",
                    "target_chapter_words": max(200, int(target_chapter_words or 2800)),
                },
                commit=False,
            )
            target_book_id = book["id"]
            vol_no_offset = 0
            ch_no_offset = 0

        created_volumes: list[dict[str, Any]] = []
        vol_id_by_idx: dict[int, str] = {}
        for idx, vol in enumerate(parsed["volumes"]):
            v = upsert_volume(
                conn,
                target_book_id,
                {
                    "volume_no": vol_no_offset + int(vol["volume_no"]),
                    "title": vol["title"],
                },
                commit=False,
            )
            created_volumes.append(v)
            vol_id_by_idx[idx] = v["id"]

        created_chapters: list[dict[str, Any]] = []
        for idx, ch in enumerate(parsed["chapters"], start=1):
            vol_idx = ch.get("volume_index")
            vol_id = vol_id_by_idx.get(vol_idx) if vol_idx is not None else None
            content = ch["content"]
            created_chapters.append(
                create_chapter(
                    conn,
                    target_book_id,
                    {
                        "chapter_no": ch_no_offset + idx,
                        "title": ch["title"],
                        "content": content,
                        "status": "draft" if content.strip() else "outline",
                        "volume_id": vol_id,
                    },
                    commit=False,
                )
            )

        _touch_book(conn, target_book_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "book": get_book(conn, target_book_id),
        "volumes": created_volumes,
        "chapters": [
            {k: v for k, v in ch.items() if k != "content"}
            for ch in created_chapters
        ],
        "imported_chapters": len(created_chapters),
        "total_words": parsed["total_words"],
    }
