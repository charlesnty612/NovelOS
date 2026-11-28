"""A4 API（2026-11-25）：提案端点——create → 作者手改 → strict 409 → three_way 200。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from packages.core.db import get_connection
from packages.core.ids import new_id, now_iso
from packages.domain.chapter.service import ChapterService
from packages.domain.project.models import ProjectCreate
from packages.domain.project.service import ProjectService
from tests._shared_common import _create_app, _make_client


def _chapter(db_path: str, project_id: str) -> str:
    chapter_id = new_id("ch")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO chapters
                (chapter_id, project_id, number, title, plan_json,
                 status, visibility, who_knows, created_at, updated_at)
            VALUES (?, ?, 1, '第1章', '{}', 'DRAFTED', 'VISIBLE', NULL, ?, ?)
            """,
            (chapter_id, project_id, now, now),
        )
        conn.commit()
    finally:
        conn.close()
    return chapter_id


def test_proposal_api_strict_conflict_then_three_way(tmp_path: Path):
    app = _create_app(tmp_path)
    db_path = app.state.settings.db_path
    project_id = ProjectService(db_path).create(ProjectCreate(name="提案API"))["project_id"]
    chapter_id = _chapter(db_path, project_id)
    ChapterService(db_path).create_draft(chapter_id, "第一段原文。\n\n第二段原文。", created_by="human")

    async def _run() -> None:
        async with _make_client(app) as client:
            created = await client.post(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals",
                json={"content": "提案改第一段。\n\n第二段原文。", "source": "agent:polisher:v1"},
            )
            assert created.status_code == 201, created.text
            proposal_id = created.json()["proposal_id"]
            assert created.json()["base_draft_version"] == 1

            # 作者手改 → strict 409（带差异摘要）
            ChapterService(db_path).create_draft(
                chapter_id, "作者改第一段。\n\n第二段原文。", created_by="human"
            )
            conflict = await client.post(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals/{proposal_id}/apply",
                json={"merge_strategy": "strict"},
            )
            assert conflict.status_code == 409, conflict.text
            assert conflict.json()["detail"]["expected_version"] == 1
            assert conflict.json()["detail"]["actual_version"] == 2

            merged = await client.post(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals/{proposal_id}/apply",
                json={"merge_strategy": "three_way", "applied_by": "user:local:author"},
            )
            assert merged.status_code == 200, merged.text
            body = merged.json()
            assert body["draft_version"] == 3
            assert body["merge"]["conflicts"]
            assert body["merge"]["conflicts"][0]["resolution"] == "kept_current"

            listed = await client.get(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals"
            )
            assert listed.status_code == 200
            assert [p["status"] for p in listed.json()] == ["applied"]

            missing = await client.get(
                f"/api/projects/{project_id}/chapters/ch_missing/proposals"
            )
            assert missing.status_code == 200 and missing.json() == []

    asyncio.run(_run())


def test_apply_on_non_editable_chapter_is_409_not_500(tmp_path: Path):
    """2026-11-25 对抗审查自捕：章状态不允许追加草稿时必须是 409 可判冲突。

    此前 `ChapterError`（`DraftStatusNotAllowed` 的基类）**不是** ValueError ⇒ route
    的 `except ValueError` 接不住 ⇒ 裸 500。判别点：状态码 409 + detail.code。
    """
    app = _create_app(tmp_path)
    db_path = app.state.settings.db_path
    project_id = ProjectService(db_path).create(ProjectCreate(name="提案状态"))["project_id"]
    chapter_id = _chapter(db_path, project_id)
    ChapterService(db_path).create_draft(chapter_id, "原文。", created_by="human")

    async def _run() -> None:
        async with _make_client(app) as client:
            created = await client.post(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals",
                json={"content": "提案新文。"},
            )
            proposal_id = created.json()["proposal_id"]

            # 把章推回 PLANNED（正文锁定前阶段，create_draft 明确拒绝）
            conn = get_connection(db_path)
            try:
                conn.execute(
                    "UPDATE chapters SET status = 'PLANNED' WHERE chapter_id = ?",
                    (chapter_id,),
                )
                conn.commit()
            finally:
                conn.close()

            applied = await client.post(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals/{proposal_id}/apply",
                json={"merge_strategy": "strict"},
            )
            assert applied.status_code == 409, applied.text
            assert applied.json()["detail"]["code"] == "chapter_status_not_allowed"

    asyncio.run(_run())


def test_reject_applied_proposal_returns_409_and_keeps_status(tmp_path: Path):
    """F6（2026-11-28）：非 pending 驳回必须 409，且 applied_* 审计列逐位不变。"""
    app = _create_app(tmp_path)
    db_path = app.state.settings.db_path
    project_id = ProjectService(db_path).create(ProjectCreate(name="提案驳回"))["project_id"]
    chapter_id = _chapter(db_path, project_id)
    ChapterService(db_path).create_draft(chapter_id, "原文。", created_by="human")

    async def _run() -> None:
        async with _make_client(app) as client:
            created = await client.post(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals",
                json={"content": "提案新文。"},
            )
            proposal_id = created.json()["proposal_id"]

            applied = await client.post(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals/{proposal_id}/apply",
                json={"merge_strategy": "strict", "applied_by": "user:local:author"},
            )
            assert applied.status_code == 200, applied.text
            before = (await client.get(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals"
            )).json()[0]

            rejected = await client.post(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals/{proposal_id}/reject",
                json={"rejected_by": "user:local"},
            )
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["detail"]["code"] == "proposal_not_pending"

            after = (await client.get(
                f"/api/projects/{project_id}/chapters/{chapter_id}/proposals"
            )).json()[0]
            assert after["status"] == "applied"
            assert after["applied_by"] == before["applied_by"]
            assert after["applied_at"] == before["applied_at"]
            assert after["applied_draft_version"] == before["applied_draft_version"]

    asyncio.run(_run())
