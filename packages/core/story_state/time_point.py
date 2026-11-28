"""按章时点状态查询（2026-11-25 · 竞品对标 Wave 2 · S3）。

``get_state_at_chapter(db_path, project_id, chapter_no, mode)`` 回答两个问题：

* ``mode="after"``：**第 1..N 章全部有效提交应用之后**的状态（第 N 章提交态）；
* ``mode="before"``：**第 1..N-1 章**的状态（写第 N 章时的前置状态）。

为什么需要它：主链读 ``get_current_state`` 恒取**最新**快照。补写/重产早期章时，
最新快照里已经混入了后章的角色状态与事件——把这些喂给 writer，等于让模型提前
「知道」尚未发生的事。

算法（方案 §4.3）：

1. **有效提交**：main 分支上 ``rollback_of IS NULL``，且没有被任何其它 commit
   回滚（``NOT EXISTS r.rollback_of = c.commit_id``）。
2. **快路径（O(1)）**：有效提交按 ``resulting_state_version`` 升序时章号单调不降，
   且目标版本之前没有「后章 commit」混入 ⇒ 直接读 ``story_states`` 快照。
   常规线性推进（99% 场景）走这条。
3. **重放路径**：重提交早期章 / 回滚后重提会让版本序与章号序交错 ⇒ 目标快照里
   可能含后章状态。此时从 v0 初始态起按 **章号升序** 重放「每章最后一个有效
   commit」的 delta（复用 ``apply_delta``，零新算法），返回 ``replayed=True``。
4. 没有任何有效提交（写第 1 章之前 / 空项目）⇒ ``build_initial_state``（v0）。

⚠️ 重放路径的固有语义代价：第 3 章的 delta 是在**旧**第 2 章状态上产出的，
把它叠加到重提交后的新第 2 章状态上可能产生语义漂移。故返回 ``replayed=True``
与 ``warnings``，调用方（装配层）据此决定是否提示作者复核。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Literal

from packages.core.db import get_connection

from .applier import apply_delta
from .snapshot import build_initial_state

StateAtMode = Literal["after", "before"]

_VALID_MODES = ("after", "before")


def _main_branch_id(conn: sqlite3.Connection, project_id: str) -> str | None:
    row = conn.execute(
        "SELECT branch_id FROM branches WHERE project_id = ? AND name = 'main'",
        (project_id,),
    ).fetchone()
    return row["branch_id"] if row is not None else None


def _effective_commits(
    conn: sqlite3.Connection, project_id: str, main_branch_id: str | None
) -> list[dict[str, Any]]:
    """main 分支上未被回滚的 commit（含章号），按 resulting_state_version 升序。"""
    sql = """
        SELECT c.commit_id, c.chapter_id, c.resulting_state_version AS state_version,
               c.delta_id, c.previous_state_version, ch.number AS chapter_number
        FROM commits c
        JOIN chapters ch ON ch.chapter_id = c.chapter_id
        WHERE c.project_id = ?
          AND c.rollback_of IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM commits r
              WHERE r.project_id = c.project_id AND r.rollback_of = c.commit_id
          )
    """
    params: list[Any] = [project_id]
    if main_branch_id is not None:
        sql += " AND c.branch_id = ?"
        params.append(main_branch_id)
    sql += " ORDER BY c.resulting_state_version ASC"
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _snapshot_at(conn: sqlite3.Connection, project_id: str, version: int) -> dict | None:
    row = conn.execute(
        "SELECT snapshot_json FROM story_states WHERE project_id = ? AND state_version = ?",
        (project_id, version),
    ).fetchone()
    if row is None:
        return None
    try:
        snap = json.loads(row["snapshot_json"])
    except (TypeError, ValueError):
        return None
    if not isinstance(snap, dict):
        return None
    snap["state_version"] = version
    return snap


def _delta_payload(conn: sqlite3.Connection, delta_id: str) -> tuple[dict | None, str | None]:
    row = conn.execute(
        "SELECT payload_json, status FROM state_deltas WHERE delta_id = ?", (delta_id,)
    ).fetchone()
    if row is None:
        return None, "delta_missing"
    if row["status"] != "applied":
        return None, f"delta_status_{row['status']}"
    try:
        payload = json.loads(row["payload_json"])
    except (TypeError, ValueError):
        return None, "delta_payload_unreadable"
    return (payload if isinstance(payload, dict) else None), None


def _baseline_state(conn: sqlite3.Connection, project_id: str) -> tuple[dict, int]:
    """重放基线：项目**最早**的全量快照（genesis）；无快照才退回领域表组装。

    ⚠️ 不能拿 ``build_initial_state`` 当默认基线：它按领域表
    ``MAX(state_version)`` 组装，读到的是**当前最新**领域态（已含后章变化），
    在其上重放早期 delta 等于把后章状态又叠一遍。只有项目从未物化过快照
    （写第 1 章之前的空项目）才适用。
    """
    row = conn.execute(
        "SELECT state_version, snapshot_json FROM story_states "
        "WHERE project_id = ? ORDER BY state_version ASC LIMIT 1",
        (project_id,),
    ).fetchone()
    if row is not None:
        try:
            snap = json.loads(row["snapshot_json"])
        except (TypeError, ValueError):
            snap = None
        if isinstance(snap, dict):
            snap["state_version"] = int(row["state_version"])
            return snap, int(row["state_version"])
    initial = build_initial_state(conn, project_id)
    initial["state_version"] = 0
    return initial, 0


def latest_committed_chapter_no(db_path: str, project_id: str) -> int | None:
    """main 分支上**有效提交**覆盖到的最大章号；没有有效提交返回 None。

    用于判断「目标章是不是补写/重产」：``target < latest`` ⇒ 该章之前的
    世界状态已不是最新快照，装配须切时点读。
    """
    conn = get_connection(db_path)
    try:
        main_branch_id = _main_branch_id(conn, project_id)
        commits = _effective_commits(conn, project_id, main_branch_id)
    finally:
        conn.close()
    if not commits:
        return None
    return max(int(c["chapter_number"]) for c in commits)


def get_state_at_chapter(
    db_path: str,
    project_id: str,
    chapter_no: int,
    *,
    mode: StateAtMode = "after",
) -> dict[str, Any]:
    """返回第 ``chapter_no`` 章的时点状态（详见模块 docstring）。"""
    if mode not in _VALID_MODES:
        raise ValueError(f"mode must be one of {_VALID_MODES}, got {mode!r}")
    if chapter_no < 1:
        raise ValueError("chapter_no must be >= 1")

    conn = get_connection(db_path)
    try:
        main_branch_id = _main_branch_id(conn, project_id)
        commits = _effective_commits(conn, project_id, main_branch_id)
        # 逾期口径：after 看 <=N；before 看 <N（写第 N 章前的世界）
        selected = [
            c for c in commits
            if (c["chapter_number"] <= chapter_no if mode == "after" else c["chapter_number"] < chapter_no)
        ]
        # 每章最后一个有效 commit（列表按 version 升序，同章后写覆盖先写）
        per_chapter: dict[int, dict[str, Any]] = {}
        for c in selected:
            per_chapter[int(c["chapter_number"])] = c

        if not per_chapter:
            # 「写第 1 章之前」≠ 空项目：项目可能已有 ch1 及后章提交，
            # 此时必须回到 genesis 快照；直接 build_initial_state 会读到
            # 领域表当前最新态（已含后章变化）。
            initial, _base_version = _baseline_state(conn, project_id)
            initial["state_version"] = 0
            return {
                "project_id": project_id,
                "chapter_no": chapter_no,
                "mode": mode,
                "state_version": 0,
                "state": initial,
                "replayed": False,
                "basis": "initial",
                "commit_id": None,
                "deltas_replayed": [],
                "warnings": [],
            }

        target = per_chapter[max(per_chapter)]
        target_version = int(target["state_version"])
        ordered = sorted(selected, key=lambda c: int(c["state_version"]))
        linear = all(
            int(a["chapter_number"]) <= int(b["chapter_number"])
            for a, b in zip(ordered, ordered[1:])
        )
        later_threshold = chapter_no + 1 if mode == "after" else chapter_no
        out_of_order = any(
            int(c["chapter_number"]) >= later_threshold and int(c["state_version"]) < target_version
            for c in commits
        )

        if linear and not out_of_order:
            snap = _snapshot_at(conn, project_id, target_version)
            if snap is not None:
                return {
                    "project_id": project_id,
                    "chapter_no": chapter_no,
                    "mode": mode,
                    "state_version": target_version,
                    "state": snap,
                    "replayed": False,
                    "basis": "snapshot",
                    "commit_id": target["commit_id"],
                    "deltas_replayed": [],
                    "warnings": [],
                }

        # 乱序 / 目标快照缺失 ⇒ 从最早快照（genesis）按章号重放
        state, _base_version = _baseline_state(conn, project_id)
        replayed_deltas: list[str] = []
        warnings: list[str] = []
        for number in sorted(per_chapter):
            commit = per_chapter[number]
            payload, error = _delta_payload(conn, commit["delta_id"])
            if payload is None:
                warnings.append(f"chapter {number}: {error} (delta {commit['delta_id']})")
                continue
            state = apply_delta(state, payload)
            replayed_deltas.append(commit["delta_id"])
        state["state_version"] = target_version
        if warnings:
            warnings.append(
                "重放链存在缺口：返回状态可能不完整（见前一条 warning 指出的 delta）"
            )
        return {
            "project_id": project_id,
            "chapter_no": chapter_no,
            "mode": mode,
            "state_version": target_version,
            "state": state,
            "replayed": True,
            "basis": "replayed",
            "commit_id": target["commit_id"],
            "deltas_replayed": replayed_deltas,
            "warnings": warnings,
        }
    finally:
        conn.close()


__all__ = ["StateAtMode", "get_state_at_chapter", "latest_committed_chapter_no"]
