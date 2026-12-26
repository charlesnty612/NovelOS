"""Zero-LLM literary craft & continuity analyzer for Chinese web novels."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from typing import Any

from .db import get_book, get_chapter, list_characters, list_threads

# Curated Chinese AI clichés / tell-don't-show / meta transitions.
# Tuple: (phrase_label, regex_pattern, category)
_CLICHE_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ("五味杂陈", r"五味杂陈", "tell_not_show"),
    ("空气仿佛凝固", r"空气仿佛凝固", "ai_cliche"),
    ("不易察觉", r"不易察觉", "ai_cliche"),
    ("意味深长", r"意味深长", "ai_cliche"),
    ("命运的齿轮", r"命运的齿轮", "meta_transition"),
    ("嘴角勾起一抹", r"嘴角勾起一抹", "ai_cliche"),
    ("嘴角微微上扬", r"嘴角微微上扬", "ai_cliche"),
    ("瞳孔骤缩", r"瞳孔骤缩", "ai_cliche"),
    ("倒吸一口凉气", r"倒吸一口凉气", "ai_cliche"),
    ("心中一凛", r"心中一凛", "tell_not_show"),
    ("心头一震", r"心头一震", "tell_not_show"),
    ("不由自主", r"不由自主", "ai_cliche"),
    ("深深地吸了一口气", r"深深地?吸了一口气", "ai_cliche"),
    ("仿佛有一股无形的", r"仿佛有一股无形的", "ai_cliche"),
    ("寒意从脚底", r"寒意从脚底", "ai_cliche"),
    ("不得不说", r"不得不说", "meta_transition"),
    ("换句话说", r"换句话说", "meta_transition"),
    ("由此可见", r"由此可见", "meta_transition"),
    ("显而易见", r"显而易见", "meta_transition"),
    ("难以言喻", r"难以言喻", "tell_not_show"),
    ("目光如炬", r"目光如炬", "ai_cliche"),
    ("声音冰冷得不带一丝感情", r"声音冰冷得?不带一丝感情", "ai_cliche"),
    ("喉结上下滚动", r"喉结上下?滚动", "ai_cliche"),
    ("指甲深深掐进掌心", r"指甲深深?掐进掌心", "ai_cliche"),
    ("时间仿佛静止", r"时间仿佛静止", "ai_cliche"),
    ("一时间", r"一时间", "meta_transition"),
    ("令人窒息的沉默", r"令人窒息的沉默", "tell_not_show"),
    ("仿佛能滴出水来", r"仿佛能滴出水来", "ai_cliche"),
    ("不寒而栗", r"不寒而栗", "tell_not_show"),
    ("心头猛地一沉", r"心头猛地一沉", "tell_not_show"),
)

_DIALOGUE_START_CHARS = ("“", "「", "『", '"')
_DIALOGUE_SPAN_RE = re.compile(r"“[^”\n]+”|「[^」\n]+」|『[^』\n]+』|\"[^\"\n]+\"")
_NOT_BUT_RE = re.compile(r"不是[^，。！？\n]{1,18}?(?:而是|，是)")
_SIMILE_RE = re.compile(r"仿佛|宛如|似乎|犹如")
_VAGUE_QUANT_RE = re.compile(r"一丝|一抹|一阵")
_SENT_BREAK_CHARS = "。！？；\n"
_CJK_3_RE = re.compile(r"^[\u4e00-\u9fff]{3}$")


def _extract_verbatim_snippet(content: str, start: int, end: int, max_len: int = 45) -> str:
    """Return a short verbatim substring of `content` enclosing [start, end) for exact locating."""
    s = start
    while s > 0 and content[s - 1] not in _SENT_BREAK_CHARS and (start - s) < 20:
        s -= 1
    e = end
    while e < len(content) and content[e] not in _SENT_BREAK_CHARS and (e - end) < 20:
        e += 1
    if e < len(content) and content[e] in "。！？；":
        e += 1
    snippet = content[s:e].strip()
    if len(snippet) > max_len:
        # Keep the matched core intact within max_len.
        core_len = end - start
        if core_len >= max_len:
            return content[start : start + max_len]
        pad = max(0, (max_len - core_len) // 2)
        ns = max(0, start - pad)
        ne = min(len(content), ns + max_len)
        ns = max(0, ne - max_len)
        snippet = content[ns:ne].strip()
    return snippet


def _name_variants_map(characters: list[dict[str, Any]]) -> dict[str, tuple[str, ...]]:
    """Build full name + unambiguous 2-char Chinese given name variants per character."""
    suffix_counts: Counter[str] = Counter()
    for ch in characters:
        name = str(ch.get("name") or "").strip()
        if _CJK_3_RE.match(name):
            suffix_counts[name[-2:]] += 1
    variants: dict[str, tuple[str, ...]] = {}
    for ch in characters:
        name = str(ch.get("name") or "").strip()
        if not name:
            continue
        if _CJK_3_RE.match(name) and suffix_counts[name[-2:]] == 1:
            variants[name] = (name, name[-2:])
        else:
            variants[name] = (name,)
    return variants


def analyze_prose_text(
    content: str,
    *,
    target_words: int = 2800,
    chapter_no: int = 1,
    outline: str = "",
    characters: list[dict[str, Any]] | None = None,
    threads: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run fast, deterministic, zero-LLM literary craft diagnostics on a chapter draft."""
    raw = content or ""
    word_count = len(re.sub(r"\s+", "", raw))
    goal = max(300, int(target_words or 2800))
    char_list = characters or []
    thread_list = threads or []

    if word_count == 0:
        overdue = _find_overdue_threads(thread_list, chapter_no)
        return {
            "status": "empty",
            "word_count": 0,
            "target_words": goal,
            "length_ratio": 0.0,
            "length_status": "empty",
            "craft_score": 0,
            "paragraph_count": 0,
            "avg_paragraph_chars": 0.0,
            "dialogue_ratio": 0.0,
            "short_narrative_ratio": 0.0,
            "max_consecutive_short_narrative": 0,
            "cliche_hits": [],
            "pattern_alerts": [],
            "characters_present": [],
            "missing_outline_characters": [],
            "overdue_threads": overdue,
            "alerts": ["本章尚无正文"],
        }

    paragraphs = [p.strip() for p in re.split(r"\n+", raw) if p.strip()]
    para_lens = [len(re.sub(r"\s+", "", p)) for p in paragraphs]
    avg_para_chars = round(sum(para_lens) / max(len(para_lens), 1), 1)

    narrative_lens: list[int] = []
    cur_short_run = 0
    max_short_run = 0
    for p, p_len in zip(paragraphs, para_lens):
        is_dialogue = p.startswith(_DIALOGUE_START_CHARS)
        if is_dialogue:
            cur_short_run = 0
        else:
            narrative_lens.append(p_len)
            if p_len <= 32:
                cur_short_run += 1
                if cur_short_run > max_short_run:
                    max_short_run = cur_short_run
            else:
                cur_short_run = 0

    short_narr_count = sum(1 for n in narrative_lens if n <= 32)
    short_narr_ratio = round(short_narr_count / len(narrative_lens), 3) if narrative_lens else 0.0

    dialogue_chars = sum(len(re.sub(r"\s+", "", m.group(0))) for m in _DIALOGUE_SPAN_RE.finditer(raw))
    dialogue_ratio = round(min(1.0, dialogue_chars / max(word_count, 1)), 3)

    # AI cliché hits with exact verbatim snippets
    cliche_hits: list[dict[str, Any]] = []
    total_cliche_occ = 0
    for label, pattern, category in _CLICHE_PATTERNS:
        matches = list(re.finditer(pattern, raw))
        if matches:
            count = len(matches)
            total_cliche_occ += count
            first = matches[0]
            cliche_hits.append(
                {
                    "phrase": label,
                    "category": category,
                    "count": count,
                    "snippet": _extract_verbatim_snippet(raw, first.start(), first.end()),
                }
            )
    cliche_hits.sort(key=lambda item: (-item["count"], item["phrase"]))
    cliche_hits = cliche_hits[:12]

    # Sentence-crutch density
    per_k_denom = max(word_count / 1000.0, 0.5)
    pattern_alerts: list[dict[str, Any]] = []
    crutches = (
        ("不是……而是/是……", _NOT_BUT_RE, 3, 1.8, "高频套路反转句，建议改成直接动作或白描"),
        ("仿佛/宛如/似乎/犹如", _SIMILE_RE, 5, 3.5, "虚化比喻词偏密，建议落到具体物象与感官"),
        ("一丝/一抹/一阵", _VAGUE_QUANT_RE, 5, 3.5, "AI 高频虚量词偏密，建议改成具体神态动作"),
    )
    for label, regex, min_cnt, min_rate, tip in crutches:
        cnt = len(regex.findall(raw))
        rate = round(cnt / per_k_denom, 1)
        if cnt >= min_cnt and rate >= min_rate:
            pattern_alerts.append({"label": label, "count": cnt, "per_1k": rate, "tip": tip})

    # Length status
    length_ratio = round(word_count / goal, 2)
    if length_ratio < 0.72:
        length_status = "short"
    elif length_ratio > 1.35:
        length_status = "long"
    else:
        length_status = "ok"

    # Character presence & missing outline characters
    variants_map = _name_variants_map(char_list)
    characters_present: list[str] = []
    missing_outline_characters: list[str] = []
    outline_text = outline or ""
    for name, variants in variants_map.items():
        in_content = any(v in raw for v in variants)
        if in_content:
            characters_present.append(name)
        elif outline_text and any(v in outline_text for v in variants):
            missing_outline_characters.append(name)

    overdue_threads = _find_overdue_threads(thread_list, chapter_no)

    # Heuristic craft score
    score = 100
    score -= min(28, total_cliche_occ * 4)
    choppy_ratio_hit = short_narr_ratio > 0.58 and len(narrative_lens) >= 8
    choppy_run_hit = max_short_run >= 5
    if choppy_ratio_hit:
        score -= 12
    if choppy_run_hit:
        score -= 8
    score -= len(pattern_alerts) * 5
    if length_ratio < 0.65 or length_ratio > 1.45:
        score -= 8
    if word_count >= 500 and (dialogue_ratio < 0.08 or dialogue_ratio > 0.75):
        score -= 6
    craft_score = max(20, min(100, score))

    # Actionable concise alerts (<= 6)
    alerts: list[str] = []
    if total_cliche_occ > 0:
        alerts.append(f"检出 {total_cliche_occ} 处常见 AI 套话/说明书表达，点击词条可直接定位修改")
    if choppy_ratio_hit:
        pct = int(round(short_narr_ratio * 100))
        alerts.append(f"短叙事段占比 {pct}%，偏碎（PPT 断行体），建议合并为 3-5 句自然段")
    elif choppy_run_hit:
        alerts.append(f"存在连续 {max_short_run} 个短叙事段，建议恢复段落呼吸感")
    for pa in pattern_alerts:
        alerts.append(f"「{pa['label']}」出现 {pa['count']} 次（{pa['per_1k']}/千字），{pa['tip']}")
    if length_status == "short":
        alerts.append(f"篇幅偏短（{word_count}/{goal} 字，{int(round(length_ratio * 100))}%），建议把核心节拍演透")
    elif length_status == "long":
        alerts.append(f"篇幅偏长（{word_count}/{goal} 字，{int(round(length_ratio * 100))}%），留意冗余铺垫")
    if word_count >= 500 and dialogue_ratio < 0.08:
        alerts.append(f"对白占比偏低（{int(round(dialogue_ratio * 100))}%），注意检查是否像旁白说明书")
    elif word_count >= 500 and dialogue_ratio > 0.75:
        alerts.append(f"对白占比偏高（{int(round(dialogue_ratio * 100))}%），建议垫入动作与环境反应")
    if missing_outline_characters:
        alerts.append(f"细纲提及但正文未出场：{', '.join(missing_outline_characters[:4])}")
    if overdue_threads:
        alerts.append(f"有 {len(overdue_threads)} 条伏笔已埋 ≥5 章未收，留意适时推进或回收")

    return {
        "status": "ok",
        "word_count": word_count,
        "target_words": goal,
        "length_ratio": length_ratio,
        "length_status": length_status,
        "craft_score": craft_score,
        "paragraph_count": len(paragraphs),
        "avg_paragraph_chars": avg_para_chars,
        "dialogue_ratio": dialogue_ratio,
        "short_narrative_ratio": short_narr_ratio,
        "max_consecutive_short_narrative": max_short_run,
        "cliche_hits": cliche_hits,
        "pattern_alerts": pattern_alerts,
        "characters_present": characters_present,
        "missing_outline_characters": missing_outline_characters,
        "overdue_threads": overdue_threads,
        "alerts": alerts[:6],
    }


def _find_overdue_threads(threads: list[dict[str, Any]], chapter_no: int) -> list[dict[str, Any]]:
    overdue: list[dict[str, Any]] = []
    for t in threads:
        if t.get("status") not in ("open", "escalated"):
            continue
        intro = t.get("introduced_chapter")
        if intro is None:
            continue
        try:
            gap = int(chapter_no) - int(intro)
        except (TypeError, ValueError):
            continue
        if gap >= 5:
            overdue.append(
                {
                    "id": str(t.get("id") or ""),
                    "title": str(t.get("title") or ""),
                    "kind": str(t.get("kind") or "foreshadow"),
                    "status": str(t.get("status") or "open"),
                    "introduced_chapter": int(intro),
                    "chapters_open": gap,
                }
            )
    overdue.sort(key=lambda item: (-item["chapters_open"], item["introduced_chapter"]))
    return overdue


def analyze_chapter_craft(
    conn: sqlite3.Connection,
    book_id: str,
    chapter_id: str,
) -> dict[str, Any]:
    """Load book/chapter/characters/threads and return a zero-LLM craft diagnostic report."""
    book = get_book(conn, book_id)
    chapter = get_chapter(conn, chapter_id)
    if chapter["book_id"] != book_id:
        raise ValueError("chapter does not belong to book")
    characters = list_characters(conn, book_id)
    threads = list_threads(conn, book_id)
    report = analyze_prose_text(
        chapter.get("content") or "",
        target_words=int(book.get("target_chapter_words") or 2800),
        chapter_no=int(chapter["chapter_no"]),
        outline=chapter.get("outline") or "",
        characters=characters,
        threads=threads,
    )
    report["book_id"] = book_id
    report["chapter_id"] = chapter_id
    report["chapter_no"] = int(chapter["chapter_no"])
    return report
