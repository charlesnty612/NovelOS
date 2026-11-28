"""A1（2026-11-25 · 竞品对标 Wave 4）：写前叙事预报。

方案 §6.1 验收：

1. 生成 3 条候选并选支后 ⇒ ``story_states`` 最新版本号不变、``chapters.outline_json``
   更新为选中分支；
2. 前一章新 commit 推进 ``state_version`` ⇒ 查询返回 ``is_stale=True``，默认禁止盲选
   （``StaleForecastError``；``force=True`` 显式放行并留痕）。
3. 5 维契约：缺维补空并给出 warning（不静默）。
"""

from __future__ import annotations

import json
from pathlib import Path

from packages.core.config import Settings
from packages.core.db import apply_migrations, get_connection
from packages.core.ids import new_id, now_iso
from packages.core.story_state import StoryStateService
from packages.core.story_state.snapshots import latest_snapshot_version
from packages.domain.chapter.forecast import (
    StaleForecastError,
    generate_forecast,
    get_forecast,
    select_branch,
)
from packages.domain.project.models import ProjectCreate
from packages.domain.project.service import ProjectService


def _db(tmp_path: Path) -> str:
    settings = Settings(data_dir=tmp_path, log_level="WARNING")
    apply_migrations(settings.db_path)
    return settings.db_path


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


def _fake_llm(_payload: dict) -> dict:
    return {
        "branches": [
            {
                "title": "正面硬刚",
                "summary": "林夕直接对上敌方首领",
                "beats": ["试探", "交手", "险胜"],
                "character_decisions": [{"character": "林夕", "decision": "迎战", "why": "护人"}],
                "expected_state_changes": ["林夕受伤"],
                "risks": ["伤势影响后续节奏"],
                "intent_alignment": 0.8,
            },
            {
                "title": "迂回策反",
                "summary": "先策反对方副手",
                "beats": ["接触", "谈判", "反水"],
                "character_decisions": [{"character": "林夕", "decision": "谈判", "why": "减少伤亡"}],
                "expected_state_changes": ["敌方副手转为盟友"],
                "risks": ["策反可信度不足"],
                "intent_alignment": 0.65,
            },
            {
                "title": "撤退蓄力",
                "summary": "暂避锋芒，另寻破局",
                "beats": ["撤退", "整备", "夜袭"],
                "character_decisions": [{"character": "林夕", "decision": "撤退", "why": "保存实力"}],
                "expected_state_changes": ["据点失守"],
                "risks": ["读者可能觉得憋屈"],
                "intent_alignment": 0.5,
            },
        ]
    }


def _setup(tmp_path: Path):
    db_path = _db(tmp_path)
    project_id = ProjectService(db_path).create(ProjectCreate(name="预报项目"))["project_id"]
    ch1 = _chapter(db_path, project_id, 1)
    ch2 = _chapter(db_path, project_id, 2)
    StoryStateService(db_path).init_genesis(project_id, ch1)
    return db_path, project_id, ch1, ch2


def _current_version(db_path: str, project_id: str) -> int:
    conn = get_connection(db_path)
    try:
        return int(latest_snapshot_version(conn, project_id)[0])
    finally:
        conn.close()


def _bump_state(db_path: str, project_id: str, chapter_id: str, new_version: int) -> None:
    """用真实 commit 推进正史（模拟后章提交；空 delta 也走完整 commit 流程）。"""
    from tests._shared_common import _make_meta

    svc = StoryStateService(db_path)
    payload = _make_meta(new_id("dlt"), chapter_id, new_version - 1)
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


def test_generate_and_select_keeps_state_version(tmp_path: Path):
    db_path, project_id, _ch1, ch2 = _setup(tmp_path)
    before = _current_version(db_path, project_id)
    forecast = generate_forecast(db_path, project_id, ch2, branch_count=3, llm=_fake_llm)
    assert forecast is not None
    assert len(forecast["branches"]) == 3
    assert forecast["is_stale"] is False
    assert all(
        key in forecast["branches"][0]
        for key in ("beats", "character_decisions", "expected_state_changes", "risks", "intent_alignment")
    )
    assert _current_version(db_path, project_id) == before  # 生成不写正史

    result = select_branch(db_path, project_id, forecast["forecast_id"], 1)
    assert result["branch_index"] == 1
    assert result["outline"]["forecast"]["title"] == "迂回策反"
    assert _current_version(db_path, project_id) == before  # 选支也不写正史

    conn = get_connection(db_path)
    try:
        outline = json.loads(
            conn.execute(
                "SELECT outline_json FROM chapters WHERE chapter_id = ?", (ch2,)
            ).fetchone()["outline_json"]
        )
        assert outline["forecast"]["forecast_id"] == forecast["forecast_id"]
        row = conn.execute(
            "SELECT selected_index, status FROM chapter_forecasts WHERE forecast_id = ?",
            (forecast["forecast_id"],),
        ).fetchone()
        assert row["selected_index"] == 1 and row["status"] == "selected"
    finally:
        conn.close()


def test_stale_forecast_blocks_select_by_default(tmp_path: Path):
    db_path, project_id, _ch1, ch2 = _setup(tmp_path)
    forecast = generate_forecast(db_path, project_id, ch2, branch_count=3, llm=_fake_llm)
    assert forecast["is_stale"] is False

    _bump_state(db_path, project_id, ch2, 2)
    refreshed = get_forecast(db_path, forecast["forecast_id"])
    assert refreshed["base_state_version"] == 1
    assert refreshed["current_state_version"] == 2
    assert refreshed["is_stale"] is True

    # F13：stale 拒绝必须发生在任何写入之前（outline / forecast 状态逐位不变）
    conn = get_connection(db_path)
    try:
        outline_before = conn.execute(
            "SELECT outline_json FROM chapters WHERE chapter_id = ?", (ch2,)
        ).fetchone()["outline_json"]
        status_before = conn.execute(
            "SELECT status, selected_index FROM chapter_forecasts WHERE forecast_id = ?",
            (forecast["forecast_id"],),
        ).fetchone()
    finally:
        conn.close()

    try:
        select_branch(db_path, project_id, forecast["forecast_id"], 0)
        raise AssertionError("stale forecast must be rejected")
    except StaleForecastError as exc:
        assert exc.base_state_version == 1 and exc.current_state_version == 2

    conn = get_connection(db_path)
    try:
        assert conn.execute(
            "SELECT outline_json FROM chapters WHERE chapter_id = ?", (ch2,)
        ).fetchone()["outline_json"] == outline_before
        after = conn.execute(
            "SELECT status, selected_index FROM chapter_forecasts WHERE forecast_id = ?",
            (forecast["forecast_id"],),
        ).fetchone()
        assert after["status"] == status_before["status"]
        assert after["selected_index"] == status_before["selected_index"]
    finally:
        conn.close()

    forced = select_branch(db_path, project_id, forecast["forecast_id"], 0, force=True)
    assert forced["is_stale"] is True
    assert forced["outline"]["forecast"]["forced_stale"] is True


def test_select_uses_single_connection_for_stale_check_and_write(tmp_path: Path, monkeypatch):
    """F13：校验与写入必须在同一连接/事务内完成（旧实现先 get_forecast 再开连接）。"""
    db_path, project_id, _ch1, ch2 = _setup(tmp_path)
    forecast = generate_forecast(db_path, project_id, ch2, branch_count=3, llm=_fake_llm)

    from packages.domain.chapter import forecast as forecast_mod

    real = forecast_mod.get_connection
    calls: list[int] = []

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(forecast_mod, "get_connection", counting)
    forecast_mod.select_branch(db_path, project_id, forecast["forecast_id"], 0)
    assert len(calls) == 1, f"select_branch 开了 {len(calls)} 次连接（要求恰好 1 次）"


def test_missing_dimensions_are_filled_with_warnings(tmp_path: Path):
    db_path, project_id, _ch1, ch2 = _setup(tmp_path)
    forecast = generate_forecast(
        db_path,
        project_id,
        ch2,
        branch_count=2,
        llm=lambda _p: {"branches": [{"title": "只有标题"}, {"title": "第二条", "beats": ["b"]}]},
    )
    assert forecast is not None
    assert any("missing 'beats'" in w for w in forecast["warnings"])
    assert all(b["risks"] == [] and b["intent_alignment"] is None for b in forecast["branches"])
