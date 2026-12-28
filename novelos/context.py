"""Zero-LLM 5-layer high-signal context brief assembler for both Web AI & External Agents."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from typing import Any

from .craft import analyze_prose_text
from .db import (
    _search_fts_chapters,
    get_book,
    get_chapter,
    list_characters,
    list_lore,
    list_threads,
)
from .longform import get_character_states_before_chapter, list_volumes
from .prompts import WRITER_CRAFT_GUIDE

PREVIOUS_TAIL_CHARS = 1200
MAX_BRIEF_CHARS = 24000
RECENT_SUMMARY_WINDOW = 5


def _tail_excerpt(text: str, max_chars: int = PREVIOUS_TAIL_CHARS) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    window = cleaned[-max_chars:]
    para_break = window.find("\n\n")
    if 0 < para_break < len(window) // 2:
        return window[para_break + 2 :].strip()
    nl = window.find("\n")
    if 0 < nl < len(window) // 3:
        return window[nl + 1 :].strip()
    return window.strip()


_CJK_3_RE = re.compile(r"^[\u4e00-\u9fff]{3}$")


def _select_characters(
    characters: list[dict[str, Any]],
    match_blob: str,
) -> list[dict[str, Any]]:
    suffix_counts: Counter[str] = Counter()
    for ch in characters:
        name = (ch.get("name") or "").strip()
        if _CJK_3_RE.match(name):
            suffix_counts[name[-2:]] += 1

    selected: list[dict[str, Any]] = []
    for ch in characters:
        name = (ch.get("name") or "").strip()
        given_match = bool(
            _CJK_3_RE.match(name) and suffix_counts[name[-2:]] == 1 and name[-2:] in match_blob
        )
        if ch.get("always_include") or (name and name in match_blob) or given_match:
            selected.append(ch)
    if not selected:
        selected = characters[:6]
    return selected


def _select_lore(
    lore_entries: list[dict[str, Any]],
    match_blob: str,
) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for entry in lore_entries:
        if entry.get("always_include"):
            selected.append(entry)
            continue
        title = (entry.get("title") or "").strip()
        kw_raw = entry.get("keywords") or ""
        keywords = [k.strip() for k in kw_raw.replace("，", ",").split(",") if k.strip()]
        if (title and title in match_blob) or any(k in match_blob for k in keywords):
            selected.append(entry)
    return selected[:10]


def _format_character(ch: dict[str, Any]) -> str:
    lines = [f"### {ch['name']}（{ch.get('role') or '配角'}）"]
    mapping = (
        ("设定与动机", ch.get("profile")),
        ("说话语气与台词风格", ch.get("voice")),
        ("秘密与弱点", ch.get("secrets")),
        ("关系张力", ch.get("relationships")),
        ("当前状态", ch.get("current_state")),
    )
    for label, val in mapping:
        v = str(val or "").strip()
        if v:
            lines.append(f"- **{label}**：{v}")
    return "\n".join(lines)


def _format_lore(entry: dict[str, Any]) -> str:
    cat = entry.get("category") or "world_rule"
    return f"- **[{cat}] {entry['title']}**：{(entry.get('content') or '').strip()}"


def _thread_overdue_gap(thread: dict[str, Any], current_no: int) -> int:
    intro = thread.get("introduced_chapter")
    if intro is None:
        return 0
    try:
        gap = int(current_no) - int(intro)
    except (TypeError, ValueError):
        return 0
    return gap if gap >= 5 else 0


def _format_thread(thread: dict[str, Any], current_no: int = 1) -> str:
    intro = f"第{thread['introduced_chapter']}章" if thread.get("introduced_chapter") else "早期"
    gap = _thread_overdue_gap(thread, current_no)
    overdue_tag = f"· 已埋{gap}章未收" if gap >= 5 else ""
    desc = thread.get("description") or ""
    parts = [f"- **[{thread['kind']}/{thread['status']}] {thread['title']}**（埋于{intro}{overdue_tag}）：{desc}"]
    if (thread.get("payoff_plan") or "").strip():
        parts.append(f"  - 回收方向：{thread['payoff_plan'].strip()}")
    return "\n".join(parts)


def _chapter_summary_text(ch: dict[str, Any]) -> tuple[str, bool]:
    """Return summary text and whether it is a zero-LLM fallback excerpt (unextracted)."""
    sm = (ch.get("summary") or "").strip()
    if sm:
        return sm, False
    outline = re.sub(r"\s+", " ", (ch.get("outline") or "").strip())
    if outline:
        excerpt = outline[:140] + ("…" if len(outline) > 140 else "")
        return f"（未提炼摘要·节选）{excerpt}", True
    content = (ch.get("content") or "").strip()
    if content:
        flat = re.sub(r"\s+", " ", content)
        if len(flat) <= 140:
            excerpt = flat
        else:
            excerpt = f"{flat[:68]} …… {flat[-68:]}"
        return f"（未提炼摘要·节选）{excerpt}", True
    return "（暂无摘要）", True


def build_chapter_brief(
    conn: sqlite3.Connection,
    book_id: str,
    chapter_id: str,
    *,
    include_current_draft: bool = False,
    include_craft_guide: bool = False,
    max_chars: int = MAX_BRIEF_CHARS,
) -> dict[str, Any]:
    """Assemble a clean, high-signal 5-layer Markdown brief for writing or planning a chapter."""
    book = get_book(conn, book_id)
    chapter = get_chapter(conn, chapter_id)
    if chapter["book_id"] != book_id:
        raise ValueError("chapter does not belong to book")
    current_no = int(chapter["chapter_no"])

    all_chapters = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, chapter_no, title, outline, summary, timeline_marker, content, word_count, status, volume_id
            FROM chapters
            WHERE book_id = ? AND chapter_no < ?
            ORDER BY chapter_no ASC
            """,
            (book_id, current_no),
        ).fetchall()
    ]
    prev_chapter = all_chapters[-1] if all_chapters and all_chapters[-1]["chapter_no"] == current_no - 1 else (
        all_chapters[-1] if all_chapters else None
    )
    prev_tail = _tail_excerpt(prev_chapter["content"] if prev_chapter else "", PREVIOUS_TAIL_CHARS)

    recent_chapters = all_chapters[-RECENT_SUMMARY_WINDOW:]
    older_chapters = all_chapters[:-RECENT_SUMMARY_WINDOW] if len(all_chapters) > RECENT_SUMMARY_WINDOW else []

    recent_summary_blob = "\n".join(f"{c['title']} {c['summary']}" for c in recent_chapters[-2:])
    match_blob = "\n".join(
        [
            chapter.get("title") or "",
            chapter.get("outline") or "",
            prev_tail,
            recent_summary_blob,
        ]
    )

    volumes = list_volumes(conn, book_id)
    vol_by_id = {str(v["id"]): v for v in volumes}
    current_vol_id = str(chapter.get("volume_id") or "")
    current_vol = vol_by_id.get(current_vol_id) if current_vol_id else None

    state_overrides = get_character_states_before_chapter(conn, book_id, current_no)
    raw_selected_characters = _select_characters(list_characters(conn, book_id), match_blob)
    selected_characters: list[dict[str, Any]] = []
    temporal_state_applied = 0
    for ch_item in raw_selected_characters:
        cid = str(ch_item.get("id") or "")
        if cid in state_overrides:
            ch_copy = dict(ch_item)
            ch_copy["current_state"] = state_overrides[cid]
            selected_characters.append(ch_copy)
            temporal_state_applied += 1
        else:
            selected_characters.append(ch_item)
    selected_lore = _select_lore(list_lore(conn, book_id), match_blob)
    raw_active_threads = [t for t in list_threads(conn, book_id) if t.get("status") in ("open", "escalated")]

    def _thread_sort_key(t: dict[str, Any]) -> tuple[bool, int, int, int, int]:
        title = (t.get("title") or "").strip()
        desc = (t.get("description") or "").strip()
        matched = bool((title and title in match_blob) or (title and len(title) >= 2 and title in desc))
        # Prioritize threads mentioned in current chapter's outline/tail/recent summary.
        title_hit = bool(title and title in match_blob)
        if not title_hit and matched:
            title_hit = any(
                ch.get("name") and ch["name"] in desc
                for ch in selected_characters
                if ch.get("name") in match_blob
            )
        esc_rank = 0 if t.get("status") == "escalated" else 1
        main_rank = 0 if t.get("kind") == "main_plot" else 1
        gap = _thread_overdue_gap(t, current_no)
        intro_no = int(t["introduced_chapter"]) if t.get("introduced_chapter") is not None else 9999
        return (not title_hit, esc_rank, main_rank, -gap, intro_no)

    active_threads = sorted(raw_active_threads, key=_thread_sort_key)
    overdue_thread_count = sum(1 for t in active_threads if _thread_overdue_gap(t, current_no) >= 5)

    # Cross-chapter FTS recall strictly from chapters older than the immediate previous chapter.
    recalled_passages: list[dict[str, Any]] = []
    recall_query = (chapter.get("outline") or chapter.get("title") or "").strip()
    if recall_query and prev_chapter is not None and current_no > 2:
        recalled_passages = _search_fts_chapters(
            conn,
            book_id,
            recall_query,
            max_chapter_no=int(prev_chapter["chapter_no"]),
            limit=3,
        )

    # Layer 1: Book bible & hard rules
    bible_lines = [
        "## 一、书本定位与硬铁律",
        f"- **书名**：《{book['title']}》",
    ]
    if book.get("genre"):
        bible_lines.append(f"- **题材**：{book['genre']}")
    if book.get("pov"):
        bible_lines.append(f"- **默认视角**：{book['pov']}")
    bible_lines.append(f"- **目标章字数**：约 {book.get('target_chapter_words') or 2800} 字")
    if book.get("premise"):
        bible_lines.append(f"- **核心卖点**：{book['premise'].strip()}")
    if book.get("writing_rules"):
        bible_lines.append(f"\n**写作铁律**：\n{book['writing_rules'].strip()}")

    # Optional Layer 2: Style sample
    style_section = ""
    if (book.get("style_sample") or "").strip():
        style_section = (
            "## 二、文风参考锚点（只对齐语感、叙事距离与节奏，严禁抄情节）\n\n"
            + book["style_sample"].strip()
        )

    # Layer 3: Characters
    char_section = ""
    if selected_characters:
        char_section = "## 三、本章出场与核心角色\n\n" + "\n\n".join(
            _format_character(c) for c in selected_characters
        )

    # Layer 4: Lore & open threads
    lore_blocks: list[str] = []
    if selected_lore:
        lore_blocks.append("### 相关世界观与设定\n" + "\n".join(_format_lore(item) for item in selected_lore))
    if active_threads:
        lore_blocks.append("### 未完伏笔与主线\n" + "\n".join(_format_thread(t, current_no) for t in active_threads))
    lore_section = "## 四、世界观与伏笔台账\n\n" + "\n\n".join(lore_blocks) if lore_blocks else ""

    # Layer 5: Story continuity (trimmable older volume/chapter summaries & recalled snippets + sacred prev tail)
    recent_vol_ids = {str(c.get("volume_id") or "") for c in recent_chapters if c.get("volume_id")}
    if current_vol_id:
        recent_vol_ids.add(current_vol_id)

    collapsed_vol_chapters: dict[str, list[dict[str, Any]]] = {}
    remaining_older_chapters: list[dict[str, Any]] = []
    for c in older_chapters:
        vid = str(c.get("volume_id") or "")
        vol = vol_by_id.get(vid) if vid else None
        if (
            vol is not None
            and vid not in recent_vol_ids
            and (vol.get("summary") or "").strip()
        ):
            collapsed_vol_chapters.setdefault(vid, []).append(c)
        else:
            remaining_older_chapters.append(c)

    older_volume_lines: list[str] = []
    for vid in sorted(
        collapsed_vol_chapters.keys(),
        key=lambda k: int(vol_by_id[k]["volume_no"]),
    ):
        vol = vol_by_id[vid]
        chs = collapsed_vol_chapters[vid]
        first_no = chs[0]["chapter_no"]
        last_no = chs[-1]["chapter_no"]
        older_volume_lines.append(
            f"- **第{vol['volume_no']}卷《{vol['title'] or '未命名'}》**"
            f"（第{first_no}–{last_no}章）：{vol['summary'].strip()}"
        )

    unextracted_chapter_count = 0
    older_lines = []
    for c in remaining_older_chapters:
        tm = f"[{c['timeline_marker']}]" if c.get("timeline_marker") else ""
        sm, is_fallback = _chapter_summary_text(c)
        if is_fallback and ((c.get("content") or "").strip() or (c.get("outline") or "").strip()):
            unextracted_chapter_count += 1
        older_lines.append(f"- 第{c['chapter_no']}章《{c['title'] or '未命名'}》{tm}：{sm}")

    recent_lines = []
    for c in recent_chapters:
        tm = f"（{c['timeline_marker']}）" if c.get("timeline_marker") else ""
        sm, is_fallback = _chapter_summary_text(c)
        if is_fallback and ((c.get("content") or "").strip() or (c.get("outline") or "").strip()):
            unextracted_chapter_count += 1
        recent_lines.append(f"- **第{c['chapter_no']}章《{c['title'] or '未命名'}》**{tm}：{sm}")

    recall_lines = [
        f"- 第{p['chapter_no']}章《{p['title'] or '未命名'}》：{p['snippet']}"
        for p in recalled_passages
    ]

    tail_section = ""
    if prev_chapter and prev_tail:
        prev_title = prev_chapter["title"] or "未命名"
        tail_section = (
            f"### 上一章实文尾段（第{prev_chapter['chapter_no']}章《{prev_title}》·硬接续锚点）\n"
            f"> 必须直接紧接以下场景、时间与情绪余温往下写：\n\n{prev_tail}"
        )

    # Lightweight drift guard over the most recent <= 3 prose chapters (never touches tail or outline)
    target_words = int(book.get("target_chapter_words") or 2800)
    recent_drift_warnings: list[str] = []
    recent_prose_reps = [
        analyze_prose_text(str(c.get("content") or ""), target_words=target_words, chapter_no=int(c["chapter_no"]))
        for c in recent_chapters[-3:]
        if str(c.get("content") or "").strip()
    ]
    if recent_prose_reps:
        if any(int(r.get("markdown_hit_count") or 0) > 0 for r in recent_prose_reps):
            recent_drift_warnings.append(
                "最近章节检出 Markdown 语法残留（**/反引号/列表），本章正文必须 100% 纯文本输出，禁止任何排版符号。"
            )
        avg_excl_1k = sum(float(r.get("exclamation_per_1k") or 0.0) for r in recent_prose_reps) / len(recent_prose_reps)
        total_dbl_excl = sum(int(r.get("double_exclamation_count") or 0) for r in recent_prose_reps)
        if avg_excl_1k >= 9.0 or total_dbl_excl >= 2:
            recent_drift_warnings.append(
                "最近章节叹号密度偏高，本章请刻意压低感叹号并禁用双叹号（！！），改用动作与停顿写张力。"
            )
        if len(recent_prose_reps) >= 2:
            avg_recent_w = sum(int(r.get("word_count") or 0) for r in recent_prose_reps) / len(recent_prose_reps)
            if avg_recent_w < 0.82 * target_words:
                recent_drift_warnings.append(
                    f"最近章节均字数偏短（约 {int(round(avg_recent_w))} 字，低于目标 {target_words} 字），"
                    "本章请把核心冲突与对白演透，勿赶工缩水。"
                )
    critiqued_ids = {
        str(r["chapter_id"])
        for r in conn.execute(
            "SELECT DISTINCT chapter_id FROM chapter_critiques WHERE book_id = ?",
            (book_id,),
        ).fetchall()
    }
    trailing_unreviewed_drafts = 0
    for c in reversed(all_chapters):
        if not str(c.get("content") or "").strip():
            continue
        if str(c.get("status") or "draft") == "draft" and str(c["id"]) not in critiqued_ids:
            trailing_unreviewed_drafts += 1
        else:
            break
    if trailing_unreviewed_drafts >= 5:
        recent_drift_warnings.append(
            f"最近已连续 {trailing_unreviewed_drafts} 章正文处于草稿态且未落审读记录，"
            "建议先抽查关键章并调用 save_chapter_critique 落库审读与微调定稿，再继续推进后续章节。"
        )
    recent_drift_warnings = recent_drift_warnings[:4]

    # Layer 6: Current chapter target & outline (never trimmed)
    target_lines = [
        f"## 六、本章任务：第{current_no}章《{chapter['title'] or '待起名'}》",
        f"- **目标字数**：约 {target_words} 字",
    ]
    if current_vol is not None:
        vol_line = f"- **所属分卷**：第{current_vol['volume_no']}卷《{current_vol['title'] or '未命名'}》"
        target_lines.append(vol_line)
        if (current_vol.get("goal") or "").strip():
            target_lines.append(f"- **本卷主线目标**：{current_vol['goal'].strip()}")
    if chapter.get("timeline_marker"):
        target_lines.append(f"- **时间与地点锚点**：{chapter['timeline_marker']}")
    if (chapter.get("outline") or "").strip():
        target_lines.append(f"\n### 本章细纲\n{chapter['outline'].strip()}")
    else:
        target_lines.append("\n### 本章细纲\n（暂未填写细纲，请紧接前文与未完伏笔自然推进关键冲突。）")

    if recent_drift_warnings:
        target_lines.append(
            "\n### 近期质量纠偏提醒\n" + "\n".join(f"- {w}" for w in recent_drift_warnings)
        )

    if include_current_draft and (chapter.get("content") or "").strip():
        target_lines.append(f"\n### 当前已写草稿\n{chapter['content'].strip()}")

    craft_section = f"## 七、写作手艺提示\n{WRITER_CRAFT_GUIDE}" if include_craft_guide else ""

    def _assemble(
        ov_lines: list[str],
        o_lines: list[str],
        r_lines: list[str],
        rec_lines: list[str],
    ) -> str:
        hist_parts: list[str] = []
        if ov_lines:
            hist_parts.append("### 前卷总览\n" + "\n".join(ov_lines))
        if o_lines:
            hist_parts.append("### 早期脉络\n" + "\n".join(o_lines))
        if rec_lines:
            hist_parts.append("### 近期章节摘要\n" + "\n".join(rec_lines))
        if r_lines:
            hist_parts.append("### 跨章相关原文片段\n" + "\n".join(r_lines))
        if tail_section:
            hist_parts.append(tail_section)
        history_sec = "## 五、前情脉络与时间线\n\n" + "\n\n".join(hist_parts) if hist_parts else ""
        sections = [
            "\n".join(bible_lines),
            style_section,
            char_section,
            lore_section,
            history_sec,
            "\n".join(target_lines),
            craft_section,
        ]
        return "\n\n---\n\n".join(s for s in sections if s.strip())

    budget = max(2000, int(max_chars))
    brief_md = _assemble(older_volume_lines, older_lines, recall_lines, recent_lines)
    trimmed = False
    while len(brief_md) > budget and (
        older_lines or recall_lines or older_volume_lines or len(recent_lines) > 2
    ):
        trimmed = True
        if older_lines:
            older_lines.pop(0)
        elif recall_lines:
            recall_lines.pop()
        elif older_volume_lines:
            older_volume_lines.pop(0)
        else:
            recent_lines.pop(0)
        brief_md = _assemble(older_volume_lines, older_lines, recall_lines, recent_lines)

    return {
        "book_id": book_id,
        "chapter_id": chapter_id,
        "chapter_no": current_no,
        "brief_markdown": brief_md,
        "stats": {
            "char_count": len(brief_md),
            "trimmed": trimmed,
            "character_count": len(selected_characters),
            "lore_count": len(selected_lore),
            "thread_count": len(active_threads),
            "recent_summary_count": len(recent_lines),
            "older_summary_count": len(older_lines),
            "volume_summary_count": len(older_volume_lines),
            "recalled_passage_count": len(recall_lines),
            "unextracted_chapter_count": unextracted_chapter_count,
            "overdue_thread_count": overdue_thread_count,
            "temporal_state_applied": temporal_state_applied,
            "trailing_unreviewed_drafts": trailing_unreviewed_drafts,
            "drift_warning_count": len(recent_drift_warnings),
            "has_previous_tail": bool(prev_tail),
            "previous_chapter_no": prev_chapter["chapter_no"] if prev_chapter else None,
        },
        "recent_drift_warnings": recent_drift_warnings,
        "selected_characters": [c["name"] for c in selected_characters],
        "selected_lore": [item["title"] for item in selected_lore],
        "active_threads": [t["title"] for t in active_threads],
        "recalled_passages": recalled_passages[: len(recall_lines)],
    }
