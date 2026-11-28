"""A4（2026-11-25 · 竞品对标 Wave 4）：提案制修订。

方案 §6.2 验收：

1. 提案生成后作者手改正文 ⇒ 默认 ``apply`` 抛 :class:`ProposalConflictError`（409）；
2. 显式 ``three_way`` 合并不同段落修改 ⇒ 两者均保留并产生新 draft 版本，旧版本仍在；
3. 同一段落冲突 ⇒ 保留当前稿、返回冲突清单、留痕 ``applied_draft_version`` 与 ``applied_by``。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from packages.core.config import Settings
from packages.core.db import apply_migrations, get_connection
from packages.core.ids import new_id, now_iso
from packages.domain.chapter.proposals import (
    ProposalConflictError,
    ProposalNotFound,
    apply_proposal,
    create_proposal,
    get_proposal,
    merge_three_way,
    reject_proposal,
)
from packages.domain.chapter.service import ChapterService
from packages.domain.project.models import ProjectCreate
from packages.domain.project.service import ProjectService


def _db(tmp_path: Path) -> str:
    settings = Settings(data_dir=tmp_path, log_level="WARNING")
    apply_migrations(settings.db_path)
    return settings.db_path


def _chapter(db_path: str, project_id: str, number: int = 1) -> str:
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


def _setup(tmp_path: Path):
    db_path = _db(tmp_path)
    project_id = ProjectService(db_path).create(ProjectCreate(name="提案项目"))["project_id"]
    chapter_id = _chapter(db_path, project_id)
    svc = ChapterService(db_path)
    draft = svc.create_draft(chapter_id, "第一段原文。\n\n第二段原文。", created_by="human")
    assert draft and draft["version"] == 1
    return db_path, project_id, chapter_id, svc


def _versions(db_path: str, chapter_id: str) -> list[tuple[int, str]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT version, content FROM drafts WHERE chapter_id = ? ORDER BY version ASC",
            (chapter_id,),
        ).fetchall()
        return [(int(r["version"]), r["content"]) for r in rows]
    finally:
        conn.close()


def test_fast_path_creates_new_version_and_keeps_old(tmp_path: Path):
    db_path, project_id, chapter_id, _svc = _setup(tmp_path)
    proposal = create_proposal(
        db_path,
        project_id,
        chapter_id,
        "第一段润色后。\n\n第二段原文。",
        rationale="润色",
        source="agent:polisher:v1",
    )
    assert proposal["base_draft_version"] == 1

    result = apply_proposal(db_path, proposal["proposal_id"], applied_by="user:local:author")
    assert result["draft_version"] == 2
    assert result["merge"]["conflicts"] == []
    versions = _versions(db_path, chapter_id)
    assert [v for v, _ in versions] == [1, 2]
    assert versions[0][1] == "第一段原文。\n\n第二段原文。"  # 旧版逐字保留
    assert versions[1][1] == "第一段润色后。\n\n第二段原文。"

    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT status, applied_draft_version, applied_by FROM draft_proposals "
            "WHERE proposal_id = ?",
            (proposal["proposal_id"],),
        ).fetchone()
        assert row["status"] == "applied"
        assert row["applied_draft_version"] == 2
        assert row["applied_by"] == "user:local:author"
    finally:
        conn.close()


def test_author_edited_draft_blocks_strict_apply(tmp_path: Path):
    db_path, project_id, chapter_id, svc = _setup(tmp_path)
    proposal = create_proposal(
        db_path, project_id, chapter_id, "提案内容。\n\n第二段。", source="agent:polisher:v1"
    )
    svc.create_draft(chapter_id, "作者手改第一段。\n\n第二段原文。", created_by="human")

    with pytest.raises(ProposalConflictError) as excinfo:
        apply_proposal(db_path, proposal["proposal_id"])
    detail = excinfo.value.detail
    assert detail["expected_version"] == 1
    assert detail["actual_version"] == 2
    assert detail["expected_hash"] != detail["actual_hash"]
    assert [v for v, _ in _versions(db_path, chapter_id)] == [1, 2]  # 未产生新版本


def test_three_way_merges_distinct_paragraphs(tmp_path: Path):
    db_path, project_id, chapter_id, svc = _setup(tmp_path)
    proposal = create_proposal(
        db_path,
        project_id,
        chapter_id,
        "提案改的第一段。\n\n第二段原文。",
        source="agent:polisher:v1",
    )
    svc.create_draft(chapter_id, "第一段原文。\n\n作者改的第二段。", created_by="human")

    result = apply_proposal(
        db_path, proposal["proposal_id"], merge_strategy="three_way", applied_by="user:local:author"
    )
    assert result["draft_version"] == 3
    assert result["merge"]["conflicts"] == []
    merged = _versions(db_path, chapter_id)[-1][1]
    assert merged == "提案改的第一段。\n\n作者改的第二段。"
    assert len(_versions(db_path, chapter_id)) == 3


def test_three_way_conflict_keeps_current_and_reports():
    merged = merge_three_way(
        "共同基线。",
        "提案版第一段。",
        "作者版第一段。",
    )
    assert merged["content"] == "作者版第一段。"
    assert merged["conflicts"][0]["resolution"] == "kept_current"
    assert merged["conflicts"][0]["paragraph_index"] == 0
    assert merged["base_degraded"] is False


def test_three_way_conflict_apply_records_flag(tmp_path: Path):
    db_path, project_id, chapter_id, svc = _setup(tmp_path)
    proposal = create_proposal(
        db_path, project_id, chapter_id, "提案版第一段。\n\n第二段原文。", source="agent:polisher:v1"
    )
    svc.create_draft(chapter_id, "作者版第一段。\n\n第二段原文。", created_by="human")

    result = apply_proposal(
        db_path, proposal["proposal_id"], merge_strategy="three_way", applied_by="user:local:author"
    )
    assert result["merge"]["conflicts"], "conflicting paragraph must be reported"
    assert result["merge"]["conflicts"][0]["resolution"] == "kept_current"
    merged = _versions(db_path, chapter_id)[-1][1]
    assert merged.split("\n\n")[0] == "作者版第一段。"  # 冲突段保留作者当前稿


# ---------------------------------------------------------------------------
# F5（2026-11-28）：空 base 必须标记 base_degraded，且不得拼出前导空行
# ---------------------------------------------------------------------------


def test_three_way_empty_base_reports_degraded_without_leading_blank() -> None:
    merged = merge_three_way("", "新稿一\n\n新稿二", "旧稿")
    assert merged["base_degraded"] is True
    assert merged["content"].split("\n\n")[0] == "旧稿"
    assert not merged["content"].startswith("\n\n")
    assert merged["conflicts"], "无 base 时首段差异必须进冲突清单"


def test_three_way_whitespace_base_reports_degraded() -> None:
    merged = merge_three_way("  \n", "新稿", "旧稿")
    assert merged["base_degraded"] is True


def test_three_way_nonempty_base_is_not_degraded() -> None:
    merged = merge_three_way("基线", "提案", "提案")
    assert merged["base_degraded"] is False


def test_three_way_empty_current_and_base_no_leading_blank() -> None:
    merged = merge_three_way("", "第一段\n\n第二段", "")
    assert merged["content"] == "第一段\n\n第二段"
    assert merged["base_degraded"] is True


# ---------------------------------------------------------------------------
# F6（2026-11-28）：reject 只允许 pending，且不污染 applied_* 审计列
# ---------------------------------------------------------------------------


def test_reject_pending_proposal_sets_status_without_applied_audit(tmp_path: Path) -> None:
    db_path, project_id, chapter_id, _svc = _setup(tmp_path)
    proposal = create_proposal(db_path, project_id, chapter_id, "提案内容。", source="agent:polisher:v1")

    rejected = reject_proposal(db_path, proposal["proposal_id"], rejected_by="user:local")
    assert rejected["status"] == "rejected"
    assert rejected["applied_by"] is None
    assert rejected["applied_at"] is None
    assert rejected["applied_draft_version"] is None


def test_reject_applied_proposal_is_conflict_and_audit_unchanged(tmp_path: Path) -> None:
    db_path, project_id, chapter_id, _svc = _setup(tmp_path)
    proposal = create_proposal(
        db_path, project_id, chapter_id, "提案版第一段。\n\n第二段原文。", source="agent:polisher:v1"
    )
    apply_proposal(db_path, proposal["proposal_id"], applied_by="user:local:author")
    before = get_proposal(db_path, proposal["proposal_id"])
    assert before is not None and before["status"] == "applied"

    with pytest.raises(ProposalConflictError) as err:
        reject_proposal(db_path, proposal["proposal_id"])
    assert err.value.detail["code"] == "proposal_not_pending"
    assert err.value.detail["status"] == "applied"

    after = get_proposal(db_path, proposal["proposal_id"])
    assert after is not None
    assert after["status"] == "applied"
    assert after["applied_by"] == before["applied_by"]
    assert after["applied_at"] == before["applied_at"]
    assert after["applied_draft_version"] == before["applied_draft_version"]


def test_reject_rejected_proposal_is_conflict(tmp_path: Path) -> None:
    db_path, project_id, chapter_id, _svc = _setup(tmp_path)
    proposal = create_proposal(db_path, project_id, chapter_id, "提案内容。", source="agent:polisher:v1")
    reject_proposal(db_path, proposal["proposal_id"])

    with pytest.raises(ProposalConflictError):
        reject_proposal(db_path, proposal["proposal_id"])


def test_reject_missing_proposal_raises_not_found(tmp_path: Path) -> None:
    db_path, _project_id, _chapter_id, _svc = _setup(tmp_path)
    with pytest.raises(ProposalNotFound):
        reject_proposal(db_path, "pro_missing")
