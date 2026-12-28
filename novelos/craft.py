"""Zero-LLM literary craft & continuity analyzer for Chinese web novels."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from typing import Any

from .db import get_book, get_chapter, list_characters, list_threads
from .longform import list_volumes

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

_MD_BOLD_RE = re.compile(r"\*\*[^*\n]{1,60}\*\*")
_MD_CODE_RE = re.compile(r"`[^`\n]{1,60}`")
_MD_HEADING_RE = re.compile(r"(?m)^#{1,6}\s+\S[^\n]{0,60}")
_MD_BULLET_RE = re.compile(r"(?m)^\s*[-*]\s+\S[^\n]{0,60}")
_DOUBLE_EXCL_RE = re.compile(r"[！!]{2,}")
_ADJ_DUP_RE = re.compile(r"([\u4e00-\u9fff]{7,20})(?=.{0,65}\1)")
_BRACKET_SPAN_RE = re.compile(r"【[^】\n]*】")
_CURATED_TICS: tuple[str, ...] = (
    "骤然",
    "彻底",
    "冰冷",
    "缓缓",
    "猛然",
    "赫然",
    "瞬间",
    "死死",
    "狠狠",
    "极致",
    "毫无征兆",
    "刹那",
)
_TRAD_ONLY_CHARS = "麼為這個說裡與來們時對開關點現動過會沒還發經實當話頭長機進無學從將應該讓給樣問見聽覺"
_SIMP_ONLY_CHARS = "么为这个说里与来们时对开关点现动过会没还发经实当话头长机进无学从将应该让给样问见听觉"
_TRAD_RE = re.compile(f"[{_TRAD_ONLY_CHARS}]")
_SIMP_RE = re.compile(f"[{_SIMP_ONLY_CHARS}]")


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


def _find_markdown_hits(raw: str) -> tuple[list[dict[str, Any]], int]:
    """Detect inline Markdown syntax leaked into novel prose."""
    specs = (
        ("bold", _MD_BOLD_RE),
        ("code", _MD_CODE_RE),
        ("heading", _MD_HEADING_RE),
        ("bullet", _MD_BULLET_RE),
    )
    all_matches: list[tuple[int, int, str, str]] = []
    for kind, regex in specs:
        for m in regex.finditer(raw):
            all_matches.append((m.start(), m.end(), kind, m.group(0).strip()))
    all_matches.sort(key=lambda x: (x[0], x[1]))
    hits: list[dict[str, Any]] = []
    for start, end, kind, text in all_matches[:10]:
        hits.append(
            {
                "kind": kind,
                "text": text,
                "snippet": _extract_verbatim_snippet(raw, start, end),
            }
        )
    return hits, len(all_matches)


def _find_adjacent_duplicates(raw: str) -> list[dict[str, Any]]:
    """Detect adjacent duplicate Chinese phrases inside the same paragraph (stitching glitches)."""
    hits: list[dict[str, Any]] = []
    seen_phrases: set[str] = set()
    offset = 0
    for para in raw.splitlines(keepends=True):
        para_text = para.rstrip("\r\n")
        bracket_spans = [(bm.start(), bm.end()) for bm in _BRACKET_SPAN_RE.finditer(para_text)]
        for m in _ADJ_DUP_RE.finditer(para_text):
            phrase = m.group(1)
            if phrase in seen_phrases or len(set(phrase)) < 4:
                continue
            ms, me = m.start(1), m.end(1)
            if any(bs <= ms and me <= be for bs, be in bracket_spans):
                continue
            seen_phrases.add(phrase)
            hits.append(
                {
                    "phrase": phrase,
                    "snippet": _extract_verbatim_snippet(raw, offset + ms, offset + me),
                }
            )
            if len(hits) >= 6:
                return hits
        offset += len(para)
    return hits


def _find_traditional_hits(raw: str) -> list[dict[str, Any]]:
    """Flag sporadic Traditional Chinese chars leaked into overwhelmingly Simplified prose."""
    simp_cnt = len(_SIMP_RE.findall(raw))
    trad_matches = list(_TRAD_RE.finditer(raw))
    trad_cnt = len(trad_matches)
    if not (simp_cnt >= 20 and 1 <= trad_cnt <= 15 and simp_cnt >= trad_cnt * 15):
        return []
    first_pos: dict[str, tuple[int, int]] = {}
    counts: Counter[str] = Counter()
    for m in trad_matches:
        ch = m.group(0)
        counts[ch] += 1
        if ch not in first_pos:
            first_pos[ch] = (m.start(), m.end())
    hits: list[dict[str, Any]] = []
    for ch, cnt in counts.most_common(6):
        s, e = first_pos[ch]
        hits.append({"char": ch, "count": cnt, "snippet": _extract_verbatim_snippet(raw, s, e)})
    return hits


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
            "exclamation_count": 0,
            "exclamation_per_1k": 0.0,
            "double_exclamation_count": 0,
            "markdown_hits": [],
            "markdown_hit_count": 0,
            "duplicate_phrase_hits": [],
            "tic_alerts": [],
            "traditional_hits": [],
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

    # Markdown leakage, exclamation overload, stitching duplicates, tics, and stray Traditional chars
    markdown_hits, total_md_hits = _find_markdown_hits(raw)
    exclamation_count = raw.count("！") + raw.count("!")
    double_exclamation_count = len(_DOUBLE_EXCL_RE.findall(raw))
    exclamation_per_1k = round(exclamation_count / per_k_denom, 1)
    duplicate_phrase_hits = _find_adjacent_duplicates(raw)
    traditional_hits = _find_traditional_hits(raw)

    tic_alerts: list[dict[str, Any]] = []
    if word_count >= 500:
        for word in _CURATED_TICS:
            matches = list(re.finditer(re.escape(word), raw))
            cnt = len(matches)
            rate = round(cnt / per_k_denom, 1)
            if cnt >= 5 or (cnt >= 4 and rate >= 1.5):
                first = matches[0]
                tic_alerts.append(
                    {
                        "word": word,
                        "count": cnt,
                        "per_1k": rate,
                        "snippet": _extract_verbatim_snippet(raw, first.start(), first.end()),
                    }
                )
        tic_alerts.sort(key=lambda item: (-item["count"], item["word"]))
        tic_alerts = tic_alerts[:6]

    # Length status (tighter floor: raw ratio < 0.80 is short, avoid rounding escape)
    raw_length_ratio = word_count / goal
    length_ratio = round(raw_length_ratio, 3)
    if raw_length_ratio < 0.80:
        length_status = "short"
    elif raw_length_ratio > 1.35:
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
    if total_md_hits > 0:
        score -= min(18, 8 + (total_md_hits - 1) * 2)
    if duplicate_phrase_hits:
        score -= min(12, len(duplicate_phrase_hits) * 6)
    excl_severe = word_count >= 500 and (double_exclamation_count >= 4 or exclamation_per_1k >= 10.0)
    excl_moderate = (
        not excl_severe
        and word_count >= 500
        and (double_exclamation_count >= 2 or (exclamation_count >= 14 and exclamation_per_1k >= 6.5))
    )
    if excl_severe:
        score -= 10
    elif excl_moderate:
        score -= 5
    if tic_alerts:
        score -= min(9, len(tic_alerts) * 3)
    if traditional_hits:
        score -= min(6, len(traditional_hits) * 3)
    score -= min(28, total_cliche_occ * 4)
    choppy_ratio_hit = short_narr_ratio > 0.58 and len(narrative_lens) >= 8
    choppy_run_hit = max_short_run >= 5
    if choppy_ratio_hit:
        score -= 12
    if choppy_run_hit:
        score -= 8
    score -= len(pattern_alerts) * 5
    if raw_length_ratio < 0.68 or raw_length_ratio > 1.45:
        score -= 8
    elif raw_length_ratio < 0.80:
        score -= 4
    if word_count >= 500 and (dialogue_ratio < 0.08 or dialogue_ratio > 0.75):
        score -= 6
    craft_score = max(20, min(100, score))

    # Actionable concise alerts ordered by severity (<= 8)
    alerts: list[str] = []
    if total_md_hits > 0:
        alerts.append(
            f"检出 {total_md_hits} 处 Markdown 格式残留（**加粗**/反引号/列表/标题），小说正文严禁混入排版源码"
        )
    if duplicate_phrase_hits:
        alerts.append(
            f"检出 {len(duplicate_phrase_hits)} 处相邻重复短语（疑似改稿拼接残留），点击可直接定位修复"
        )
    if excl_severe:
        alerts.append(
            f"叹号严重过载（{exclamation_count} 处 / {exclamation_per_1k}/千字，"
            f"含 {double_exclamation_count} 处连续感叹号），请收住播音腔，用克制动作制造压迫感"
        )
    elif excl_moderate:
        alerts.append(
            f"叹号偏密（{exclamation_count} 处 / {exclamation_per_1k}/千字），注意避免情绪廉价透支"
        )
    if total_cliche_occ > 0:
        alerts.append(f"检出 {total_cliche_occ} 处常见 AI 套话/说明书表达，点击词条可直接定位修改")
    if traditional_hits:
        chars_str = "".join(h["char"] for h in traditional_hits[:4])
        alerts.append(f"检出偶发繁体字混入（{chars_str}），点击可定位统一为简体")
    if tic_alerts:
        tic_summary = ", ".join(f"{t['word']}×{t['count']}" for t in tic_alerts[:3])
        alerts.append(f"本章高频口癖偏密：{tic_summary}，建议替换具体动作")
    if choppy_ratio_hit:
        pct = int(round(short_narr_ratio * 100))
        alerts.append(f"短叙事段占比 {pct}%，偏碎（PPT 断行体），建议合并为 3-5 句自然段")
    elif choppy_run_hit:
        alerts.append(f"存在连续 {max_short_run} 个短叙事段，建议恢复段落呼吸感")
    for pa in pattern_alerts:
        alerts.append(f"「{pa['label']}」出现 {pa['count']} 次（{pa['per_1k']}/千字），{pa['tip']}")
    if length_status == "short":
        alerts.append(f"篇幅偏短（{word_count}/{goal} 字，{int(round(raw_length_ratio * 100))}%），建议把核心节拍演透")
    elif length_status == "long":
        alerts.append(f"篇幅偏长（{word_count}/{goal} 字，{int(round(raw_length_ratio * 100))}%），留意冗余铺垫")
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
        "exclamation_count": exclamation_count,
        "exclamation_per_1k": exclamation_per_1k,
        "double_exclamation_count": double_exclamation_count,
        "markdown_hits": markdown_hits,
        "markdown_hit_count": total_md_hits,
        "duplicate_phrase_hits": duplicate_phrase_hits,
        "tic_alerts": tic_alerts,
        "traditional_hits": traditional_hits,
        "cliche_hits": cliche_hits,
        "pattern_alerts": pattern_alerts,
        "characters_present": characters_present,
        "missing_outline_characters": missing_outline_characters,
        "overdue_threads": overdue_threads,
        "alerts": alerts[:8],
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


def analyze_book_craft(
    conn: sqlite3.Connection,
    book_id: str,
) -> dict[str, Any]:
    """Run a zero-LLM book-wide craft, consistency, and volume drift audit."""
    book = get_book(conn, book_id)
    target_words = int(book.get("target_chapter_words") or 2800)
    volumes = list_volumes(conn, book_id)
    vol_by_id = {str(v["id"]): v for v in volumes}
    characters = list_characters(conn, book_id)
    threads = list_threads(conn, book_id)

    chapter_rows = conn.execute(
        """
        SELECT id, chapter_no, volume_id, title, outline, content, word_count, status
        FROM chapters
        WHERE book_id = ?
        ORDER BY chapter_no ASC
        """,
        (book_id,),
    ).fetchall()
    critique_rows = conn.execute(
        """
        SELECT chapter_id, COUNT(*) AS cnt
        FROM chapter_critiques
        WHERE book_id = ?
        GROUP BY chapter_id
        """,
        (book_id,),
    ).fetchall()
    critique_counts = {str(r["chapter_id"]): int(r["cnt"]) for r in critique_rows}

    prose_reports: list[tuple[dict[str, Any], dict[str, Any]]] = []
    draft_only_count = 0
    total_words = 0
    total_markdown_leaks = 0
    markdown_leak_chapters = 0
    total_duplicate_glitches = 0
    total_traditional_glitches = 0
    high_exclamation_chapters = 0
    tic_counter: Counter[str] = Counter()
    vol_buckets: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}

    for row in chapter_rows:
        ch = dict(row)
        content = str(ch.get("content") or "")
        if not content.strip():
            continue
        if ch.get("status") == "draft":
            draft_only_count += 1
        rep = analyze_prose_text(
            content,
            target_words=target_words,
            chapter_no=int(ch["chapter_no"]),
            outline=str(ch.get("outline") or ""),
            characters=characters,
            threads=threads,
        )
        prose_reports.append((ch, rep))
        total_words += int(rep["word_count"])
        md_cnt = int(rep["markdown_hit_count"])
        total_markdown_leaks += md_cnt
        if md_cnt > 0:
            markdown_leak_chapters += 1
        total_duplicate_glitches += len(rep["duplicate_phrase_hits"])
        total_traditional_glitches += sum(int(h["count"]) for h in rep["traditional_hits"])
        if int(rep["double_exclamation_count"]) >= 2 or (
            int(rep["word_count"]) >= 500
            and int(rep["exclamation_count"]) >= 14
            and float(rep["exclamation_per_1k"]) >= 6.5
        ):
            high_exclamation_chapters += 1
        for word in _CURATED_TICS:
            cnt = content.count(word)
            if cnt:
                tic_counter[word] += cnt
        vid = str(ch.get("volume_id") or "")
        bucket_key = vid if vid in vol_by_id else "__ungrouped__"
        vol_buckets.setdefault(bucket_key, []).append((ch, rep))

    prose_chapter_count = len(prose_reports)
    critiqued_chapter_count = sum(1 for ch, _ in prose_reports if critique_counts.get(str(ch["id"]), 0) > 0)
    trailing_unreviewed_drafts = 0
    for ch, _ in reversed(prose_reports):
        if str(ch.get("status") or "draft") == "draft" and critique_counts.get(str(ch["id"]), 0) == 0:
            trailing_unreviewed_drafts += 1
        else:
            break
    if prose_chapter_count > 0:
        avg_craft_score = round(sum(r["craft_score"] for _, r in prose_reports) / prose_chapter_count, 1)
        min_craft_score = min(int(r["craft_score"]) for _, r in prose_reports)
        avg_chapter_words = round(total_words / prose_chapter_count, 1)
    else:
        avg_craft_score = 0.0
        min_craft_score = 0
        avg_chapter_words = 0.0

    # Cross-chapter tics
    tic_threshold = max(8, int(prose_chapter_count * 1.5))
    cross_chapter_tics = [
        {
            "word": word,
            "count": cnt,
            "per_chapter": round(cnt / max(prose_chapter_count, 1), 1),
        }
        for word, cnt in tic_counter.most_common()
        if cnt >= tic_threshold
    ][:8]

    # Per-volume drift stats
    volume_drift: list[dict[str, Any]] = []
    ordered_vol_keys = [
        str(v["id"]) for v in sorted(volumes, key=lambda x: int(x["volume_no"])) if str(v["id"]) in vol_buckets
    ]
    if "__ungrouped__" in vol_buckets:
        ordered_vol_keys.append("__ungrouped__")
    for vk in ordered_vol_keys:
        items = vol_buckets[vk]
        n = len(items)
        if vk == "__ungrouped__":
            vol_no = 0
            vol_title = "未分卷"
            vol_id = None
        else:
            v = vol_by_id[vk]
            vol_no = int(v["volume_no"])
            vol_title = str(v.get("title") or f"第{vol_no}卷")
            vol_id = vk
        volume_drift.append(
            {
                "volume_id": vol_id,
                "volume_no": vol_no,
                "title": vol_title,
                "chapter_count": n,
                "avg_words": round(sum(r["word_count"] for _, r in items) / n, 1),
                "avg_craft_score": round(sum(r["craft_score"] for _, r in items) / n, 1),
                "avg_exclamations": round(sum(r["exclamation_count"] for _, r in items) / n, 1),
                "markdown_leak_chapters": sum(1 for _, r in items if int(r["markdown_hit_count"]) > 0),
            }
        )

    # Book-level drift warnings
    drift_warnings: list[str] = []
    numbered_vols = [vd for vd in volume_drift if vd["volume_no"] > 0]
    if len(numbered_vols) >= 2:
        first_vol = numbered_vols[0]
        for later in numbered_vols[1:]:
            if first_vol["avg_words"] > 0 and later["avg_words"] < first_vol["avg_words"] * 0.82:
                drift_warnings.append(
                    f"第{later['volume_no']}卷均字数（{int(later['avg_words'])} 字）"
                    f"较第{first_vol['volume_no']}卷（{int(first_vol['avg_words'])} 字）明显缩水，谨防后期赶工"
                )
            excl_floor = max(18.0, first_vol["avg_exclamations"] * 1.8)
            if later["avg_exclamations"] >= excl_floor:
                drift_warnings.append(
                    f"第{later['volume_no']}卷均叹号（{later['avg_exclamations']} 个/章）"
                    f"较第{first_vol['volume_no']}卷（{first_vol['avg_exclamations']} 个/章）飙升，注意收住播音腔"
                )
    if markdown_leak_chapters > 0:
        drift_warnings.append(
            f"全书共 {markdown_leak_chapters} 章检出 {total_markdown_leaks} 处 Markdown 格式残留，发布前必须清洗"
        )
    if total_duplicate_glitches > 0:
        drift_warnings.append(f"全书检出 {total_duplicate_glitches} 处相邻重复短语（疑似改稿拼接残留）")
    if total_traditional_glitches > 0:
        drift_warnings.append(f"全书检出 {total_traditional_glitches} 处偶发繁体字混入简体正文")
    if prose_chapter_count >= 5 and critiqued_chapter_count == 0:
        drift_warnings.append(
            f"已写 {prose_chapter_count} 章正文但尚无任何审读记录（chapter_critiques = 0），建议抽查关键章节"
        )
    elif trailing_unreviewed_drafts >= 5:
        drift_warnings.append(
            f"最近连续 {trailing_unreviewed_drafts} 章正文停留在草稿态且未落审读记录，"
            "建议先抽查关键章并落库审读与定稿再继续连更"
        )

    # Flagged chapters sorted worst-first
    flagged_chapters: list[dict[str, Any]] = []
    for ch, rep in prose_reports:
        is_flagged = (
            int(rep["craft_score"]) < 90
            or int(rep["markdown_hit_count"]) > 0
            or bool(rep["duplicate_phrase_hits"])
            or bool(rep["traditional_hits"])
        )
        if is_flagged:
            flagged_chapters.append(
                {
                    "chapter_id": str(ch["id"]),
                    "chapter_no": int(ch["chapter_no"]),
                    "title": str(ch.get("title") or "未命名"),
                    "word_count": int(rep["word_count"]),
                    "status": str(ch.get("status") or "draft"),
                    "craft_score": int(rep["craft_score"]),
                    "markdown_count": int(rep["markdown_hit_count"]),
                    "exclamation_count": int(rep["exclamation_count"]),
                    "top_alerts": list(rep["alerts"])[:3],
                }
            )
    flagged_chapters.sort(key=lambda item: (item["craft_score"], item["chapter_no"]))
    flagged_chapters = flagged_chapters[:15]

    return {
        "book_id": book_id,
        "book_title": str(book.get("title") or ""),
        "target_chapter_words": target_words,
        "chapter_count": len(chapter_rows),
        "prose_chapter_count": prose_chapter_count,
        "draft_only_count": draft_only_count,
        "trailing_unreviewed_drafts": trailing_unreviewed_drafts,
        "critiqued_chapter_count": critiqued_chapter_count,
        "avg_craft_score": avg_craft_score,
        "min_craft_score": min_craft_score,
        "total_words": total_words,
        "avg_chapter_words": avg_chapter_words,
        "total_markdown_leaks": total_markdown_leaks,
        "markdown_leak_chapters": markdown_leak_chapters,
        "total_duplicate_glitches": total_duplicate_glitches,
        "total_traditional_glitches": total_traditional_glitches,
        "high_exclamation_chapters": high_exclamation_chapters,
        "cross_chapter_tics": cross_chapter_tics,
        "volume_drift": volume_drift,
        "drift_warnings": drift_warnings,
        "flagged_chapters": flagged_chapters,
    }
