"""S4（2026-11-25 · 竞品对标 Wave 2）：单章累计 token 用量保护。

覆盖（对应方案 §4.2 验收三条）：

1. 累加超阈值 ⇒ run PAUSED（不是 FAILED），pause payload 固定结构 + 分阶段明细；
2. 带 ``token_budget_override`` resume ⇒ 从下一节点继续至 COMPLETED，已完成节点不重跑，
   ``budget_override_audit`` 留痕；
3. ``cached_tokens`` 正确抵扣输入——未超实际有效预算时不误停。

数据源用真实 ``ai_call_logs`` 行（节点 fn 内写入），走的是**引擎的真实预算检查路径**，
不是对 ``effective_tokens`` 的孤立函数断言。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from packages.core.db import get_connection
from packages.core.ids import new_id, now_iso
from packages.core.workflow_runtime.engine import WorkflowNode
from packages.core.workflow_runtime.runs import get_run
from packages.core.workflow_runtime.token_budget import (
    DEFAULT_TOKEN_BUDGET,
    PAUSE_REASON,
    TOKEN_BUDGET_ENV,
    effective_tokens,
    resolve_token_budget,
)
from tests.workflow._shared import _make_engine


def _make_project(db_path: str) -> str:
    from packages.domain.project.models import ProjectCreate
    from packages.domain.project.service import ProjectService

    return ProjectService(db_path).create(ProjectCreate(name="token budget 项目"))[
        "project_id"
    ]


def _make_chapter(db_path: str, project_id: str, number: int = 1) -> str:
    chapter_id = new_id("ch")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO chapters
                (chapter_id, project_id, number, title, plan_json,
                 status, visibility, who_knows, created_at, updated_at)
            VALUES (?, ?, ?, 'C1', '{}', 'DRAFTED', 'VISIBLE', NULL, ?, ?)
            """,
            (chapter_id, project_id, number, now, now),
        )
        conn.commit()
    finally:
        conn.close()
    return chapter_id


def _emit_call(
    db_path: str,
    ctx: dict,
    *,
    prompt: int,
    completion: int,
    cached: int = 0,
    model_id: str = "mock-model",
) -> None:
    """模拟 run_agent 落一条 ai_call_logs（token_usage_json 与生产同形）。"""
    usage: dict[str, int] = {"prompt": prompt, "completion": completion, "total": prompt + completion}
    if cached:
        usage["cached_tokens"] = cached
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO ai_call_logs
                (call_id, run_id, node_run_id, agent_id, model_id, prompt_version,
                 input_context_ids_json, output_json, token_usage_json, latency_ms,
                 cost, error, retry_count, created_at)
            VALUES (?, ?, ?, NULL, ?, 'writer:v1', '[]', NULL, ?, 10, NULL, NULL, 0, ?)
            """,
            (
                new_id("aic"),
                ctx["run_id"],
                ctx.get("_current_node_run_id"),
                model_id,
                json.dumps(usage),
                now_iso(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _usage_node(db_path: str, *, prompt: int, completion: int, cached: int = 0):
    def _fn(ctx: dict) -> dict:
        _emit_call(db_path, ctx, prompt=prompt, completion=completion, cached=cached)
        return {"ok": True}

    return _fn


def _nodes_for(db_path: str, specs: list[tuple[str, int, int, int]]) -> list[WorkflowNode]:
    nodes = [
        WorkflowNode(node_id, "AI", _usage_node(db_path, prompt=p, completion=c, cached=k), "writer")
        for node_id, p, c, k in specs
    ]
    nodes.append(WorkflowNode("finalize", "State", lambda ctx: {"done": True}))
    return nodes


def _count_calls(db_path: str, run_id: str) -> int:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM ai_call_logs WHERE run_id = ?", (run_id,)
        ).fetchone()
    finally:
        conn.close()
    return int(row["n"])


def test_accumulated_usage_pauses_run_with_payload(tmp_path: Path):
    engine = _make_engine(tmp_path)
    db_path = engine.db_path
    project_id = _make_project(db_path)
    chapter_id = _make_chapter(db_path, project_id)
    nodes = _nodes_for(db_path, [("a", 60, 10, 0), ("b", 60, 10, 0)])

    run_id = engine.start_with_nodes(
        "t-token-budget",
        nodes,
        chapter_id=chapter_id,
        project_id=project_id,
        initial_ctx={"token_budget": 100},
    )

    run = get_run(db_path, run_id)
    assert run["status"] == "PAUSED"
    payload = run["checkpoint_json"]["__pause_payload__"]
    assert payload["pause_reason"] == PAUSE_REASON
    assert payload["scope"] == "chapter"
    assert payload["used_effective_tokens"] == 140  # 2 × (60 + 10)
    assert payload["budget_tokens"] == 100
    assert payload["resume_node"] == "finalize"
    assert {item["node_id"] for item in payload["breakdown"]} == {"a", "b"}
    # 第三个节点没跑：只留 a/b 两条调用
    assert _count_calls(db_path, run_id) == 2
    # finalize 节点行根本没被创建（循环在 b 之后 return）
    assert all(node["node_id"] != "finalize" for node in run["nodes"])


def test_resume_with_override_completes_without_rerunning_nodes(tmp_path: Path):
    engine = _make_engine(tmp_path)
    db_path = engine.db_path
    project_id = _make_project(db_path)
    chapter_id = _make_chapter(db_path, project_id)
    nodes = _nodes_for(db_path, [("a", 60, 10, 0), ("b", 60, 10, 0)])

    run_id = engine.start_with_nodes(
        "t-token-budget",
        nodes,
        chapter_id=chapter_id,
        project_id=project_id,
        initial_ctx={"token_budget": 100},
    )
    assert get_run(db_path, run_id)["status"] == "PAUSED"
    calls_before = _count_calls(db_path, run_id)

    engine.resume(
        run_id,
        nodes,
        token_budget_override=1000,
        override_reason="作者确认本章值得再花",
    )

    run = get_run(db_path, run_id)
    assert run["status"] == "COMPLETED"
    # 已完成节点不重跑：调用行数不变
    assert _count_calls(db_path, run_id) == calls_before
    audit = run["checkpoint_json"]["budget_override_audit"]
    assert audit[-1]["previous_budget"] == 100
    assert audit[-1]["new_budget"] == 1000
    assert audit[-1]["reason"] == "作者确认本章值得再花"


def test_cached_tokens_are_deducted_so_no_false_pause(tmp_path: Path):
    engine = _make_engine(tmp_path)
    db_path = engine.db_path
    project_id = _make_project(db_path)
    chapter_id = _make_chapter(db_path, project_id)
    # prompt 100 / cached 90 / completion 5 ⇒ effective = 10 + 5 = 15
    nodes = _nodes_for(db_path, [("a", 100, 5, 90)])

    run_id = engine.start_with_nodes(
        "t-token-budget",
        nodes,
        chapter_id=chapter_id,
        project_id=project_id,
        initial_ctx={"token_budget": 50},
    )

    run = get_run(db_path, run_id)
    assert run["status"] == "COMPLETED"
    assert "token_budget_exceeded" not in json.dumps(run["checkpoint_json"])


def test_effective_tokens_prefers_cached_breakdown():
    assert effective_tokens({"prompt": 100, "completion": 20, "cached_tokens": 90}) == 30
    assert effective_tokens({"prompt": 10, "completion": 5}) == 15
    assert effective_tokens({"total": 42}) == 42
    assert effective_tokens(None) == 0
    # cached 大于 prompt 时不产生负值
    assert effective_tokens({"prompt": 10, "completion": 5, "cached_tokens": 99}) == 5


def test_resolve_token_budget_priority(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(TOKEN_BUDGET_ENV, "20000")
    assert resolve_token_budget({}) == 20000
    assert resolve_token_budget({"token_budget": 30000}) == 30000
    assert resolve_token_budget({"token_budget": 30000, "token_budget_override": 40000}) == 40000
    assert resolve_token_budget({"token_budget": 0}) is None  # 显式关闭
    monkeypatch.delenv(TOKEN_BUDGET_ENV)
    assert resolve_token_budget({}) == DEFAULT_TOKEN_BUDGET
    monkeypatch.setenv(TOKEN_BUDGET_ENV, "0")
    assert resolve_token_budget({}) is None
