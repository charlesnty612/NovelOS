"""F3（2026-11-28 全仓审查修复）：S2 禁词单点闭环。

两个失效方向各钉一条：

* W-M1 撤掉 writer 的题材包禁词合并 ⇒ writer 只剩硬编码默认（用例 1 必红）；
* P-M1 撤掉 planner 的 ``load_forbidden_words_for_chapter`` 合并 ⇒ plan 侧看不到题材包禁词（用例 2 必红）。
"""

MUTATIONS = [
    (
        "F3-W-M1",
        "packages/core/context_engine/writer_input.py",
        '            "forbidden_words": merge_forbidden_words(\n'
        '                _DEFAULT_STYLE_CONSTRAINTS["forbidden_words"], pack_forbidden\n'
        "            ),\n",
        '            "forbidden_words": list(_DEFAULT_STYLE_CONSTRAINTS["forbidden_words"]),\n',
        "tests/unit/test_s2_forbidden_words_unification.py",
    ),
    (
        "F3-P-M1",
        "packages/workflows/chapter_plan/planner_input.py",
        '        style_constraints["forbidden_words"] = merge_forbidden_words(\n'
        '            style_constraints.get("forbidden_words"),\n'
        "            load_forbidden_words_for_chapter(db_path, chapter_id),\n"
        "        )\n",
        '        style_constraints["forbidden_words"] = list(\n'
        '            style_constraints.get("forbidden_words") or []\n'
        "        )\n",
        "tests/unit/test_s2_forbidden_words_unification.py",
    ),
]
