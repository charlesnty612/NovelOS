"""装配层时点状态判定（2026-11-25 · 竞品对标 Wave 2 · S3）。

职责只有一件事：**这一章是不是「补写/重产早期章」**？

* 否（写最新章 / 项目尚无提交）⇒ 返回 ``None``，装配逐字走原路径（零额外开销）；
* 是（``target < 最新有效提交章号``）⇒ 返回 ``get_state_at_chapter(..., mode="before")``
  的结果，供 writer / director 把角色状态侧替换为「该章之前」的时点快照。

缓存键：现有键已含 ``(project_id, state_version=MAX(story_states), chapter_no, ...)``
（见 ``context_engine/cache.py``）。补写第 2 章与重产第 5 章因 ``chapter_no`` 不同
天然不互相命中；任一章重新提交都会推进 ``state_version`` ⇒ 旧键失效。故**不改造
键结构**（方案 §4.3 建议的 ``effective_snapshot_version`` 维度是过度失效优化，收益
小于改造 cache 预判面的风险），本模块只负责「内容侧取对状态」。
"""

from __future__ import annotations

from typing import Any

from packages.core.story_state.time_point import (
    get_state_at_chapter,
    latest_committed_chapter_no,
)


def resolve_time_point_state(
    db_path: str, project_id: str, chapter_number: Any
) -> dict[str, Any] | None:
    """补写/重产早期章时返回第 ``chapter_number`` 章写前状态；否则 ``None``。"""
    if not chapter_number:
        return None
    try:
        target = int(chapter_number)
    except (TypeError, ValueError):
        return None
    if target < 1:
        return None
    latest = latest_committed_chapter_no(db_path, project_id)
    # 判据：目标章**已提交过**（含重产自身）= 当前快照已混入目标章/后章状态 ⇒ 必须切时点；
    # 目标章还没提交（target > latest）= 当前快照恰好就是「该章之前」⇒ 零额外开销。
    if latest is None or target > latest:
        return None
    return get_state_at_chapter(db_path, project_id, target, mode="before")


def time_point_payload_meta(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """装配 payload 里的可观测段（只放元信息，不重复整份快照）。"""
    if not result:
        return None
    return {
        "state_version": result.get("state_version"),
        "chapter_no": result.get("chapter_no"),
        "mode": result.get("mode"),
        "replayed": result.get("replayed", False),
        "warnings": list(result.get("warnings") or []),
    }


__all__ = ["resolve_time_point_state", "time_point_payload_meta"]
