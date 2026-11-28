"""引证验真引擎（S1，2026-11-25）。

背景：``_critic_review_node`` / ``_deep_review_node`` 原先用
``quote.strip() not in draft_text`` 做精确子串校验，命中失败即**静默丢弃**。
后果有两层：

1. 轻微标点/空白差异（如引号全半角、句末多一个空格）会被误杀——模型给的
   引证本来是对的，只是排版不一致；
2. 真·幻觉引证也被一起丢掉，作者既看不到「模型编造了引证」，也看不到
   幻觉率——报告只是「少了几条」，零告警。

本模块把这道过滤升级为**三级验真 + 留痕**：

- L1 ``exact``：``quote.strip() in draft_text``；
- L2 ``normalized``：全半角/引号/空白折叠后做子串匹配，回填原文区间；
- L3 ``fuzzy``：规范化长度 ≥ 8 时，用首/中/尾 4-gram 种子在正文定位候选窗，
  ``difflib`` 相似度 ≥ 阈值（默认 0.82）视为同一句轻微改写。

验真失败**不再丢弃**：调用方保留条目并标 ``quote_verified=False``，按 S1 口径
降级 severity / 封顶 gate / 不进修复环。语义对齐 QianBi-Novel「引证验真」与
dsh-novel-forge「模型审稿必须引用证据」。
"""

from __future__ import annotations

import difflib
import unicodedata
from dataclasses import dataclass
from typing import Any

#: 模糊匹配只对足够长的引证启用——太短的句子（如「他走了」）在任何正文里都能
#: 找到近似片段，模糊匹配会变成误报机器。
FUZZY_MIN_CHARS = 8
#: 字符编辑相似度阈值（0~1）。0.82 经合成语料标定：改 1~2 字仍命中，
#: 换句/拼凑句不命中。可调用方覆盖（测试与后续调参）。
FUZZY_THRESHOLD = 0.82
#: 每个 4-gram 种子最多取多少个候选位置（防长正文里常见种子造成 O(n²) 爆炸）。
_SEED_MAX_HITS = 8
_SEED_LEN = 4

#: 标点归一映射。只做**方向明确**的等价替换，避免把不同标点混为一谈：
#: 中文引号 → 半角双引号（对话引号在正文里两种写法都常见），
#: 省略号/破折号 → 常见 ASCII 近似。
_PUNCT_MAP = {
    "“": '"', "”": '"', "「": '"', "」": '"', "『": '"', "』": '"',
    "‘": "'", "’": "'",
    "……": "...", "…": "...",
    "——": "-", "—": "-",
    "－": "-", "　": " ",
}


@dataclass(frozen=True)
class QuoteVerification:
    """单条引证的验真结果。

    ``match_mode`` ∈ ``exact`` / ``normalized`` / ``fuzzy`` / ``unmatched`` / ``empty``。
    ``span`` 为**原文**字符区间 ``[start, end)``（Python 切片语义），仅命中时有值。
    """

    verified: bool
    match_mode: str
    matched_excerpt: str | None = None
    span: tuple[int, int] | None = None
    similarity: float | None = None


def _normalize_with_map(text: str, *, drop_spaces: bool = False) -> tuple[str, list[int]]:
    """规范化正文并保留「输出字符 → 原文索引」映射（用于回填 span）。

    规则：逐字符 NFKC（单字符转换失败/多字符展开时保持原字符）+ 标点映射 +
    连续空白折叠为单空格（``drop_spaces=True`` 时空白直接剔除——中文句读间
    多/少一个空格是常见排版差异，不应判成幻觉）；首尾空白裁掉并同步裁映射。
    """
    out: list[str] = []
    idx_map: list[int] = []
    for i, ch in enumerate(text):
        mapped = _PUNCT_MAP.get(ch)
        if mapped is not None:
            candidates = mapped
        else:
            nfkc = unicodedata.normalize("NFKC", ch)
            # 只接受 1:1 转换；多字符展开（如 ㍿）保持原字符，避免索引映射失真。
            candidates = nfkc if len(nfkc) == 1 else ch
        if candidates.isspace():
            if drop_spaces:
                continue
            if out and out[-1] == " ":
                continue
            out.append(" ")
            idx_map.append(i)
            continue
        for c in candidates:
            out.append(c)
            idx_map.append(i)
    # 裁首尾空白（映射同步）
    while out and out[0] == " ":
        out.pop(0)
        idx_map.pop(0)
    while out and out[-1] == " ":
        out.pop()
        idx_map.pop()
    return "".join(out), idx_map


def _span_from_normalized(
    idx_map: list[int], norm_start: int, norm_len: int
) -> tuple[int, int]:
    """把规范化串上的命中区间映射回原文区间（末端取最后一个字符索引 +1）。

    调用方保证 ``norm_start``/``norm_len`` 来自规范化串；但仍做防御 clamp：
    L3 在正文末尾截断候选窗时，``norm_start + norm_len`` 可能越过 ``idx_map``。
    """
    if not idx_map or norm_len <= 0:
        raise ValueError("empty idx_map or non-positive norm_len")
    start = idx_map[max(0, min(norm_start, len(idx_map) - 1))]
    end = idx_map[max(0, min(norm_start + norm_len - 1, len(idx_map) - 1))] + 1
    return start, end


def _seed_positions(haystack: str, seed: str, limit: int = _SEED_MAX_HITS) -> list[int]:
    """在规范化正文中找种子的全部（限量）出现位置。"""
    positions: list[int] = []
    start = 0
    while len(positions) < limit:
        pos = haystack.find(seed, start)
        if pos < 0:
            break
        positions.append(pos)
        start = pos + 1
    return positions


def verify_quote(
    draft_text: str,
    quote: str,
    *,
    fuzzy_threshold: float = FUZZY_THRESHOLD,
) -> QuoteVerification:
    """三级验真：精确 → 规范化 → 种子锚定模糊。

    空/仅空白引证返回 ``empty``（调用方按业务语义处理：critic 丢弃；deep_review
    的「[beat N 缺失]」条目允许空 quote）。
    """
    if not isinstance(draft_text, str):
        draft_text = ""
    if not isinstance(quote, str):
        return QuoteVerification(verified=False, match_mode="unmatched")
    quote_trim = quote.strip()
    if not quote_trim:
        return QuoteVerification(verified=False, match_mode="empty")

    # L1 exact
    pos = draft_text.find(quote_trim)
    if pos >= 0:
        return QuoteVerification(
            verified=True,
            match_mode="exact",
            matched_excerpt=draft_text[pos:pos + len(quote_trim)],
            span=(pos, pos + len(quote_trim)),
        )

    # L2 normalized（两档：空白折叠 / 空白剔除——中文句读间多一个空格不算幻觉）
    for drop_spaces in (False, True):
        norm_quote, _ = _normalize_with_map(quote_trim, drop_spaces=drop_spaces)
        norm_draft, idx_map = _normalize_with_map(draft_text, drop_spaces=drop_spaces)
        if not norm_quote:
            continue
        npos = norm_draft.find(norm_quote)
        if npos >= 0:
            span = _span_from_normalized(idx_map, npos, len(norm_quote))
            return QuoteVerification(
                verified=True,
                match_mode="normalized",
                matched_excerpt=draft_text[span[0]:span[1]],
                span=span,
            )
    # L3 用折叠版（白名单差异已由上面的第二档覆盖）
    norm_quote, _ = _normalize_with_map(quote_trim)
    norm_draft, idx_map = _normalize_with_map(draft_text)

    # L3 fuzzy（仅足够长的引证）
    if len(norm_quote) >= FUZZY_MIN_CHARS and norm_draft:
        mid = max(0, (len(norm_quote) - _SEED_LEN) // 2)
        seeds = {
            norm_quote[:_SEED_LEN],
            norm_quote[mid:mid + _SEED_LEN],
            norm_quote[-_SEED_LEN:],
        }
        best: tuple[float, int, int] | None = None
        for seed in seeds:
            if len(seed) < _SEED_LEN:
                continue
            for seed_pos in _seed_positions(norm_draft, seed):
                # 把种子位置反推为「整段引证可能的起点」：种子可能在头/中/尾。
                for offset in (0, mid, len(norm_quote) - _SEED_LEN):
                    start = seed_pos - offset
                    if start < 0:
                        continue
                    window = norm_draft[start:start + len(norm_quote)]
                    if not window:
                        continue
                    ratio = difflib.SequenceMatcher(None, norm_quote, window).ratio()
                    if ratio >= fuzzy_threshold and (best is None or ratio > best[0]):
                        best = (ratio, start, len(window))
        if best is not None:
            ratio, start, win_len = best
            span = _span_from_normalized(idx_map, start, win_len)
            return QuoteVerification(
                verified=True,
                match_mode="fuzzy",
                matched_excerpt=draft_text[span[0]:span[1]],
                span=span,
                similarity=round(ratio, 4),
            )

    return QuoteVerification(verified=False, match_mode="unmatched")


def annotate_issue(issue: dict[str, Any], draft_text: str) -> QuoteVerification:
    """就地写入 ``quote_verified`` / ``quote_match_mode``（命中时补 ``matched_excerpt``）。

    只写验真元数据，不降级 severity / gate——降级由调用方按报告类型统一做
    （critic 与 deep_review 的严重级语义不同）。
    """
    verification = verify_quote(draft_text, issue.get("quote"))
    issue["quote_verified"] = verification.verified
    issue["quote_match_mode"] = verification.match_mode
    if verification.matched_excerpt is not None:
        issue["matched_excerpt"] = verification.matched_excerpt
    if verification.similarity is not None:
        issue["quote_similarity"] = verification.similarity
    return verification


def summarize_verifications(verifications: list[QuoteVerification], *, total: int) -> dict[str, int]:
    """报告统计段：``{total, verified, unverified, exact, normalized, fuzzy, unmatched, empty}``。"""
    counts = {
        "total": int(total),
        "verified": 0,
        "unverified": 0,
        "exact": 0,
        "normalized": 0,
        "fuzzy": 0,
        "unmatched": 0,
        "empty": 0,
    }
    for v in verifications:
        counts[v.match_mode] = counts.get(v.match_mode, 0) + 1
        if v.verified:
            counts["verified"] += 1
        elif v.match_mode in ("unmatched", "empty"):
            counts["unverified"] += 1
    return counts


__all__ = [
    "FUZZY_MIN_CHARS",
    "FUZZY_THRESHOLD",
    "QuoteVerification",
    "annotate_issue",
    "summarize_verifications",
    "verify_quote",
]
