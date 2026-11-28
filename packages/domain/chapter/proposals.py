"""提案制修订（Wave 4 / A4，2026-11-25）。

三条不变量（吸收 dsh-forge + StoryForge）：

1. **旧版永不覆盖**：任何 AI 改稿 / 外部建议先落 ``draft_proposals``；应用时经
   :meth:`ChapterService.create_draft` **新建** ``version = current + 1``（旧稿一行不动，
   ``idx_drafts_chapter_version`` 唯一约束天然保证不会重号）。
2. **乐观哈希校验**：提案记下 ``base_draft_version`` + ``sha256(base 正文)``。
   应用时两者都对得上 → 快路径；对不上时 strict 模式抛 :class:`ProposalConflictError`
   （router 409，带差异摘要），three_way 模式做**段落级三路合并**：冲突段**保留
   作者当前稿**并返回冲突清单，绝不静默丢弃作者手改。
3. **权限边界**：模型 / 工作流只能 ``create_proposal``；``apply_proposal`` 是显式
   用户主权端点（router 层不暴露给 workflow 调用方）。

段落切分用空行（``\\n\\n``）；合并结果按段序重组，段内文字原样保留。
"""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Any

from packages.core.db import get_connection
from packages.core.ids import new_id, now_iso

from .service import ChapterError, ChapterService

MERGE_STRICT = "strict"
MERGE_THREE_WAY = "three_way"

STATUS_PENDING = "pending"
STATUS_APPLIED = "applied"
STATUS_REJECTED = "rejected"
STATUS_SUPERSEDED = "superseded"


class ProposalConflictError(Exception):
    """strict 模式下基线不再匹配（作者已手改）。router 映射 409。"""

    def __init__(self, detail: dict[str, Any]) -> None:
        super().__init__(f"draft propos al base conflict: {detail}")
        self.detail = detail


class ProposalNotFound(Exception):
    pass


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _paragraphs(text: str) -> list[str]:
    """按空行切段；整体为空 / 纯空白返回 ``[]``（不能返回 ``[""]``，否则 ``base_degraded`` 恒假）。"""
    if not text or not text.strip():
        return []
    return text.split("\n\n")


def merge_three_way(base: str, proposed: str, current: str) -> dict[str, Any]:
    """段落级三路合并。

    规则（按段下标对齐，base 仅作「谁改过」的参照）：

    * ``current == proposed`` → 该段无分歧；
    * ``current == base``（作者没改、提案改了）→ 采纳 proposed；
    * ``proposed == base``（提案没改、作者改了）→ 保留 current；
    * 其余（双方都改且不同）→ **保留 current** 并记入 ``conflicts``；
    * 提案比当前少的段 → 保留 current（不静默删作者的段）；
    * 提案比当前多的段 → 采纳（作者没有这段）。

    ``base`` 版本对应的旧稿找不到时（老库无历史）调用方传 ``base=None`` 语义的
    空串，本函数仍可用，但会在 ``base_degraded=True`` 时提示人工复核冲突清单。
    """
    base_p = _paragraphs(base)
    prop_p = _paragraphs(proposed)
    cur_p = _paragraphs(current)
    n = max(len(prop_p), len(cur_p))
    merged: list[str] = []
    conflicts: list[dict[str, Any]] = []
    for i in range(n):
        b = base_p[i] if i < len(base_p) else None
        p = prop_p[i] if i < len(prop_p) else None
        c = cur_p[i] if i < len(cur_p) else None
        if c is None:
            merged.append(p or "")
            continue
        if p is None:
            merged.append(c)
            continue
        if c == p:
            merged.append(c)
        elif b is not None and c == b:
            merged.append(p)
        elif b is not None and p == b:
            merged.append(c)
        else:
            merged.append(c)
            conflicts.append(
                {
                    "paragraph_index": i,
                    "resolution": "kept_current",
                    "current_excerpt": c[:120],
                    "proposed_excerpt": p[:120],
                }
            )
    return {
        "content": "\n\n".join(merged),
        "conflicts": conflicts,
        "base_degraded": not base_p,
    }


def _latest_draft(conn: sqlite3.Connection, chapter_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT draft_id, version, content FROM drafts "
        "WHERE chapter_id = ? ORDER BY version DESC LIMIT 1",
        (chapter_id,),
    ).fetchone()
    return dict(row) if row else None


def create_proposal(
    db_path: str,
    project_id: str,
    chapter_id: str,
    content: str,
    *,
    rationale: str | None = None,
    source: str = "manual",
    created_by: str = "user:local",
) -> dict[str, Any] | None:
    """落一条待审提案；章不存在 / 不属该项目 → ``None``。"""
    if not content:
        raise ValueError("proposed content must be non-empty")
    conn = get_connection(db_path)
    try:
        chapter = conn.execute(
            "SELECT chapter_id FROM chapters WHERE chapter_id = ? AND project_id = ?",
            (chapter_id, project_id),
        ).fetchone()
        if chapter is None:
            return None
        latest = _latest_draft(conn, chapter_id)
        base_version = int(latest["version"]) if latest else 0
        base_content = latest["content"] if latest else ""
        proposal_id = new_id("prp")
        now = now_iso()
        conn.execute(
            """
            INSERT INTO draft_proposals
                (proposal_id, project_id, chapter_id, base_draft_version,
                 base_content_hash, proposed_content, rationale, source,
                 status, created_by, applied_draft_version, applied_by,
                 applied_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, NULL, NULL, NULL, ?)
            """,
            (
                proposal_id,
                project_id,
                chapter_id,
                base_version,
                _sha256(base_content),
                content,
                rationale,
                source,
                created_by,
                now,
            ),
        )
        conn.commit()
        return get_proposal(db_path, proposal_id)
    finally:
        conn.close()


def get_proposal(db_path: str, proposal_id: str) -> dict[str, Any] | None:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM draft_proposals WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        return _row(row) if row else None
    finally:
        conn.close()


def _row(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    return out


def list_proposals(
    db_path: str, project_id: str, chapter_id: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        if status:
            rows = conn.execute(
                "SELECT * FROM draft_proposals WHERE project_id = ? AND chapter_id = ? "
                "AND status = ? ORDER BY created_at ASC",
                (project_id, chapter_id, status),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM draft_proposals WHERE project_id = ? AND chapter_id = ? "
                "ORDER BY created_at ASC",
                (project_id, chapter_id),
            ).fetchall()
        return [_row(r) for r in rows]
    finally:
        conn.close()


def apply_proposal(
    db_path: str,
    proposal_id: str,
    *,
    merge_strategy: str = MERGE_STRICT,
    applied_by: str = "user:local",
) -> dict[str, Any]:
    """应用提案：新建草稿版本（旧版永不覆盖）。

    * 快路径：当前最新稿的 version/hash 与提案基线一致 → 直接落 ``proposed_content``；
    * strict：基线不一致 → :class:`ProposalConflictError`（409，带当前/基线摘要）；
    * three_way：段落级合并，冲突段保留 current，冲突清单随响应返回。
    """
    if merge_strategy not in {MERGE_STRICT, MERGE_THREE_WAY}:
        raise ValueError(f"unknown merge_strategy: {merge_strategy!r}")
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM draft_proposals WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        if row is None:
            raise ProposalNotFound(proposal_id)
        if row["status"] != STATUS_PENDING:
            raise ValueError(f"proposal {proposal_id!r} is not pending (status={row['status']})")
        latest = _latest_draft(conn, row["chapter_id"])
        cur_version = int(latest["version"]) if latest else 0
        cur_content = latest["content"] if latest else ""
        base_version = int(row["base_draft_version"])
        version_matches = cur_version == base_version
        hash_matches = _sha256(cur_content) == row["base_content_hash"]

        if not (version_matches and hash_matches):
            if merge_strategy == MERGE_STRICT:
                raise ProposalConflictError(
                    {
                        "proposal_id": proposal_id,
                        "expected_version": base_version,
                        "actual_version": cur_version,
                        "expected_hash": row["base_content_hash"],
                        "actual_hash": _sha256(cur_content),
                        "hint": "作者已手改当前稿；确认后用 merge_strategy='three_way' 显式合并",
                    }
                )

        merge_meta: dict[str, Any] = {"conflicts": [], "base_degraded": False}
        if version_matches and hash_matches:
            final_content = row["proposed_content"]
        else:
            base_row = conn.execute(
                "SELECT content FROM drafts WHERE chapter_id = ? AND version = ?",
                (row["chapter_id"], base_version),
            ).fetchone()
            base_content = base_row["content"] if base_row else ""
            merged = merge_three_way(base_content, row["proposed_content"], cur_content)
            final_content = merged["content"]
            merge_meta = {
                "conflicts": merged["conflicts"],
                "base_degraded": merged["base_degraded"],
            }

        # 新草稿经 ChapterService.create_draft：版本号自增、REVIEWED→DRAFTED 原子降级、
        # 状态机守卫全部复用（不在本模块重写一套）。
        try:
            draft = ChapterService(db_path).create_draft(
                row["chapter_id"],
                final_content,
                created_by="user:apply_proposal",
            )
        except ChapterError as exc:
            # 2026-11-25 对抗审查自捕：章状态不允许追加草稿（COMMITTED / RELEASED /
            # PLANNED）时 create_draft 抛 ChapterError 系（**不是** ValueError）——
            # 不接住会漏成 500。语义上是「当前状态与操作冲突」⇒ 409 可判冲突。
            raise ProposalConflictError(
                {
                    "code": "chapter_status_not_allowed",
                    "proposal_id": proposal_id,
                    "chapter_id": row["chapter_id"],
                    "hint": f"当前章状态不允许应用提案：{exc}",
                }
            ) from exc
        if draft is None:
            raise ProposalNotFound(f"chapter of proposal {proposal_id!r} vanished")

        now = now_iso()
        conn.execute(
            """
            UPDATE draft_proposals
            SET status = 'applied', applied_draft_version = ?, applied_by = ?, applied_at = ?
            WHERE proposal_id = ?
            """,
            (draft["version"], applied_by, now, proposal_id),
        )
        # 同章其它 pending 提案标 superseded（「旧版永不覆盖」的提案侧对应：
        # 新草稿已产生，旧提案基线再也对不上，留着 pending 只会误导）。
        conn.execute(
            "UPDATE draft_proposals SET status = 'superseded' "
            "WHERE chapter_id = ? AND status = 'pending' AND proposal_id <> ?",
            (row["chapter_id"], proposal_id),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "proposal_id": proposal_id,
        "status": STATUS_APPLIED,
        "draft_id": draft["draft_id"],
        "draft_version": draft["version"],
        "applied_by": applied_by,
        "merge": merge_meta,
    }


def reject_proposal(db_path: str, proposal_id: str, *, rejected_by: str = "user:local") -> dict[str, Any]:
    """驳回一条 **pending** 提案（原子守卫，零迁移）。

    非 pending（applied / rejected / superseded）→ ``ProposalConflictError``，
    且**不再改写** ``applied_by / applied_at``（那两列只属于「应用」审计语义）。
    ``rejected_by`` 形参保留兼容既有调用方，但零迁移方案下不落独立列。
    """
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT status FROM draft_proposals WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        if row is None:
            raise ProposalNotFound(proposal_id)
        if row["status"] != STATUS_PENDING:
            raise ProposalConflictError(
                {
                    "code": "proposal_not_pending",
                    "proposal_id": proposal_id,
                    "status": row["status"],
                    "hint": "只能驳回 pending 状态的提案",
                }
            )
        cur = conn.execute(
            "UPDATE draft_proposals SET status = 'rejected' "
            "WHERE proposal_id = ? AND status = 'pending'",
            (proposal_id,),
        )
        if cur.rowcount == 0:
            raise ProposalConflictError(
                {
                    "code": "proposal_not_pending",
                    "proposal_id": proposal_id,
                    "hint": "提案状态已被并发修改",
                }
            )
        conn.commit()
    finally:
        conn.close()
    return get_proposal(db_path, proposal_id) or {}


__all__ = [
    "MERGE_STRICT",
    "MERGE_THREE_WAY",
    "ProposalConflictError",
    "ProposalNotFound",
    "apply_proposal",
    "create_proposal",
    "get_proposal",
    "list_proposals",
    "merge_three_way",
    "reject_proposal",
]
