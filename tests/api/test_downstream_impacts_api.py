"""A3（2026-11-25）：``GET /api/projects/{pid}/chapters/{cid}/downstream-impacts``。

API 层薄（ensure + 404 + 透传），但端点收下的参数必须有消费方测试——
这里走真实 commit 流程落 impacts，再由 HTTP 端点读回。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from packages.core.db import get_connection
from packages.core.ids import new_id, now_iso
from packages.core.story_state import StoryStateService
from packages.domain.character.models import CharacterCreate
from packages.domain.character.service import CharacterService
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


def _delta(delta_id: str, chapter_id: str, prev: int, character_id: str, location: str) -> dict:
    payload = _make_meta(delta_id, chapter_id, prev)
    payload["character_changes"] = [
        {
            "change_id": f"cc_{delta_id}",
            "op": "update",
            "target_id": character_id,
            "character_id": character_id,
            "facet": "state",
            "field": "state.location",
            "before": "Unknown",
            "after": location,
            "confidence": 0.9,
            "evidence": {"chapter_id": chapter_id, "scene_id": None, "excerpt": "x", "span": None},
            "risk_level": "LOW",
        }
    ]
    payload["world_changes"] = []
    payload["relationship_changes"] = []
    payload["resolved_hooks"] = []
    payload["new_hooks"] = []
    payload["debt_changes"] = []
    payload["new_events"] = []
    return payload


def _commit(svc: StoryStateService, payload: dict) -> None:
    assert svc.submit_delta(payload)["status"] == "validated"
    svc.commit_delta(
        payload["delta_id"],
        {"approved": True, "approver": "user:local:test", "notes": None},
        payload["workflow_run_id"],
    )


def test_downstream_impacts_endpoint(tmp_path: Path):
    app = _create_app(tmp_path)
    db_path = app.state.settings.db_path
    project_id = ProjectService(db_path).create(ProjectCreate(name="影响面 API"))["project_id"]
    character_id = CharacterService(db_path).create(
        project_id, CharacterCreate(name="林夕", role="protagonist")
    )["character_id"]
    ch1 = _chapter(db_path, project_id, 1)
    ch2 = _chapter(db_path, project_id, 2)
    svc = StoryStateService(db_path)
    svc.init_genesis(project_id, ch1)
    _commit(svc, _delta(new_id("dlt"), ch1, 1, character_id, "A"))
    _commit(svc, _delta(new_id("dlt"), ch2, 2, character_id, "B"))

    async def _run() -> None:
        async with _make_client(app) as client:
            resp = await client.get(
                f"/api/projects/{project_id}/chapters/{ch1}/downstream-impacts"
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["chapter_number"] == 1
            assert [d["chapter_number"] for d in body["direct"]] == [2]
            assert body["direct"][0]["matched_entities"] == [f"character:{character_id}"]

            missing = await client.get(
                f"/api/projects/{project_id}/chapters/ch_missing/downstream-impacts"
            )
            assert missing.status_code == 404

    asyncio.run(_run())
