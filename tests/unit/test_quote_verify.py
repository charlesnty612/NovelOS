"""S1 引证验真引擎单测（2026-11-25）。

覆盖三级匹配的判别力：精确 / 规范化 / 模糊 / 未命中 / 空引证，以及
``annotate_issue`` 的字段回写与 ``summarize_verifications`` 的统计口径。
"""

from __future__ import annotations

from packages.workflows.chapter_review.quote_verify import (
    FUZZY_MIN_CHARS,
    QuoteVerification,
    annotate_issue,
    summarize_verifications,
    verify_quote,
)

_DRAFT = (
    "夜风把窗纸吹得猎猎作响，他握着刀的手却没有一丝颤抖。"
    "远处的更鼓敲过三下，院子里静得能听见雪落的声音。"
)


def test_exact_quote_is_verified_with_span() -> None:
    quote = "他握着刀的手却没有一丝颤抖"
    v = verify_quote(_DRAFT, quote)
    assert v.verified is True
    assert v.match_mode == "exact"
    assert v.matched_excerpt == quote
    start, end = v.span or (-1, -1)
    assert _DRAFT[start:end] == quote


def test_normalized_quote_with_punctuation_and_space_diff() -> None:
    """中文引号 → 半角引号、多余空格折叠后仍命中（L2）。"""
    draft = '他说：“走吧。”然后转身，没再回头。'
    quote = '他说:"走吧。" 然后转身，没再回头。'
    v = verify_quote(draft, quote)
    assert v.verified is True
    assert v.match_mode == "normalized"
    assert v.matched_excerpt is not None
    # 回填的是**原文**片段，不是引证原文
    assert "“" in v.matched_excerpt


def test_fuzzy_quote_one_char_change() -> None:
    """≥10 字长句改一字 → L3 模糊命中。"""
    draft = "夜风把窗纸吹得猎猎作响，他握着刀的手却没有一丝颤抖。"
    quote = "夜风把窗纸吹得猎猎作响，他握着刀的手却没有半点颤抖。"
    v = verify_quote(draft, quote)
    assert v.verified is True
    assert v.match_mode == "fuzzy"
    assert v.similarity is not None and v.similarity >= 0.82


def test_fabricated_quote_is_unmatched() -> None:
    quote = "他大笑三声，拔剑斩断了整座山门。"
    v = verify_quote(_DRAFT, quote)
    assert v.verified is False
    assert v.match_mode == "unmatched"


def test_empty_quote_is_empty_mode() -> None:
    v = verify_quote(_DRAFT, "   ")
    assert v.verified is False
    assert v.match_mode == "empty"


def test_short_quote_skips_fuzzy() -> None:
    """短引证不做模糊匹配（否则任何正文都能近似命中）。"""
    draft = "他走了。"
    quote = "他跑了。"
    assert len(quote.strip()) < FUZZY_MIN_CHARS
    v = verify_quote(draft, quote)
    assert v.match_mode == "unmatched"


def test_fuzzy_quote_truncated_at_draft_end_does_not_crash() -> None:
    """引文落在正文末尾、候选窗被截断时仍应 fuzzy 命中，且不得越界。"""
    quote = "一二三四五六七八九十甲乙丙丁戊己庚辛壬癸"
    draft = "前言前言" + quote[:17]
    v = verify_quote(draft, quote)
    assert v.verified is True
    assert v.match_mode == "fuzzy"
    start, end = v.span or (-1, -1)
    assert v.matched_excerpt == draft[start:end]
    assert end <= len(draft)


def test_span_from_normalized_clamps_out_of_range_window() -> None:
    """防御层：即使调用方传入越过规范化串的窗口长度，也不得越界。"""
    from packages.workflows.chapter_review.quote_verify import _span_from_normalized

    assert _span_from_normalized([0, 1, 2], 1, 99) == (1, 3)


def test_annotate_issue_writes_verification_fields() -> None:
    issue = {"quote": "他握着刀的手却没有一丝颤抖", "severity": "warning"}
    v = annotate_issue(issue, _DRAFT)
    assert v.verified is True
    assert issue["quote_verified"] is True
    assert issue["quote_match_mode"] == "exact"
    assert issue["matched_excerpt"] == "他握着刀的手却没有一丝颤抖"


def test_annotate_issue_unmatched_keeps_original_severity() -> None:
    """annotate 只写元数据；severity 降级由调用方按报告类型统一做。"""
    issue = {"quote": "他大笑三声，拔剑斩断了整座山门。", "severity": "error"}
    annotate_issue(issue, _DRAFT)
    assert issue["quote_verified"] is False
    assert issue["quote_match_mode"] == "unmatched"
    assert issue["severity"] == "error"


def test_summarize_counts_by_mode() -> None:
    vs = [
        QuoteVerification(True, "exact"),
        QuoteVerification(True, "normalized"),
        QuoteVerification(True, "fuzzy"),
        QuoteVerification(False, "unmatched"),
        QuoteVerification(False, "empty"),
    ]
    stats = summarize_verifications(vs, total=5)
    assert stats["total"] == 5
    assert stats["verified"] == 3
    assert stats["unverified"] == 2
    assert stats["exact"] == 1
    assert stats["normalized"] == 1
    assert stats["fuzzy"] == 1
    assert stats["unmatched"] == 1
    assert stats["empty"] == 1
