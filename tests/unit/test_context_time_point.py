"""S3（2026-11-25 · 竞品对标 Wave 2）：装配层按章时点注入。

验收（方案 §4.3 第 2 条半 + 装配纪律）：

* 为第 2 章装配 writer_input ⇒ 角色状态是**第 1 章提交态**，绝不出现第 3 章才发生的变化；
* 重产第 3 章 ⇒ 角色状态是**第 2 章提交态**（不是最新快照里的第 3 章后状态）；
* 写尚未提交的新章 ⇒ 用当前快照（``story_state_time_point`` 键不出现，零额外开销）；
* director_input 与 writer 同口径。
"""

from __future__ import annotations

from pathlib import Path

from packages.core.config import Settings
from packages.core.context_engine.director_input import build_director_input
from packages.core.context_engine.writer_input import build_writer_input
from packages.core.db import apply_migrations, get_connection
from packages.core.ids import new_id, now_iso
from packages.core.story_state import StoryStateService
from packages.domain.character.models import CharacterCreate
from packages.domain.character.service import CharacterService
from packages.domain.project.models import ProjectCreate
from packages.domain.project.service import ProjectService
from tests._shared_common import _make_meta


def _setup(tmp_path: Path):
    settings = Settings(data_dir=tmp_path, log_level="WARNING")
    apply_migrations(settings.db_path)
    db_path = settings.db_path
    project_id = ProjectService(db_path).create(ProjectCreate(name="时点装配项目"))["project_id"]
    character_id = CharacterService(db_path).create(
        project_id, CharacterCreate(name="林夕", role="protagonist")
    )["character_id"]
    chapters: dict[int, str] = {}
    for number in (1, 2, 3, 4):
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
        chapters[number] = chapter_id
    svc = StoryStateService(db_path)
    svc.init_genesis(project_id, chapters[1])
    return db_path, project_id, character_id, chapters, svc


def _commit_location(svc: StoryStateService, chapter_id: str, prev: int, character_id: str, location: str) -> None:
    delta_id = new_id("dlt")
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
    result = svc.submit_delta(payload)
    assert result["status"] == "validated", result
    svc.commit_delta(
        payload["delta_id"],
        {"approved": True, "approver": "user:local:test", "notes": None},
        payload["workflow_run_id"],
    )


def _location(payload: dict, character_id: str) -> str:
    excerpt = next(
        c for c in payload["character_state_excerpts"] if c.get("character_id") == character_id
    )
    return excerpt["current_state"]["location"]


def test_writer_input_uses_state_before_target_chapter(tmp_path: Path):
    db_path, project_id, character_id, chapters, svc = _setup(tmp_path)
    _commit_location(svc, chapters[1], 1, character_id, "A")
    _commit_location(svc, chapters[2], 2, character_id, "B")
    _commit_location(svc, chapters[3], 3, character_id, "C")

    # 补写第 2 章：看到的世界应是第 1 章之后（A），不是最新（C）
    payload2 = build_writer_input(db_path, chapters[2], {}, relevance_trim=False)
    assert _location(payload2, character_id) == "A"
    assert payload2["story_state_time_point"]["chapter_no"] == 2
    assert payload2["story_state_time_point"]["mode"] == "before"

    # 重产第 3 章：看到第 2 章之后（B），不含第 3 章自身的 C
    payload3 = build_writer_input(db_path, chapters[3], {}, relevance_trim=False)
    assert _location(payload3, character_id) == "B"

    # 写尚未提交的第 4 章：当前快照就是「第 4 章之前」⇒ 不加时点段
    payload4 = build_writer_input(db_path, chapters[4], {}, relevance_trim=False)
    assert _location(payload4, character_id) == "C"
    assert "story_state_time_point" not in payload4


def test_writer_input_for_first_chapter_uses_genesis_state(tmp_path: Path):
    """重产第 1 章：角色状态必须是 genesis（写前）态，不能是全书最新态。"""
    db_path, project_id, character_id, chapters, svc = _setup(tmp_path)
    _commit_location(svc, chapters[1], 1, character_id, "A")
    _commit_location(svc, chapters[2], 2, character_id, "B")
    _commit_location(svc, chapters[3], 3, character_id, "C")

    payload1 = build_writer_input(db_path, chapters[1], {}, relevance_trim=False)
    excerpt = next(
        c for c in payload1["character_state_excerpts"] if c.get("character_id") == character_id
    )
    assert excerpt["current_state"].get("location") != "A"
    assert payload1["story_state_time_point"]["chapter_no"] == 1
    assert payload1["story_state_time_point"]["mode"] == "before"
    assert payload1["story_state_time_point"]["state_version"] == 0


def test_director_input_same_time_point_rule(tmp_path: Path):
    db_path, project_id, character_id, chapters, svc = _setup(tmp_path)
    _commit_location(svc, chapters[1], 1, character_id, "A")
    _commit_location(svc, chapters[2], 2, character_id, "B")
    _commit_location(svc, chapters[3], 3, character_id, "C")

    payload2 = build_director_input(
        db_path, project_id, chapters[2], "", target_word_count=3000
    )
    assert _location(payload2, character_id) == "A"
    assert payload2["story_state_time_point"]["mode"] == "before"

    payload3 = build_director_input(
        db_path, project_id, chapters[3], "", target_word_count=3000
    )
    assert _location(payload3, character_id) == "B"

    payload4 = build_director_input(
        db_path, project_id, chapters[4], "", target_word_count=3000
    )
    assert _location(payload4, character_id) == "C"
    assert "story_state_time_point" not in payload4
