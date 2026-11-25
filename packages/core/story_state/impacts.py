"""改动影响面台账（2026-11-25 · 竞品对标 Wave 3 · A3）。

两个职责：

1. **写入**：``record_commit_impacts`` 在 ``commit_delta`` 的同一事务内，从 delta
   的 7 个 change 数组确定性提取「本 commit 触碰了哪个实体、做了什么、指纹是什么」。
   零 LLM、零额外查询（章号由调用方查一次传入）。
2. **查询**：``query_downstream_impacts`` 给定章，回答「哪些后章会被这章的改动波及」——
   * ``direct``：后章 commit 触碰了与本章相同的实体（或 plan_json 显式引用了这些 id）；
   * ``transitive``：由 direct 章新写出的实体继续传导（BFS，深度上限 3，防全书爆炸）；
   * ``undetermined``：后章已提交但**没有 impacts 记录**（老章）⇒ 判不出来，显式登记。

⚠️ 本模块**只读**：查询不写库、不自动重写任何后章。应用层把清单展示给作者，
改不改由人决定。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import deque
from typing import Any

from packages.core.db import get_connection
from packages.core.ids import new_id

#: 影响面 BFS 深度上限（direct 之外的传递层数）。
MAX_TRANSITIVE_DEPTH = 3

_OP_ACTION = {
    "add": "create",
    "create": "create",
    "update": "write",
    "write": "write",
    "remove": "delete",
    "delete": "delete",
    "resolve": "resolve",
}


def _fingerprint(change: dict[str, Any]) -> str:
    payload = json.dumps(change, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _action(op: Any) -> str:
    return _OP_ACTION.get(str(op or "update"), "write")


def extract_impacts(delta: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """从 delta 的 7 个数组提取 ``(entity_kind, entity_id, action, fingerprint)``。

    同一实体在同一个 delta 里出现多次 ⇒ **后写覆盖先写**（同一 commit 内的最终形态
    才是有意义的指纹）。events 不在这 7 类里（方案口径），不入台账。
    """
    merged: dict[tuple[str, str], tuple[str, str, str, str]] = {}

    def _put(kind: str, entity_id: Any, op: Any, change: dict[str, Any]) -> None:
        eid = str(entity_id) if entity_id else ""
        if not eid:
            return
        merged[(kind, eid)] = (kind, eid, _action(op), _fingerprint(change))

    for ch in delta.get("character_changes") or []:
        if isinstance(ch, dict):
            _put(
                "character",
                ch.get("character_id") or ch.get("target_id"),
                ch.get("op"),
                ch,
            )

    for w in delta.get("world_changes") or []:
        if isinstance(w, dict):
            kind = str(w.get("kind") or w.get("entity_kind") or "world_rule")
            if kind not in {"location", "faction", "world_rule"}:
                kind = "world_rule"
            _put(kind, w.get("target_id") or w.get("world_id") or w.get("location_id"), w.get("op"), w)

    for r in delta.get("relationship_changes") or []:
        if isinstance(r, dict):
            rid = r.get("relationship_id") or (
                f"{r.get('from_character_id') or ''}->{r.get('to_character_id') or ''}"
                f":{r.get('relation_type') or ''}"
            )
            _put("relationship", rid, r.get("op"), r)

    for h in delta.get("new_hooks") or []:
        if isinstance(h, dict):
            _put("hook", h.get("hook_id") or h.get("target_id"), h.get("op") or "add", h)

    for h in delta.get("resolved_hooks") or []:
        if isinstance(h, dict):
            _put("hook", h.get("hook_id") or h.get("target_id"), "resolve", h)
        elif isinstance(h, str):
            _put("hook", h, "resolve", {"hook_id": h})

    for d in delta.get("debt_changes") or []:
        if isinstance(d, dict):
            _put("debt", d.get("debt_id") or d.get("target_id"), d.get("op"), d)

    return list(merged.values())


def record_commit_impacts(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    commit_id: str,
    chapter_id: str,
    chapter_number: int,
    delta: dict[str, Any],
    created_at: str,
) -> int:
    """在 **commit 的同一事务** 内写入本 commit 的影响面行；返回写入条数。"""
    rows = extract_impacts(delta)
    for kind, entity_id, action, fingerprint in rows:
        conn.execute(
            """
            INSERT INTO commit_impacts
                (impact_id, project_id, commit_id, chapter_id, chapter_number,
                 entity_kind, entity_id, action, fingerprint, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id("imp"),
                project_id,
                commit_id,
                chapter_id,
                int(chapter_number),
                kind,
                entity_id,
                action,
                fingerprint,
                created_at,
            ),
        )
    return len(rows)


def delete_commit_impacts(conn: sqlite3.Connection, commit_id: str) -> int:
    """删除某 commit 的 impacts（回滚派生面清理）；返回删除行数。"""
    cur = conn.execute("DELETE FROM commit_impacts WHERE commit_id = ?", (commit_id,))
    return int(cur.rowcount or 0)


def _committed_later_chapters(
    conn: sqlite3.Connection, project_id: str, after_number: int
) -> list[dict[str, Any]]:
    """``number > after_number`` 且已提交（**main 分支**未回滚 commit）的章。

    ⚠️ 必须限定 main：非 main 分支的 commit 尚未 promote，不构成 main 事实；
    把它们当成「已提交」会伪造出一条没有 impacts 记录的老章（undetermined 误报）。
    """
    rows = conn.execute(
        """
        SELECT DISTINCT c.chapter_id, c.number, c.plan_json
        FROM chapters c
        JOIN commits cm ON cm.chapter_id = c.chapter_id
        JOIN branches b ON b.branch_id = cm.branch_id AND b.name = 'main'
        WHERE c.project_id = ?
          AND c.number > ?
          AND cm.rollback_of IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM commits r
              WHERE r.project_id = cm.project_id AND r.rollback_of = cm.commit_id
          )
        ORDER BY c.number ASC
        """,
        (project_id, after_number),
    ).fetchall()
    return [dict(r) for r in rows]


def _chapter_impacts(
    conn: sqlite3.Connection, project_id: str, chapter_ids: set[str]
) -> dict[str, list[dict[str, Any]]]:
    if not chapter_ids:
        return {}
    placeholders = ",".join("?" for _ in chapter_ids)
    rows = conn.execute(
        f"""
        SELECT ci.chapter_id, ci.entity_kind, ci.entity_id, ci.action
        FROM commit_impacts ci
        JOIN commits cm ON cm.commit_id = ci.commit_id
        JOIN branches b ON b.branch_id = cm.branch_id AND b.name = 'main'
        WHERE ci.project_id = ? AND ci.chapter_id IN ({placeholders})
        """,
        (project_id, *chapter_ids),
    ).fetchall()
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r["chapter_id"], []).append(dict(r))
    return out


def query_downstream_impacts(
    db_path: str, project_id: str, chapter_id: str
) -> dict[str, Any] | None:
    """返回该章的 downstream 影响清单；章不存在返回 ``None``。"""
    conn = get_connection(db_path)
    try:
        own_chapter = conn.execute(
            "SELECT chapter_id, number FROM chapters WHERE chapter_id = ? AND project_id = ?",
            (chapter_id, project_id),
        ).fetchone()
        if own_chapter is None:
            return None
        number = int(own_chapter["number"])

        own_rows = conn.execute(
            """
            SELECT ci.entity_kind, ci.entity_id
            FROM commit_impacts ci
            JOIN commits cm ON cm.commit_id = ci.commit_id
            JOIN branches b ON b.branch_id = cm.branch_id AND b.name = 'main'
            WHERE ci.project_id = ? AND ci.chapter_id = ?
            """,
            (project_id, chapter_id),
        ).fetchall()
        own_entities = {(r["entity_kind"], r["entity_id"]) for r in own_rows}
        if not own_entities:
            # 2026-11-25 对抗审查自捕：本章 commit **没写任何实体**（纯过渡章 /
            # delta 只含 events）⇒ 不可能有影响面。若不早退，下面的
            # `elif not chapter_impacts` 会把每个「老章无指纹」都标成 undetermined
            # ⇒ 作者在无变更的章上看一堆「无法判定」噪声。⇒ 直接空三组。
            return {
                "project_id": project_id,
                "chapter_id": chapter_id,
                "chapter_number": number,
                "own_entities": [],
                "direct": [],
                "transitive": [],
                "undetermined": [],
            }

        later = _committed_later_chapters(conn, project_id, number)
        later_ids = {r["chapter_id"] for r in later}
        impacts = _chapter_impacts(conn, project_id, later_ids)

        direct: list[dict[str, Any]] = []
        undetermined: list[dict[str, Any]] = []
        # frontier = 由 direct 章「写出来」的实体，附带该章号（BFS 只向后传导）
        frontier: list[tuple[set[tuple[str, str]], int]] = []
        direct_numbers: dict[str, int] = {}

        for row in later:
            cid = row["chapter_id"]
            cnum = int(row["number"])
            chapter_impacts = impacts.get(cid, [])
            plan_text = row.get("plan_json") or ""
            matched = [
                f"{it['entity_kind']}:{it['entity_id']}"
                for it in chapter_impacts
                if (it["entity_kind"], it["entity_id"]) in own_entities
            ]
            if own_entities:
                matched.extend(
                    f"{kind}:{eid}"
                    for kind, eid in own_entities
                    if isinstance(plan_text, str) and eid and eid in plan_text
                    and f"{kind}:{eid}" not in matched
                )
            if matched:
                direct.append(
                    {
                        "chapter_id": cid,
                        "chapter_number": cnum,
                        "matched_entities": sorted(set(matched)),
                    }
                )
                direct_numbers[cid] = cnum
                written = {
                    (it["entity_kind"], it["entity_id"])
                    for it in chapter_impacts
                    if it["action"] in {"create", "write"}
                }
                frontier.append((written, cnum))
            elif not chapter_impacts:
                undetermined.append(
                    {
                        "chapter_id": cid,
                        "chapter_number": cnum,
                        "reason": "no_impact_fingerprint",
                    }
                )

        # ---- 传递影响（BFS，深度上限 MAX_TRANSITIVE_DEPTH）
        # 只沿「比源头章更后」的方向传导：queue 元素带 since_number，早于它的章不参与
        # （否则 direct 之前的章会被误算成「被传导」，方向反了）。
        transitive: list[dict[str, Any]] = []
        visited: set[str] = set(direct_numbers)
        queue: deque = deque(
            [(entities, 1, since) for entities, since in frontier]
        )
        while queue:
            entities, depth, since_number = queue.popleft()
            if depth > MAX_TRANSITIVE_DEPTH or not entities:
                continue
            for row in later:
                cid = row["chapter_id"]
                if cid in visited or int(row["number"]) <= since_number:
                    continue
                chapter_impacts = impacts.get(cid, [])
                if not chapter_impacts:
                    continue
                matched = [
                    f"{it['entity_kind']}:{it['entity_id']}"
                    for it in chapter_impacts
                    if (it["entity_kind"], it["entity_id"]) in entities
                ]
                if not matched:
                    continue
                visited.add(cid)
                transitive.append(
                    {
                        "chapter_id": cid,
                        "chapter_number": int(row["number"]),
                        "depth": depth,
                        "matched_entities": sorted(set(matched)),
                    }
                )
                queue.append(
                    (
                        {
                            (it["entity_kind"], it["entity_id"])
                            for it in chapter_impacts
                            if it["action"] in {"create", "write"}
                        },
                        depth + 1,
                        int(row["number"]),
                    )
                )

        return {
            "project_id": project_id,
            "chapter_id": chapter_id,
            "chapter_number": number,
            "own_entities": sorted(f"{k}:{i}" for k, i in own_entities),
            "direct": sorted(direct, key=lambda x: x["chapter_number"]),
            "transitive": sorted(transitive, key=lambda x: x["chapter_number"]),
            "undetermined": sorted(undetermined, key=lambda x: x["chapter_number"]),
        }
    finally:
        conn.close()


__all__ = [
    "MAX_TRANSITIVE_DEPTH",
    "delete_commit_impacts",
    "extract_impacts",
    "query_downstream_impacts",
    "record_commit_impacts",
]
