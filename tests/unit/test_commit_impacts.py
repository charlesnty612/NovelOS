"""A3（2026-11-25 · 竞品对标 Wave 3）：改动影响面台账 ``commit_impacts``。

方案 §5.3 四条验收：

1. 第 2 章埋 hook、第 5 章回收 ⇒ ``direct`` 含第 5 章（``matched_entities`` 命中），
   第 4 章（无关）不出现；
2. 第 2 章触碰角色、第 5 章再触碰同一角色 ⇒ ``transitive`` 含第 5 章（深度 1）；
3. 后章已提交但无 impacts 记录（历史章）⇒ ``undetermined`` 显式登记
   ``reason='no_impact_fingerprint'``；
4. 回滚某 commit ⇒ 该 commit 的 impacts 同事务清除（不影响其余章）。
"""

from __future__ import annotations

from pathlib import Path

from packages.core.config import Settings
from packages.core.db import apply_migrations, get_connection
from packages.core.ids import new_id, now_iso
from packages.core.story_state import StoryStateService
from packages.core.story_state.impacts import query_downstream_impacts
from packages.domain.character.models import CharacterCreate
from packages.domain.character.service import CharacterService
from packages.domain.project.models import ProjectCreate
from packages.domain.project.service import ProjectService
from tests._shared_common import _make_meta


def _db(tmp_path: Path) -> str:
    settings = Settings(data_dir=tmp_path, log_level="WARNING")
    apply_migrations(settings.db_path)
    return settings.db_path


def _chapter(db_path: str, project_id: str, number: int, *, plan_json: str = "{}") -> str:
    chapter_id = new_id("ch")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO chapters
                (chapter_id, project_id, number, title, plan_json,
                 status, visibility, who_knows, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'DRAFTED', 'VISIBLE', NULL, ?, ?)
            """,
            (chapter_id, project_id, number, f"第{number}章", plan_json, now, now),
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
    new_hook: dict | None = None,
    resolved_hook: dict | None = None,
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
                "evidence": {
                    "chapter_id": chapter_id,
                    "scene_id": None,
                    "excerpt": "x",
                    "span": None,
                },
                "risk_level": "LOW",
            }
        ]
        if character_id and location
        else []
    )
    payload["world_changes"] = []
    payload["relationship_changes"] = []
    payload["resolved_hooks"] = [resolved_hook] if resolved_hook else []
    payload["new_hooks"] = [new_hook] if new_hook else []
    payload["debt_changes"] = []
    payload["new_events"] = []
    return payload


def _evidence(chapter_id: str) -> dict:
    return {"chapter_id": chapter_id, "scene_id": None, "excerpt": "x", "span": None}


def _hook(hook_id: str, chapter_id: str) -> dict:
    return {
        "change_id": f"nh_{hook_id}",
        "op": "add",
        "target_id": hook_id,
        "hook_id": hook_id,
        "name": f"伏笔 {hook_id}",
        "importance": 0.8,
        "expected_payoff_chapter_id": None,
        "description": "测试伏笔",
        "confidence": 0.9,
        "evidence": _evidence(chapter_id),
        "risk_level": "LOW",
    }


def _resolve_hook(hook_id: str, chapter_id: str) -> dict:
    return {
        "change_id": f"rh_{hook_id}",
        "op": "update",
        "target_id": hook_id,
        "hook_id": hook_id,
        "to_status": "RESOLVED",
        "payoff_summary": "回收",
        "confidence": 0.9,
        "evidence": _evidence(chapter_id),
        "risk_level": "LOW",
    }


def _commit(svc: StoryStateService, payload: dict) -> dict:
    result = svc.submit_delta(payload)
    assert result["status"] == "validated", result
    return svc.commit_delta(
        payload["delta_id"],
        {"approved": True, "approver": "user:local:test", "notes": None},
        payload["workflow_run_id"],
    )


def _setup(tmp_path: Path, numbers: tuple[int, ...] = (1, 2, 3, 4, 5, 6, 7)):
    db_path = _db(tmp_path)
    project_id = ProjectService(db_path).create(ProjectCreate(name="影响面项目"))["project_id"]
    character_id = CharacterService(db_path).create(
        project_id, CharacterCreate(name="林夕", role="protagonist")
    )["character_id"]
    chapters = {n: _chapter(db_path, project_id, n) for n in numbers}
    svc = StoryStateService(db_path)
    svc.init_genesis(project_id, chapters[1])
    return db_path, project_id, character_id, chapters, svc


def test_direct_impact_on_hook_resolution(tmp_path: Path):
    db_path, project_id, character_id, chapters, svc = _setup(tmp_path)
    hook_id = new_id("hk")
    _commit(svc, _delta(new_id("dlt"), chapters[2], 1, new_hook=_hook(hook_id, chapters[2])))
    # 第 4 章与 hook 无关（只改自己的角色位置）
    _commit(svc, _delta(new_id("dlt"), chapters[4], 2, character_id=character_id, location="D4"))
    _commit(
        svc,
        _delta(
            new_id("dlt"),
            chapters[5],
            3,
            resolved_hook=_resolve_hook(hook_id, chapters[5]),
        ),
    )

    result = query_downstream_impacts(db_path, project_id, chapters[2])
    assert result is not None
    assert result["chapter_number"] == 2
    assert f"hook:{hook_id}" in result["own_entities"]
    direct_numbers = [d["chapter_number"] for d in result["direct"]]
    assert direct_numbers == [5]
    assert f"hook:{hook_id}" in result["direct"][0]["matched_entities"]
    assert 4 not in direct_numbers
    assert result["transitive"] == []
    # 第 4 章有指纹（改角色）但没命中 hook ⇒ 不属于 undetermined
    assert [u["chapter_number"] for u in result["undetermined"]] == []


def test_transitive_impact_through_rewritten_entity(tmp_path: Path):
    db_path, project_id, character_id, chapters, svc = _setup(tmp_path)
    hook_b = new_id("hk")
    _commit(svc, _delta(new_id("dlt"), chapters[2], 1, character_id=character_id, location="A"))
    # 第 3 章：既触碰 c1（与第 2 章直接相关），又新埋 hook_b（新实体）
    payload3 = _delta(
        new_id("dlt"),
        chapters[3],
        2,
        character_id=character_id,
        location="B",
        new_hook=_hook(hook_b, chapters[3]),
    )
    _commit(svc, payload3)
    # 第 5 章只回收 hook_b（不碰 c1）⇒ 只能经第 3 章新写实体传导
    _commit(
        svc,
        _delta(
            new_id("dlt"),
            chapters[5],
            3,
            resolved_hook=_resolve_hook(hook_b, chapters[5]),
        ),
    )

    result = query_downstream_impacts(db_path, project_id, chapters[2])
    assert [d["chapter_number"] for d in result["direct"]] == [3]
    assert [t["chapter_number"] for t in result["transitive"]] == [5]
    assert result["transitive"][0]["depth"] == 1
    assert f"hook:{hook_b}" in result["transitive"][0]["matched_entities"]


def test_undetermined_when_later_chapter_has_no_fingerprint(tmp_path: Path):
    db_path, project_id, character_id, chapters, svc = _setup(tmp_path)
    _commit(svc, _delta(new_id("dlt"), chapters[2], 1, character_id=character_id, location="A"))

    # 历史章：delta 正常落库，但 commit 行手工插（模拟 0039 上线前已提交、无指纹的老章）
    payload6 = _delta(
        new_id("dlt"), chapters[6], 2, character_id=character_id, location="L6"
    )
    assert svc.submit_delta(payload6)["status"] == "validated"
    conn = get_connection(db_path)
    try:
        now = now_iso()
        branch = conn.execute(
            "SELECT branch_id FROM branches WHERE project_id = ? AND name = 'main'",
            (project_id,),
        ).fetchone()
        conn.execute(
            """
            INSERT INTO commits
                (commit_id, project_id, branch_id, chapter_id,
                 previous_state_version, resulting_state_version,
                 delta_id, validation_json, author_approval_json,
                 timestamp, workflow_run_id, rollback_of, draft_version)
            VALUES (?, ?, ?, ?, 2, 3, ?, '{}', '{}', ?, ?, NULL, NULL)
            """,
            (
                new_id("cmt"),
                project_id,
                branch["branch_id"],
                chapters[6],
                payload6["delta_id"],
                now,
                new_id("run"),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    result = query_downstream_impacts(db_path, project_id, chapters[2])
    assert [u["chapter_number"] for u in result["undetermined"]] == [6]
    assert result["undetermined"][0]["reason"] == "no_impact_fingerprint"


def test_no_entity_change_chapter_does_not_report_undetermined(tmp_path: Path):
    """2026-11-25 对抗审查自捕：纯过渡章（delta 无任何实体变更）不应产生影响面噪声。

    判别点：本章 ``own_entities`` 为空 ⇒ 三组全空，**即使后章是无指纹老章**也不标
    ``undetermined``（否则无变更的章上会挂一串「无法判定」）。
    """
    db_path, project_id, character_id, chapters, svc = _setup(tmp_path)
    # 第 2 章：delta 只有 meta，7 个实体数组全空 ⇒ 不写任何 impact 行
    _commit(svc, _delta(new_id("dlt"), chapters[2], 1))

    # 第 6 章：无指纹老章（若有实体变更才会被标 undetermined）
    payload6 = _delta(new_id("dlt"), chapters[6], 2, character_id=character_id, location="L6")
    assert svc.submit_delta(payload6)["status"] == "validated"
    conn = get_connection(db_path)
    try:
        now = now_iso()
        branch = conn.execute(
            "SELECT branch_id FROM branches WHERE project_id = ? AND name = 'main'",
            (project_id,),
        ).fetchone()
        conn.execute(
            """
            INSERT INTO commits
                (commit_id, project_id, branch_id, chapter_id,
                 previous_state_version, resulting_state_version,
                 delta_id, validation_json, author_approval_json,
                 timestamp, workflow_run_id, rollback_of, draft_version)
            VALUES (?, ?, ?, ?, 2, 3, ?, '{}', '{}', ?, ?, NULL, NULL)
            """,
            (
                new_id("cmt"),
                project_id,
                branch["branch_id"],
                chapters[6],
                payload6["delta_id"],
                now,
                new_id("run"),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    result = query_downstream_impacts(db_path, project_id, chapters[2])
    assert result is not None
    assert result["own_entities"] == []
    assert result["direct"] == []
    assert result["transitive"] == []
    assert result["undetermined"] == []


def test_rollback_clears_impacts_of_rolled_back_commit(tmp_path: Path):
    db_path, project_id, character_id, chapters, svc = _setup(tmp_path)
    _commit(svc, _delta(new_id("dlt"), chapters[1], 1, character_id=character_id, location="A"))
    commit_v3 = _commit(
        svc, _delta(new_id("dlt"), chapters[2], 2, character_id=character_id, location="B")
    )
    assert [d["chapter_number"] for d in query_downstream_impacts(
        db_path, project_id, chapters[1]
    )["direct"]] == [2]

    svc.rollback_commit(
        commit_v3["commit_id"], {"approved": True, "approver": "user:local:test", "notes": None}
    )

    after = query_downstream_impacts(db_path, project_id, chapters[1])
    assert after["direct"] == []
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT COUNT(*) AS n FROM commit_impacts WHERE commit_id = ?",
            (commit_v3["commit_id"],),
        ).fetchone()
        assert int(rows["n"]) == 0
    finally:
        conn.close()
