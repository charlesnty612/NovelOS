"""F9（2026-11-28）：节点输出非 Mapping 必须收尾 FAILED，不得让 run 永久 RUNNING。

旧实现 ``ctx.update(output)`` 在节点 try 之外执行 ⇒ 节点返回字符串/列表时抛
``TypeError/ValueError`` 外溢到 ``_run_nodes_safe``（只 log）⇒ 节点行 COMPLETED、
run 停 RUNNING。两条路径都要看守：① 显式非 Mapping 校验；② 线程兜底 finalize FAILED。
"""

from __future__ import annotations

import time
from pathlib import Path

from packages.core.db import get_connection
from packages.core.workflow_runtime.engine import WorkflowNode
from packages.core.workflow_runtime.runs import get_run

from ._shared import _make_engine


def _node_rows(db_path: str, run_id: str) -> list[dict]:
    conn = get_connection(db_path)
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT node_id, status, error FROM workflow_run_nodes WHERE run_id = ?",
                (run_id,),
            ).fetchall()
        ]
    finally:
        conn.close()


def test_non_dict_node_output_finalizes_run_failed(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    nodes = [
        WorkflowNode(node_id="bad_output", kind="AI", fn=lambda _ctx: "not-a-mapping")
    ]

    run_id = engine.start_with_nodes("f9-non-dict", nodes)

    run = get_run(engine.db_path, run_id)
    assert run is not None and run["status"] == "FAILED", run
    assert "must be a mapping" in (run["error"] or "")
    rows = _node_rows(engine.db_path, run_id)
    assert rows[0]["status"] == "FAILED"
    assert "must be a mapping" in (rows[0]["error"] or "")


def test_run_nodes_safe_fallback_finalizes_failed(tmp_path: Path, monkeypatch) -> None:
    """_run_nodes 外溢异常（不经节点 try）⇒ 兜底把 run 收尾 FAILED。"""
    engine = _make_engine(tmp_path)

    def boom(**_kwargs):
        raise RuntimeError("boom outside node loop")

    monkeypatch.setattr(engine, "_run_nodes", boom)
    nodes = [WorkflowNode(node_id="never_runs", kind="AI", fn=lambda _ctx: {})]
    run_id = engine.start_with_nodes_async("f9-thread-leak", nodes)

    deadline = time.monotonic() + 5.0
    run = None
    while time.monotonic() < deadline:
        run = get_run(engine.db_path, run_id)
        if run is not None and run["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            break
        time.sleep(0.05)

    assert run is not None
    assert run["status"] == "FAILED", run
    assert "background thread crashed" in (run["error"] or "")


def test_empty_dict_output_still_completes(tmp_path: Path) -> None:
    """反例：合法 Mapping（含空 dict）行为不变。"""
    engine = _make_engine(tmp_path)
    nodes = [WorkflowNode(node_id="empty", kind="AI", fn=lambda _ctx: {})]

    run_id = engine.start_with_nodes("f9-empty-dict", nodes)
    run = get_run(engine.db_path, run_id)
    assert run is not None and run["status"] == "COMPLETED", run
