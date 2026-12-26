"""Export book chapters, volumes & bible into Markdown, plain TXT, JSON, or pure-stdlib DOCX."""

from __future__ import annotations

import io
import json
import re
import sqlite3
import zipfile
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from .db import get_book_overview, list_chapters

DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_INVALID_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _safe_filename(title: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", (title or "novel").strip()).strip("_")
    return cleaned or "novel"


def _xml_text(raw: str) -> str:
    return xml_escape(_INVALID_XML_RE.sub("", raw or ""))


def _docx_para(
    text: str,
    *,
    style: str = "",
    bold: bool = False,
    first_line_chars: int = 0,
    space_after: int = 120,
    size_half_pt: int = 0,
) -> str:
    ppr_parts: list[str] = []
    if style:
        ppr_parts.append(f'<w:pStyle w:val="{style}"/>')
    if first_line_chars > 0:
        ppr_parts.append(f'<w:ind w:firstLineChars="{first_line_chars}"/>')
    if space_after >= 0:
        ppr_parts.append(f'<w:spacing w:after="{space_after}" w:line="360" w:lineRule="auto"/>')
    ppr = f"<w:pPr>{''.join(ppr_parts)}</w:pPr>" if ppr_parts else ""

    rpr_parts = ['<w:rFonts w:ascii="Georgia" w:hAnsi="Georgia" w:eastAsia="Microsoft YaHei"/>']
    if bold:
        rpr_parts.append("<w:b/>")
    if size_half_pt > 0:
        rpr_parts.append(f'<w:sz w:val="{size_half_pt}"/><w:szCs w:val="{size_half_pt}"/>')
    rpr = f"<w:rPr>{''.join(rpr_parts)}</w:rPr>"

    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{_xml_text(text)}</w:t></w:r></w:p>'


def _build_docx_bytes(
    book: dict[str, Any],
    volumes: list[dict[str, Any]],
    chapters: list[dict[str, Any]],
) -> bytes:
    """Generate a valid OOXML .docx archive using only Python stdlib."""
    vol_by_id = {str(v["id"]): v for v in volumes}
    body_parts: list[str] = [
        _docx_para(f"《{book['title']}》", style="Title", bold=True, space_after=180, size_half_pt=40),
    ]
    meta_bits: list[str] = []
    if book.get("genre"):
        meta_bits.append(f"题材：{book['genre']}")
    meta_bits.append(f"章节数：{len(chapters)}")
    meta_bits.append(f"总字数：{book.get('total_words') or 0}")
    body_parts.append(_docx_para("  |  ".join(meta_bits), space_after=120, size_half_pt=20))
    if (book.get("premise") or "").strip():
        body_parts.append(
            _docx_para(f"简介：{book['premise'].strip()}", space_after=240, size_half_pt=21)
        )

    last_vol_id: str | None = None
    for ch in chapters:
        vid = str(ch.get("volume_id") or "")
        if vid and vid != last_vol_id and vid in vol_by_id:
            v = vol_by_id[vid]
            body_parts.append(
                _docx_para(
                    f"第{v['volume_no']}卷 {v['title'] or ''}".strip(),
                    style="Heading1",
                    bold=True,
                    space_after=180,
                    size_half_pt=32,
                )
            )
            last_vol_id = vid
        heading = f"第{ch['chapter_no']}章 {ch['title']}".strip()
        body_parts.append(
            _docx_para(heading, style="Heading2", bold=True, space_after=160, size_half_pt=28)
        )
        raw_body = (ch.get("content") or "").strip()
        if raw_body:
            for para in raw_body.splitlines():
                cleaned = para.strip()
                if cleaned:
                    body_parts.append(
                        _docx_para(cleaned, first_line_chars=200, space_after=100, size_half_pt=24)
                    )
        elif (ch.get("outline") or "").strip():
            body_parts.append(
                _docx_para(
                    f"【细纲】{ch['outline'].strip()}",
                    space_after=140,
                    size_half_pt=21,
                )
            )

    body_parts.append(
        "<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/>"
        "<w:pgMar w:top=\"1440\" w:right=\"1440\" w:bottom=\"1440\" w:left=\"1440\"/></w:sectPr>"
    )

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body_parts)}</w:body></w:document>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        '<w:name w:val="Normal"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/>'
        '<w:basedOn w:val="Normal"/><w:pPr><w:jc w:val="center"/></w:pPr>'
        '<w:rPr><w:b/><w:sz w:val="40"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
        '<w:basedOn w:val="Normal"/><w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/>'
        '<w:basedOn w:val="Normal"/><w:rPr><w:b/><w:sz w:val="28"/></w:rPr></w:style>'
        "</w:styles>"
    )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        "</Types>"
    )
    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    doc_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml.encode("utf-8"))
        zf.writestr("_rels/.rels", root_rels_xml.encode("utf-8"))
        zf.writestr("word/document.xml", document_xml.encode("utf-8"))
        zf.writestr("word/styles.xml", styles_xml.encode("utf-8"))
        zf.writestr("word/_rels/document.xml.rels", doc_rels_xml.encode("utf-8"))
    return buf.getvalue()


def export_book(conn: sqlite3.Connection, book_id: str, fmt: str = "md") -> tuple[str, str, str]:
    """Return (filename, media_type, content) for text formats (md, txt, json)."""
    overview = get_book_overview(conn, book_id)
    book = overview["book"]
    volumes = overview.get("volumes") or []
    vol_by_id = {str(v["id"]): v for v in volumes}
    chapters = list_chapters(conn, book_id, include_content=True)
    stem = _safe_filename(book["title"])
    mode = (fmt or "md").strip().lower()

    if mode == "json":
        payload = {
            "book": book,
            "volumes": volumes,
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
        last_vol_id: str | None = None
        for ch in chapters:
            vid = str(ch.get("volume_id") or "")
            if vid and vid != last_vol_id and vid in vol_by_id:
                v = vol_by_id[vid]
                parts.append(f"【第{v['volume_no']}卷 {v['title'] or ''}】".strip())
                parts.append("")
                last_vol_id = vid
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
    last_vol_id = None
    for ch in chapters:
        vid = str(ch.get("volume_id") or "")
        if vid and vid != last_vol_id and vid in vol_by_id:
            v = vol_by_id[vid]
            lines.extend([f"## 第{v['volume_no']}卷 {v['title'] or ''}".strip(), ""])
            last_vol_id = vid
        prefix = "### " if vid and vid in vol_by_id else "## "
        heading = f"{prefix}第{ch['chapter_no']}章 {ch['title']}".strip()
        lines.extend([heading, ""])
        body = (ch.get("content") or "").strip()
        if body:
            lines.append(body)
        elif (ch.get("outline") or "").strip():
            lines.append(f"> 【细纲】\n>\n> {ch['outline'].strip()}")
        lines.append("")
    return f"{stem}.md", "text/markdown; charset=utf-8", "\n".join(lines).strip() + "\n"


def export_book_bytes(conn: sqlite3.Connection, book_id: str, fmt: str = "md") -> tuple[str, str, bytes]:
    """Return (filename, media_type, content_bytes) for md, txt, json, and docx."""
    mode = (fmt or "md").strip().lower()
    if mode == "docx":
        overview = get_book_overview(conn, book_id)
        book = overview["book"]
        volumes = overview.get("volumes") or []
        chapters = list_chapters(conn, book_id, include_content=True)
        stem = _safe_filename(book["title"])
        return f"{stem}.docx", DOCX_MEDIA_TYPE, _build_docx_bytes(book, volumes, chapters)
    filename, media_type, content = export_book(conn, book_id, mode)
    return filename, media_type, content.encode("utf-8")
