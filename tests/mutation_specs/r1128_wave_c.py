"""2026-11-28 全仓审查 Wave C（F9/F10/F11/F13）的突变规格。

每条钉一个**失效方向**：

* F9-M1 撤掉非 Mapping 校验 ⇒ 节点输出为字符串时节点行不再 FAILED
  ⇒ ``test_non_dict_node_output_finalizes_run_failed`` 必红；
* F9-M2 撤掉线程兜底 finalize（改成 COMPLETED）⇒ 外溢异常后 run 不再 FAILED
  ⇒ ``test_run_nodes_safe_fallback_finalizes_failed`` 必红；
* F10-M1 用**裁剪前** tokens 重算超预算标记（等价于旧行为）⇒ 真裁后仍报超
  ⇒ ``test_enforce_recomputes_budget_flags_on_actual_payload`` 必红；
* F11-M1 拆掉 ``band_low >= target`` 的下限容差重锚 ⇒ target=1000/visible=1100
  重新误报 error ⇒ ``test_short_target_floor_raised_low_no_false_error`` 必红；
* F13-M1 在写事务前加一次跨连接 ``get_forecast`` 预读 ⇒ 连接数变 2
  ⇒ ``test_select_uses_single_connection_for_stale_check_and_write`` 必红。
"""

MUTATIONS = [
    (
        "F9-M1",
        "packages/core/workflow_runtime/engine.py",
        "            if not isinstance(output, Mapping):\n",
        "            if False:  # MUTATION-F9-M1: 撤掉非 Mapping 校验\n",
        "tests/workflow/test_engine_non_dict_output.py",
    ),
    (
        "F9-M2",
        "packages/core/workflow_runtime/engine.py",
        "                self._finalize_run(\n                    run_id,\n                    status=\"FAILED\",\n"
        "                    ctx=ctx,\n                    current_node=None,\n",
        "                self._finalize_run(\n                    run_id,\n                    status=\"COMPLETED\",\n"
        "                    ctx=ctx,\n                    current_node=None,\n",
        "tests/workflow/test_engine_non_dict_output.py",
    ),
    (
        "F10-M1",
        "packages/core/context_engine/builders_common/common.py",
        '        meta["token_budget_exceeded"] = enforced_tokens > _ASSEMBLY_TOKEN_BUDGET\n',
        '        meta["token_budget_exceeded"] = tokens > _ASSEMBLY_TOKEN_BUDGET  # MUTATION-F10-M1\n',
        "tests/unit/test_context_budget_entries.py",
    ),
    (
        "F11-M1",
        "packages/workflows/chapter_review/pipeline.py",
        "    lower_reanchored = word_count < band_low and band_low >= target\n"
        "    if word_count < band_low:\n"
        "        if band_low < target:\n"
        "            edge_distance = target - band_low\n"
        "        else:\n"
        "            edge_distance = max(\n"
        '                1, round(band_low * max(0.0, 1.0 - float(band_cfg["low_ratio"])))\n'
        "            )\n",
        "    lower_reanchored = False  # MUTATION-F11-M1: 撤掉下限容差重锚\n"
        "    if word_count < band_low:\n"
        "        edge_distance = target - band_low\n",
        "tests/unit/test_chapter_review_basic_checks.py",
    ),
    (
        "F13-M1",
        "packages/domain/chapter/forecast.py",
        '    conn = get_connection(db_path)\n    try:\n        conn.execute("BEGIN IMMEDIATE")\n',
        "    get_forecast(db_path, forecast_id)  # MUTATION-F13-M1: 跨连接预读\n"
        '    conn = get_connection(db_path)\n    try:\n        conn.execute("BEGIN IMMEDIATE")\n',
        "tests/unit/test_forecast.py",
    ),
    (
        "F14-M1",
        "apps/web/src/pages/chapter/ChapterProposalPanel.tsx",
        "  if (!loaded || (rows.length === 0 && !message && !error)) return null;\n",
        "  if (!loaded || rows.length === 0) return null; // MUTATION-F14-M1: 吞掉提示\n",
        "src/pages/chapter/ChapterProposalPanel.test.tsx",
    ),
]
