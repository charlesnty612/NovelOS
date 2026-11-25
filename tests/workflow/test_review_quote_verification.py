"""S1 审校引证验真接入测试（2026-11-25）。

直接驱动 ``_critic_review_node`` / ``_deep_review_node``（真实临时库 + patch
``run_agent``，零真实 LLM 调用），验证：

1. 真引证 → ``exact`` + ``verified=True``；
2. 引号 / 空白差异 → ``normalized`` + ``verified=True``；
3. 长句改一字 → ``fuzzy`` + ``verified=True``；
4. 编造引证 → 保留在报告、``quote_verified=False``、severity 降级、gate 封顶 confirm；
5. deep_review 的 ``[beat N 缺失]`` 空 quote 语义不变（保留并计入 missing_beat）。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from packages.core.db import apply_migrations, get_connection
from packages.core.ids import new_id, now_iso
from packages.workflows.chapter_review.pipeline import (
    _basic_checks_node,
    _critic_review_node,
    _deep_review_node,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "database" / "migrations"

_DRAFT = (
    "夜风把窗纸吹得猎猎作响。他说：“走吧。”然后转身，没再回头。"
    "他握着刀的手却没有一丝颤抖。远处的更鼓敲过三下。"
)


def _fresh_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test.db"
    apply_migrations(db_path, MIGRATIONS_DIR)
    return db_path


def _insert_project(db_path: Path) -> str:
    pid = new_id("prj")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, status, "
            "created_at, updated_at) VALUES (?, ?, NULL, NULL, NULL, 'ACTIVE', ?, ?)",
            (pid, "项目", now, now),
        )
        conn.commit()
    finally:
        conn.close()
    return pid


def _insert_chapter(db_path: Path, project_id: str) -> str:
    cid = new_id("ch")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO chapters (chapter_id, project_id, number, title, plan_json, status, "
            "visibility, who_knows, created_at, updated_at) VALUES "
            "(?, ?, 1, '', '{}', 'DRAFTED', 'VISIBLE', NULL, ?, ?)",
            (cid, project_id, now, now),
        )
        conn.execute(
            "INSERT INTO drafts (draft_id, chapter_id, version, content, created_by, "
            "prompt_version, model_id, created_at) VALUES "
            "(?, ?, 1, ?, 'test:writer:v1', NULL, NULL, ?)",
            (new_id("drf"), cid, _DRAFT, now),
        )
        conn.commit()
    finally:
        conn.close()
    return cid


def _review_ctx(db_path: Path, chapter_id: str) -> dict:
    ctx = {
        "db_path": db_path,
        "chapter_id": chapter_id,
        "target_word_count": 2000,
        "critic_mode": "always",
        "run_id": new_id("run"),
        "_current_node_run_id": new_id("nr"),
    }
    ctx.update(_basic_checks_node(ctx))
    return ctx


def _critic_output(issue: dict) -> dict:
    return {
        "schema_version": "critic-report.v1",
        "prompt_version": "critic:v1",
        "chapter_id": "ch_x",
        "overall_comment": "整体尚可。",
        "strengths": [],
        "issues": [issue],
    }


def _deep_output(issue: dict) -> dict:
    return {
        "schema_version": "deep-review.v1",
        "prompt_version": "deep_reviewer:v1",
        "chapter_id": "ch_x",
        "overall_comment": "深层检查。",
        "issues": [issue],
    }


def test_critic_exact_quote_verified(tmp_path: Path) -> None:
    db_path = _fresh_db(tmp_path)
    cid = _insert_chapter(db_path, _insert_project(db_path))
    ctx = _review_ctx(db_path, cid)

    quote = "他握着刀的手却没有一丝颤抖"
    out = _critic_output(
        {"category": "style", "severity": "warning", "quote": quote, "suggestion": "改写比喻"}
    )
    with patch("packages.workflows.chapter_review.pipeline.run_agent", return_value=out):
        result = _critic_review_node(ctx)

    report = result["critic_report"]
    issue = report["issues"][0]
    assert issue["quote_verified"] is True
    assert issue["quote_match_mode"] == "exact"
    assert issue["severity"] == "warning"  # 验真通过 → 不降级
    assert report["quote_verification"]["verified"] == 1


def test_critic_normalized_quote_verified(tmp_path: Path) -> None:
    """中文引号 / 空格差异不算幻觉：规范化命中后保持原 severity。"""
    db_path = _fresh_db(tmp_path)
    cid = _insert_chapter(db_path, _insert_project(db_path))
    ctx = _review_ctx(db_path, cid)

    quote = '他说:"走吧。" 然后转身，没再回头。'
    out = _critic_output(
        {"category": "style", "severity": "warning", "quote": quote, "suggestion": "对话拖沓"}
    )
    with patch("packages.workflows.chapter_review.pipeline.run_agent", return_value=out):
        result = _critic_review_node(ctx)

    issue = result["critic_report"]["issues"][0]
    assert issue["quote_verified"] is True
    assert issue["quote_match_mode"] == "normalized"
    assert issue["severity"] == "warning"


def test_critic_fuzzy_quote_verified(tmp_path: Path) -> None:
    db_path = _fresh_db(tmp_path)
    cid = _insert_chapter(db_path, _insert_project(db_path))
    ctx = _review_ctx(db_path, cid)

    quote = "他握着刀的手却没有半点颤抖"  # 原句「一丝」被改一字
    out = _critic_output(
        {"category": "style", "severity": "warning", "quote": quote, "suggestion": "比喻陈旧"}
    )
    with patch("packages.workflows.chapter_review.pipeline.run_agent", return_value=out):
        result = _critic_review_node(ctx)

    issue = result["critic_report"]["issues"][0]
    assert issue["quote_verified"] is True
    assert issue["quote_match_mode"] == "fuzzy"


def test_critic_fabricated_quote_kept_but_downgraded(tmp_path: Path) -> None:
    """编造引证不再静默丢弃：保留、降 info、gate 封顶 confirm、统计可见。"""
    db_path = _fresh_db(tmp_path)
    cid = _insert_chapter(db_path, _insert_project(db_path))
    ctx = _review_ctx(db_path, cid)

    out = _critic_output(
        {
            "category": "plot",
            "severity": "error",
            "quote": "他大笑三声，拔剑斩断了整座山门。",
            "suggestion": "补一场冲突",
        }
    )
    with patch("packages.workflows.chapter_review.pipeline.run_agent", return_value=out):
        result = _critic_review_node(ctx)

    report = result["critic_report"]
    assert len(report["issues"]) == 1
    issue = report["issues"][0]
    assert issue["quote_verified"] is False
    assert issue["quote_match_mode"] == "unmatched"
    assert issue["severity"] == "info"
    assert issue["severity_before_verification"] == "error"
    assert issue["gate"] == "confirm"
    assert report["quote_verification"]["unverified"] == 1


def test_deep_review_missing_beat_empty_quote_kept(tmp_path: Path) -> None:
    """``[beat N 缺失]`` 是「缺失型」条目：空 quote 合法，语义不变。"""
    db_path = _fresh_db(tmp_path)
    cid = _insert_chapter(db_path, _insert_project(db_path))
    ctx = _review_ctx(db_path, cid)
    ctx["deep_review"] = True

    out = _deep_output(
        {
            "category": "plot",
            "layer": "beat",
            "severity": "warning",
            "quote": "",
            "suggestion": "[beat 2 缺失] 缺少冲突升级，主角一路顺遂。",
        }
    )
    with patch("packages.workflows.chapter_review.pipeline.run_agent", return_value=out):
        result = _deep_review_node(ctx)

    report = result["deep_review_report"]
    assert len(report["issues"]) == 1
    issue = report["issues"][0]
    assert issue["layer"] == "beat"
    assert "quote_verified" not in issue  # 缺失型不参与验真标注
    assert report["quote_verification"]["missing_beat"] == 1
    assert report["quote_verification"]["total"] == 1
