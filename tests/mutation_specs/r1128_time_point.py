"""F1（2026-11-28 全仓审查修复）：时点状态 `before(1)` 必须回到 genesis。

缺陷形态：`if not per_chapter` 分支直接 `build_initial_state`（读领域表最新态）
⇒ 第 1 章提交后 `before(1)` 含着 ch1 及后章变化。
本规格把修复还原为缺陷形态，要求 `test_story_state_at.py` 的正文断言变红。
"""

MUTATIONS = [
    (
        "F1-M1",
        "packages/core/story_state/time_point.py",
        "            initial, _base_version = _baseline_state(conn, project_id)\n",
        "            initial, _base_version = build_initial_state(conn, project_id), 0\n",
        "tests/unit/test_story_state_at.py",
    ),
]
