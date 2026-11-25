"""S2 门禁分层与写路径禁词单点测试（2026-11-25）。

覆盖方案 §3.3 三条验收：

1. **LLM 语义 issue 永不 block**：即使上游误填 ``severity="error"`` 且
   ``rule_id`` 撞 ``BLOCKING_RULES``，``issue_gate`` 也只到 ``confirm``；
2. **技术故障 fail-closed**：``source="system_fault"`` 的 issue 无论 severity 一律
   ``block``。草稿不可读 / 快通道仍阻断的 16 例端到端看守在
   ``tests/unit/quality/test_draft_unavailable_fail_closed.py``（既有，本文件不重复）；
3. **写路径禁词单点**：默认集合只有一处定义；绑定含自定义禁词的题材包后，
   初稿（``build_writer_input``）/ 润色（``_polish_node`` payload）收到同一份
   「默认 ∪ 题材包」清单（revise 与初稿走同一装配）。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from packages.core.context_engine import build_writer_input
from packages.core.context_engine.builders_common.common import (
    _DEFAULT_STYLE_CONSTRAINTS,
)
from packages.core.context_engine.forbidden_words import (
    DEFAULT_FORBIDDEN_WORDS,
    load_forbidden_words_for_chapter,
)
from packages.core.db import apply_migrations, get_connection
from packages.core.genre import GenrePackCreate, GenrePackService
from packages.core.ids import new_id, now_iso
from packages.core.quality.aggregate import (
    SUBSCORE_NAMES,
    compute_overall_with_gates,
    summarize_gates,
)
from packages.core.quality.issues import (
    BLOCKING_RULES,
    SOURCE_DETERMINISTIC,
    SOURCE_LLM_SEMANTIC,
    SOURCE_SYSTEM_FAULT,
    is_blocking_issue,
    issue_gate,
    make_issue,
    resolve_issue_source,
)
from packages.workflows.chapter_plan.planner_input import SCENE_PLANNER_DEFAULT_STYLE
from packages.workflows.chapter_write.pipeline import _polish_node

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS_DIR = REPO_ROOT / "database" / "migrations"


# ---------------------------------------------------------------------------
# 1) 来源轴
# ---------------------------------------------------------------------------


def test_llm_semantic_never_blocks_even_when_rule_id_hits_blocking_table() -> None:
    issue = make_issue(
        severity="error",
        category="schema_validity",
        rule_id="SCHEMA_VALIDATION_FAILED",
        message="schema 校验失败",
        source=SOURCE_LLM_SEMANTIC,
    )
    # 上游确实撞表（证明测试有判别力）：
    assert "SCHEMA_VALIDATION_FAILED" in BLOCKING_RULES
    assert issue.severity == "error"
    # 结构资格成立，但后果轴把来源轴封顶成 confirm（永不 block）。
    assert is_blocking_issue(issue) is True
    assert issue_gate(issue) == "confirm"


def test_llm_semantic_error_does_not_zero_overall() -> None:
    """聚合后门：overall 归零也走 issue_gate 分组（否则 gate 不 block 但显示 0 分）。"""
    subs = {name: 100 for name in SUBSCORE_NAMES}
    issue = make_issue(
        severity="error",
        category="schema_validity",
        rule_id="SCHEMA_VALIDATION_FAILED",
        message="schema 校验失败",
        source=SOURCE_LLM_SEMANTIC,
    )
    overall, issues, summary = compute_overall_with_gates(subs, [issue])
    assert overall == 100
    assert issues == [issue]
    assert summary.blocking_rule_ids == ()
    assert summary.confirm_rule_ids == ("SCHEMA_VALIDATION_FAILED",)


def test_system_fault_zeros_overall_regardless_of_severity() -> None:
    subs = {name: 100 for name in SUBSCORE_NAMES}
    issue = make_issue(
        severity="info",
        category="pacing",
        rule_id="PARSER_CRASH",
        message="parser 崩溃",
        source=SOURCE_SYSTEM_FAULT,
    )
    overall, _issues, summary = compute_overall_with_gates(subs, [issue])
    assert overall == 0  # fail-closed：即使 severity 只是 info
    assert summary.blocking_rule_ids == ("PARSER_CRASH",)


def test_gate_summary_groups_by_source_axis() -> None:
    """gate 节点取的就是这份摘要：LLM 语义不进 block 组，system_fault 必进。"""
    llm = make_issue(
        severity="error",
        category="timeline_consistency",
        rule_id="RULE_WORLD_HARD_RULE_CHANGED",
        message="LLM 认为时间线矛盾",
        source=SOURCE_LLM_SEMANTIC,
    )
    fault = make_issue(
        severity="info",
        category="schema_validity",
        rule_id="SCHEMA_PARSER_CRASH",
        message="delta 解析崩溃",
        source=SOURCE_SYSTEM_FAULT,
    )
    summary = summarize_gates([llm, fault])
    assert summary.blocking_rule_ids == ("SCHEMA_PARSER_CRASH",)
    assert summary.confirm_rule_ids == ("RULE_WORLD_HARD_RULE_CHANGED",)


def test_llm_semantic_warning_stays_auto() -> None:
    issue = make_issue(
        severity="warning",
        category="style",
        rule_id="AI-FLAVOR",
        message="AI 腔",
        source=SOURCE_LLM_SEMANTIC,
    )
    assert issue_gate(issue) == "auto"


def test_system_fault_blocks_regardless_of_severity() -> None:
    issue = make_issue(
        severity="info",
        category="pacing",
        rule_id="SOME_INFO_RULE",
        message="parser 崩溃",
        source=SOURCE_SYSTEM_FAULT,
    )
    assert is_blocking_issue(issue) is False  # 不是靠 severity 撑的
    assert issue_gate(issue) == "block"


def test_deterministic_behavior_unchanged() -> None:
    blocking = make_issue(
        severity="error",
        category="world_rule_contradiction",
        rule_id="RULE_WORLD_HARD_RULE_CHANGED",
        message="硬规则被改写",
    )
    assert issue_gate(blocking) == "block"
    warning = make_issue(severity="warning", category="style", rule_id="X", message="m")
    assert issue_gate(warning) == "auto"


def test_source_falls_back_to_judge_trace() -> None:
    issue = make_issue(
        severity="error",
        category="schema_validity",
        rule_id="SCHEMA_VALIDATION_FAILED",
        message="x",
        judge_trace={"source": SOURCE_LLM_SEMANTIC},
    )
    assert resolve_issue_source(issue) == SOURCE_LLM_SEMANTIC
    assert issue_gate(issue) == "confirm"


def test_unknown_source_is_deterministic() -> None:
    issue = make_issue(
        severity="error",
        category="schema_validity",
        rule_id="SCHEMA_VALIDATION_FAILED",
        message="x",
        source="some_future_value",
    )
    assert resolve_issue_source(issue) == SOURCE_DETERMINISTIC
    assert issue_gate(issue) == "block"


# ---------------------------------------------------------------------------
# 3) 禁词单点
# ---------------------------------------------------------------------------


def test_default_forbidden_words_single_source() -> None:
    assert list(_DEFAULT_STYLE_CONSTRAINTS["forbidden_words"]) == list(DEFAULT_FORBIDDEN_WORDS)
    assert list(SCENE_PLANNER_DEFAULT_STYLE["forbidden_words"]) == list(DEFAULT_FORBIDDEN_WORDS)
    # 并集口径：三处历史硬编码的词都在（改这里等于改全链）
    assert set(DEFAULT_FORBIDDEN_WORDS) == {"仿佛", "如同", "本章目标", "宛如"}


def _fresh_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test.db"
    apply_migrations(db_path, MIGRATIONS_DIR)
    return db_path


def _insert_project(db_path: Path) -> str:
    pid = new_id("prj")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES (?, 'P', NULL, NULL, NULL, "
            "'ACTIVE', ?, ?)",
            (pid, now, now),
        )
        conn.commit()
    finally:
        conn.close()
    return pid


def _insert_chapter(db_path: Path, pid: str) -> str:
    cid = new_id("ch")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO chapters (chapter_id, project_id, number, title, plan_json, "
            "status, visibility, who_knows, created_at, updated_at) "
            "VALUES (?, ?, 1, 'C', '{}', 'PLANNED', 'VISIBLE', NULL, ?, ?)",
            (cid, pid, now, now),
        )
        conn.commit()
    finally:
        conn.close()
    return cid


def _create_and_bind_pack(db_path: Path, pid: str, words: list[str]) -> None:
    payload = {
        "schema_version": "genre-pack.v1.0.0",
        "payoff_types": [{"type_id": "x", "name": "X", "strength": "S"}],
        "style_constraints": {"forbidden_words": words, "sentence_style": "短句"},
    }
    GenrePackService(db_path).create(
        GenrePackCreate(
            name="禁词题材", genre_tag="测试", payload=payload, pack_id="gp_word",
        )
    )
    GenrePackService(db_path).bind(pid, "gp_word")


_SCENE_PLAN = {
    "scenes": [{"scene_id": "s1", "purpose": "开场", "target_words": 3000}],
}


def test_genre_pack_custom_words_reach_draft_and_polish(tmp_path: Path) -> None:
    db_path = _fresh_db(tmp_path)
    pid = _insert_project(db_path)
    cid = _insert_chapter(db_path, pid)
    _create_and_bind_pack(db_path, pid, ["禁词甲"])

    # 统一取数入口：默认 ∪ 题材包
    resolved = load_forbidden_words_for_chapter(str(db_path), cid)
    assert "禁词甲" in resolved
    assert list(DEFAULT_FORBIDDEN_WORDS) == resolved[: len(DEFAULT_FORBIDDEN_WORDS)]

    # 初稿 / 改稿（同一装配）：题材体例在 genre_style 子键里（既有「不覆盖顶层」契约）
    payload = build_writer_input(db_path, cid, _SCENE_PLAN)
    assert "禁词甲" in payload["style_constraints"]["genre_style"]["forbidden_words"]

    # 润色：payload 顶层 forbidden_words 与初稿共用同一份清单
    prose = "他推门而入，禁词甲。"
    ctx = {
        "db_path": str(db_path),
        "chapter_id": cid,
        "run_id": new_id("run"),
        "writer_output": {"prose": prose},
        "mock_providers": {"polisher": ["ok"]},
    }
    with patch("packages.workflows.chapter_write.pipeline.run_agent") as mock_run:
        mock_run.return_value = {"polished_prose": prose, "changes": []}
        _polish_node(ctx)
        _agent, polisher_payload = mock_run.call_args.args[1], mock_run.call_args.args[2]
        assert "禁词甲" in polisher_payload["style_constraints"]["forbidden_words"]
        assert list(DEFAULT_FORBIDDEN_WORDS) == polisher_payload["style_constraints"][
            "forbidden_words"
        ][: len(DEFAULT_FORBIDDEN_WORDS)]
