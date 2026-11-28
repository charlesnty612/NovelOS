"""A1 API（2026-11-25）：预报端点——生成（注入 fake LLM）→ select → stale 409。

真实模型调用被 ``monkeypatch`` 顶替（AGENTS §一 硬约束 2：改软件禁真实 LLM 调用）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from packages.core.agent_runtime import AgentOutputError, PromptNotFoundError
from packages.core.db import get_connection
from packages.core.ids import new_id, now_iso
from packages.core.model_router import ModelNotConfiguredError, ProviderError
from packages.core.story_state import StoryStateService
from packages.domain.project.models import ProjectCreate
from packages.domain.project.service import ProjectService
from tests._shared_common import _create_app, _make_client, _make_meta


def _chapter(db_path: str, project_id: str, number: int) -> str:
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


def test_forecast_api_generate_select_and_stale(tmp_path: Path, monkeypatch):
    app = _create_app(tmp_path)
    db_path = app.state.settings.db_path
    project_id = ProjectService(db_path).create(ProjectCreate(name="预报API"))["project_id"]
    ch1 = _chapter(db_path, project_id, 1)
    ch2 = _chapter(db_path, project_id, 2)
    StoryStateService(db_path).init_genesis(project_id, ch1)

    branches = {
        "branches": [
            {"title": "A", "beats": ["b1"], "intent_alignment": 0.9},
            {"title": "B", "beats": ["b2"], "intent_alignment": 0.6},
            {"title": "C", "beats": ["b3"], "intent_alignment": 0.4},
        ]
    }
    monkeypatch.setattr(
        "packages.domain.chapter.forecast._default_llm",
        lambda payload, db: branches,
    )

    async def _run() -> None:
        async with _make_client(app) as client:
            created = await client.post(
                f"/api/projects/{project_id}/chapters/{ch2}/forecast",
                json={"branch_count": 3},
            )
            assert created.status_code == 201, created.text
            body = created.json()
            assert len(body["branches"]) == 3
            assert body["is_stale"] is False

            selected = await client.post(
                f"/api/projects/{project_id}/chapters/{ch2}/forecast/{body['forecast_id']}/select",
                json={"branch_index": 0},
            )
            assert selected.status_code == 200, selected.text
            assert selected.json()["outline"]["forecast"]["title"] == "A"

            missing = await client.post(
                f"/api/projects/{project_id}/chapters/ch_missing/forecast",
                json={"branch_count": 3},
            )
            assert missing.status_code == 404

    asyncio.run(_run())

    # 后章提交推进正史 → 同一预报 stale（select 默认 409）
    svc = StoryStateService(db_path)
    payload = _make_meta(new_id("dlt"), ch2, 1)
    for key in (
        "character_changes",
        "world_changes",
        "relationship_changes",
        "resolved_hooks",
        "new_hooks",
        "debt_changes",
        "new_events",
    ):
        payload[key] = []
    assert svc.submit_delta(payload)["status"] == "validated"
    svc.commit_delta(
        payload["delta_id"],
        {"approved": True, "approver": "user:local:test", "notes": None},
        payload["workflow_run_id"],
    )

    async def _run_stale() -> None:
        async with _make_client(app) as client:
            got = await client.get(
                f"/api/projects/{project_id}/chapters/{ch2}/forecasts"
            )
            assert got.status_code == 200
            assert got.json()[0]["is_stale"] is True
            conflict = await client.post(
                f"/api/projects/{project_id}/chapters/{ch2}/forecast/{got.json()[0]['forecast_id']}/select",
                json={"branch_index": 1},
            )
            assert conflict.status_code == 409, conflict.text
            assert conflict.json()["detail"]["code"] == "forecast_stale"

    asyncio.run(_run_stale())


@pytest.mark.parametrize(
    ("exc_factory", "expected_status", "expected_error"),
    [
        (lambda: ProviderError("mock", "boom", status_code=503), 502, "provider_error"),
        (lambda: AgentOutputError("bad output"), 502, "agent_output_invalid"),
        (lambda: ValueError("forecast output is not valid JSON"), 502, "agent_output_invalid"),
        (lambda: ModelNotConfiguredError("narrative_forecaster"), 422, None),
        (lambda: PromptNotFoundError("narrative_forecaster"), 404, None),
    ],
)
def test_create_forecast_maps_agent_errors(
    tmp_path: Path, monkeypatch, exc_factory, expected_status, expected_error
):
    """F7（2026-11-28）：模型/解析失败必须是 502/422/404，不能裸 500。"""
    app = _create_app(tmp_path)
    db_path = app.state.settings.db_path
    project_id = ProjectService(db_path).create(ProjectCreate(name="预报错误映射"))["project_id"]
    chapter_id = _chapter(db_path, project_id, 1)
    StoryStateService(db_path).init_genesis(project_id, chapter_id)

    def boom(payload, db):
        raise exc_factory()

    monkeypatch.setattr("packages.domain.chapter.forecast._default_llm", boom)

    async def _run() -> None:
        async with _make_client(app) as client:
            resp = await client.post(
                f"/api/projects/{project_id}/chapters/{chapter_id}/forecast",
                json={"branch_count": 3},
            )
            assert resp.status_code == expected_status, resp.text
            if expected_error is not None:
                assert resp.json()["detail"]["error"] == expected_error
            if expected_error == "provider_error":
                assert resp.json()["detail"]["status_code"] == 503

    asyncio.run(_run())
