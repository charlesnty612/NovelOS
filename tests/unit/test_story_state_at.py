"""S3（2026-11-25 · 竞品对标 Wave 2）：按章时点状态 ``state_at(chapter_no)``。

验收（方案 §4.3 四条）：

1. 顺序提交 1/2/3 章 ⇒ ``state_at(1,"after")`` == 第 1 章提交态、``state_at(2,"before")``
   等于第 1 章提交态；
2. ``state_at(2,"after")`` 不含第 3 章才发生的状态（补写场景的正确输入）；
3. 回滚第 2 章后重提交 ⇒ ``state_at(2,"after")`` 走重放分支（``replayed=True``）且
   不含第 3 章状态；
4. 改第 2 章 delta 后 ⇒ 第 1 章 ``state_at`` 不变、第 3 章 ``state_at`` 变。
"""

from __future__ import annotations

from pathlib import Path

from packages.core.config import Settings
from packages.core.db import apply_migrations, get_connection
from packages.core.ids import new_id
from packages.core.story_state import StoryStateService
from packages.core.story_state.time_point import get_state_at_chapter
from packages.domain.character.models import CharacterCreate
from packages.domain.character.service import CharacterService
from packages.domain.project.models import ProjectCreate
from packages.domain.project.service import ProjectService
from tests._shared_common import _make_meta


def _db(tmp_path: Path) -> str:
    settings = Settings(data_dir=tmp_path, log_level="WARNING")
    apply_migrations(settings.db_path)
    return settings.db_path


def _chapter(db_path: str, project_id: str, number: int) -> str:
    chapter_id = new_id("ch")
    from packages.core.ids import now_iso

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


def _delta(
    delta_id: str,
    chapter_id: str,
    prev_version: int,
    *,
    character_id: str | None = None,
    location: str | None = None,
    event_id: str | None = None,
) -> dict:
    payload = _make_meta(delta_id, chapter_id, prev_version)
    payload["character_changes"] = (
        [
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
        if character_id and location
        else []
    )
    payload["world_changes"] = []
    payload["relationship_changes"] = []
    payload["resolved_hooks"] = []
    payload["new_hooks"] = []
    payload["debt_changes"] = []
    payload["new_events"] = (
        [
            {
                "change_id": f"ev_{delta_id}",
                "op": "add",
                "target_id": event_id,
                "event_id": event_id,
                "type": "encounter",
                "participants": [character_id] if character_id else [],
                "time": {"timeline_day": 1, "in_story_date": None},
                "description": f"事件 {event_id}",
                "confidence": 0.9,
                "evidence": {"chapter_id": chapter_id, "scene_id": None, "excerpt": "x", "span": None},
                "risk_level": "LOW",
            }
        ]
        if event_id
        else []
    )
    return payload


def _submit_and_commit(svc: StoryStateService, payload: dict) -> dict:
    result = svc.submit_delta(payload)
    assert result["status"] == "validated", result
    commit = svc.commit_delta(
        payload["delta_id"],
        {"approved": True, "approver": "user:local:test", "notes": None},
        payload["workflow_run_id"],
    )
    return commit


def _setup(tmp_path: Path):
    db_path = _db(tmp_path)
    project_id = ProjectService(db_path).create(ProjectCreate(name="时点状态项目"))["project_id"]
    character_id = CharacterService(db_path).create(
        project_id, CharacterCreate(name="林夕", role="protagonist")
    )["character_id"]
    ch1 = _chapter(db_path, project_id, 1)
    ch2 = _chapter(db_path, project_id, 2)
    ch3 = _chapter(db_path, project_id, 3)
    svc = StoryStateService(db_path)
    svc.init_genesis(project_id, ch1)
    return db_path, project_id, character_id, ch1, ch2, ch3, svc


def test_state_at_sequential_chapters(tmp_path: Path):
    db_path, project_id, character_id, ch1, ch2, ch3, svc = _setup(tmp_path)

    _submit_and_commit(svc, _delta(new_id("dlt"), ch1, 1, character_id=character_id, location="A"))
    _submit_and_commit(svc, _delta(new_id("dlt"), ch2, 2, character_id=character_id, location="B"))
    event3 = new_id("evt")
    _submit_and_commit(svc, _delta(new_id("dlt"), ch3, 3, character_id=character_id, event_id=event3))

    at1_after = get_state_at_chapter(db_path, project_id, 1, mode="after")
    at2_before = get_state_at_chapter(db_path, project_id, 2, mode="before")
    assert at1_after["replayed"] is False
    assert at1_after["basis"] == "snapshot"
    char_1 = next(c for c in at1_after["state"]["characters"] if c["character_id"] == character_id)
    assert char_1["current_state"]["location"] == "A"
    assert at2_before["state_version"] == at1_after["state_version"]

    at2_after = get_state_at_chapter(db_path, project_id, 2, mode="after")
    char_2 = next(c for c in at2_after["state"]["characters"] if c["character_id"] == character_id)
    assert char_2["current_state"]["location"] == "B"
    # 第 3 章才发生的事件绝不出现在第 2 章时点
    assert event3 not in (at2_after["state"]["events"] or {})
    assert at2_after["state_version"] > at1_after["state_version"]

    at3_after = get_state_at_chapter(db_path, project_id, 3, mode="after")
    assert event3 in (at3_after["state"]["events"] or {})


def test_state_at_out_of_order_replays_without_later_chapter(tmp_path: Path):
    db_path, project_id, character_id, ch1, ch2, ch3, svc = _setup(tmp_path)

    _submit_and_commit(svc, _delta(new_id("dlt"), ch1, 1, character_id=character_id, location="A"))
    commit_v3 = _submit_and_commit(
        svc, _delta(new_id("dlt"), ch2, 2, character_id=character_id, location="B")
    )
    event3 = new_id("evt")
    _submit_and_commit(svc, _delta(new_id("dlt"), ch3, 3, character_id=character_id, event_id=event3))

    # 回滚第 2 章 → 再以新 delta 重提交第 2 章（乱序链：3 章旧 commit 仍在）
    svc.rollback_commit(
        commit_v3["commit_id"], {"approved": True, "approver": "user:local:test", "notes": None}
    )
    latest = svc.get_current_state(project_id)["state_version"]
    _submit_and_commit(svc, _delta(new_id("dlt"), ch2, latest, character_id=character_id, location="B2"))

    at2 = get_state_at_chapter(db_path, project_id, 2, mode="after")
    assert at2["replayed"] is True
    assert at2["basis"] == "replayed"
    char_2 = next(c for c in at2["state"]["characters"] if c["character_id"] == character_id)
    assert char_2["current_state"]["location"] == "B2"
    # 重放链只含第 1、2 章的有效 commit
    assert event3 not in (at2["state"]["events"] or {})
    assert len(at2["deltas_replayed"]) == 2

    # 第 3 章时点在乱序链下同样重放，但必须保留第 3 章事件
    at3 = get_state_at_chapter(db_path, project_id, 3, mode="after")
    assert at3["replayed"] is True
    assert event3 in (at3["state"]["events"] or {})
    char_3 = next(c for c in at3["state"]["characters"] if c["character_id"] == character_id)
    assert char_3["current_state"]["location"] == "B2"


def test_rewriting_chapter_two_changes_chapter_three_not_chapter_one(tmp_path: Path):
    db_path, project_id, character_id, ch1, ch2, ch3, svc = _setup(tmp_path)

    _submit_and_commit(svc, _delta(new_id("dlt"), ch1, 1, character_id=character_id, location="A"))
    commit_v3 = _submit_and_commit(
        svc, _delta(new_id("dlt"), ch2, 2, character_id=character_id, location="B")
    )
    event3 = new_id("evt")
    _submit_and_commit(svc, _delta(new_id("dlt"), ch3, 3, character_id=character_id, event_id=event3))

    before_1 = get_state_at_chapter(db_path, project_id, 1, mode="after")
    before_3 = get_state_at_chapter(db_path, project_id, 3, mode="after")

    svc.rollback_commit(
        commit_v3["commit_id"], {"approved": True, "approver": "user:local:test", "notes": None}
    )
    latest = svc.get_current_state(project_id)["state_version"]
    _submit_and_commit(svc, _delta(new_id("dlt"), ch2, latest, character_id=character_id, location="C"))

    after_1 = get_state_at_chapter(db_path, project_id, 1, mode="after")
    after_3 = get_state_at_chapter(db_path, project_id, 3, mode="after")

    assert after_1["state"] == before_1["state"]
    assert after_3["state"] != before_3["state"]
    char_3 = next(c for c in after_3["state"]["characters"] if c["character_id"] == character_id)
    assert char_3["current_state"]["location"] == "C"


def test_state_before_first_chapter_is_initial(tmp_path: Path):
    db_path, project_id, character_id, ch1, ch2, ch3, svc = _setup(tmp_path)
    at1_before = get_state_at_chapter(db_path, project_id, 1, mode="before")
    assert at1_before["basis"] == "initial"
    assert at1_before["state_version"] == 0
    assert at1_before["replayed"] is False
    # 第 1 章提交后 before 仍是初始态（章节 < 1 无 commit）
    _submit_and_commit(svc, _delta(new_id("dlt"), ch1, 1, character_id=character_id, location="A"))
    again = get_state_at_chapter(db_path, project_id, 1, mode="before")
    assert again["state_version"] == 0


def test_state_before_first_chapter_excludes_chapter_one_delta(tmp_path: Path):
    """「写第 1 章之前」必须是 genesis 态，不能读到第 1 章（及后章）的最新领域态。"""
    db_path, project_id, character_id, ch1, ch2, ch3, svc = _setup(tmp_path)
    _submit_and_commit(svc, _delta(new_id("dlt"), ch1, 1, character_id=character_id, location="A"))
    event2 = new_id("evt")
    _submit_and_commit(svc, _delta(new_id("dlt"), ch2, 2, character_id=character_id, event_id=event2))

    before_1 = get_state_at_chapter(db_path, project_id, 1, mode="before")
    char = next(c for c in before_1["state"]["characters"] if c["character_id"] == character_id)
    # 第 1 章写下的 location="A" 不得出现在「第 1 章之前」
    assert char["current_state"].get("location") != "A"
    # 第 2 章才发生的事件同样不得出现
    assert event2 not in (before_1["state"]["events"] or {})
    assert before_1["basis"] == "initial"
    assert before_1["state_version"] == 0
