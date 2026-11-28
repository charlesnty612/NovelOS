"""F2（2026-11-28 全仓审查修复）：引文模糊匹配文末截断不得越界。

缺陷形态：`_span_from_normalized` 末端索引不做 clamp ⇒ 文末窗口截断（或任何
越界窗口长度）时 `idx_map[...]` 抛 IndexError。本规格撤掉 clamp，
要求 `test_quote_verify.py` 的防御用例变红。
"""

MUTATIONS = [
    (
        "F2-M1",
        "packages/workflows/chapter_review/quote_verify.py",
        "    end = idx_map[max(0, min(norm_start + norm_len - 1, len(idx_map) - 1))] + 1\n",
        "    end = idx_map[norm_start + norm_len - 1] + 1\n",
        "tests/unit/test_quote_verify.py",
    ),
]
