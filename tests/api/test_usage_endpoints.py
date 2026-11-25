"""S4（2026-11-25 · 竞品对标 Wave 2）：项目级 token 用量只读聚合端点。

覆盖：三维聚合值 / ``chapter_id`` 过滤 / 非章级 run 不计入 / 未知项目 404。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from packages.core.db import get_connection
from packages.core.ids import new_id, now_iso
from packages.core.workflow_runtime.engine import WorkflowEngine, WorkflowNode
from tests._shared_common import _create_app, _make_client


def _make_project(db_path: str) -> str:
    from packages.domain.project.models import ProjectCreate
    from packages.domain.project.service import ProjectService

    return ProjectService(db_path).create(ProjectCreate(name="用量聚合项目"))["project_id"]


def _make_chapter(db_path: str, project_id: str, number: int) -> str:
    chapter_id = new_id("ch")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO chapters
                (chapter_id, project_id, number, title, plan_json,
                 status, visibility, who_knows, created_at, updated_at)
            VALUES (?, ?, ?, ?, '{}', 'DRAFTED', 'VISIBLE', NULL, ?, ?)
            """,
            (chapter_id, project_id, number, f"第{number}章", now, now),
        )
        conn.commit()
    finally:
        conn.close()
    return chapter_id


def _start_run(engine: WorkflowEngine, *, project_id: str, chapter_id: str | None) -> str:
    return engine.start_with_nodes(
        "t-usage",
        [WorkflowNode("noop", "State", lambda ctx: {})],
        chapter_id=chapter_id,
        project_id=project_id,
    )


def _insert_call(db_path: str, run_id: str, *, usage: dict, model_id: str = "mock-model") -> None:
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO ai_call_logs
                (call_id, run_id, node_run_id, agent_id, model_id, prompt_version,
                 input_context_ids_json, output_json, token_usage_json, latency_ms,
                 cost, error, retry_count, created_at)
            VALUES (?, ?, NULL, NULL, ?, 'writer:v1', '[]', NULL, ?, 10, NULL, NULL, 0, ?)
            """,
            (new_id("aic"), run_id, model_id, json.dumps(usage), now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def test_usage_aggregates_by_chapter_agent_model(tmp_path: Path):
    app = _create_app(tmp_path)
    db_path = app.state.settings.db_path
    project_id = _make_project(db_path)
    ch1 = _make_chapter(db_path, project_id, 1)
    ch2 = _make_chapter(db_path, project_id, 2)
    engine = WorkflowEngine(db_path)
    r1 = _start_run(engine, project_id=project_id, chapter_id=ch1)
    r2 = _start_run(engine, project_id=project_id, chapter_id=ch2)
    r3 = _start_run(engine, project_id=project_id, chapter_id=None)  # 项目级，不计入

    _insert_call(db_path, r1, usage={"prompt": 100, "completion": 10, "cached_tokens": 90, "total": 110})
    _insert_call(db_path, r1, usage={"prompt": 50, "completion": 50, "total": 100}, model_id="m2")
    _insert_call(db_path, r2, usage={"prompt": 10, "completion": 0, "total": 10})
    _insert_call(db_path, r3, usage={"prompt": 999, "completion": 999, "total": 1998})

    async def _run() -> None:
        async with _make_client(app) as client:
            resp = await client.get(f"/api/projects/{project_id}/usage")
            assert resp.status_code == 200
            body = resp.json()
            totals = body["totals"]
            assert totals["calls"] == 3
            assert totals["prompt_tokens"] == 160
            assert totals["cached_tokens"] == 90
            assert totals["completion_tokens"] == 60
            # 20 + 100 + 10（cached 抵扣后的有效值口径）
            assert totals["effective_tokens"] == 130
            assert [b["key"] for b in body["by_chapter"]] == [ch1, ch2]
            assert body["by_chapter"][0]["effective_tokens"] == 120
            assert body["by_chapter"][0]["label"] == "第 1 章"
            assert [b["key"] for b in body["by_model"]] == ["m2", "mock-model"]
            assert body["by_model"][0]["effective_tokens"] == 100
            assert body["by_model"][1]["effective_tokens"] == 30
            assert body["by_agent"][0]["key"] == "unknown"
            assert body["default_budget_tokens"] > 0

            filtered = await client.get(
                f"/api/projects/{project_id}/usage", params={"chapter_id": ch2}
            )
            assert filtered.status_code == 200
            filtered_body = filtered.json()
            assert filtered_body["totals"]["calls"] == 1
            assert filtered_body["totals"]["effective_tokens"] == 10

            missing = await client.get("/api/projects/prj_does_not_exist/usage")
            assert missing.status_code == 404

    asyncio.run(_run())
