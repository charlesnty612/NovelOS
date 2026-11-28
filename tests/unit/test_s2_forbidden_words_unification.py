"""F3（2026-11-28 全仓审查修复）：S2 禁词单点闭环。

四项断言（均打在 payload 真实值上）：

1. writer（full / paged）的 ``style_constraints.forbidden_words`` = 默认 ∪ 题材包；
2. director_planner / collect_planner_context 同源；
3. 未绑定题材包时等于默认集合（反例防「一律加词」）；
4. `chapter_review.pipeline` 的死常量已删除（全仓唯一入口）。
"""

from __future__ import annotations

from pathlib import Path

from packages.core.config import Settings
from packages.core.context_engine.builders import _cache_reset, build_writer_input
from packages.core.context_engine.forbidden_words import (
    DEFAULT_FORBIDDEN_WORDS,
    load_forbidden_words_for_chapter,
)
from packages.core.db import apply_migrations, get_connection
from packages.core.genre import GenrePackCreate, GenrePackService
from packages.core.ids import new_id, now_iso
from packages.domain.project.models import ProjectCreate
from packages.domain.project.service import ProjectService
from packages.workflows.chapter_plan.planner_input import (
    build_director_planner_input,
    collect_planner_context,
)

_PACK_WORD = "命运的齿轮"

_PACK_PAYLOAD: dict = {
    "schema_version": "genre-pack.v1.0.0",
    "style_constraints": {
        "sentence_style": "短句为主",
        "forbidden_words": [_PACK_WORD],
    },
    "pacing": {"chapter_words": {"min": 2000, "target": 2500, "max": 3000}},
}


def _db(tmp_path: Path) -> str:
    settings = Settings(data_dir=tmp_path, log_level="WARNING")
    apply_migrations(settings.db_path)
    return settings.db_path


def _project(db_path: str) -> str:
    return ProjectService(db_path).create(ProjectCreate(name="禁词单点项目"))["project_id"]


def _chapter(db_path: str, project_id: str, number: int = 1) -> str:
    chapter_id = new_id("ch")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO chapters (chapter_id, project_id, number, title, plan_json, "
            "status, visibility, who_knows, created_at, updated_at) "
            "VALUES (?, ?, ?, 'C', '{\"chapter_goal\": \"x\"}', 'PLANNED', 'VISIBLE', "
            "NULL, ?, ?)",
            (chapter_id, project_id, number, now, now),
        )
        conn.commit()
    finally:
        conn.close()
    return chapter_id


def _bind_pack(db_path: str, project_id: str) -> None:
    GenrePackService(db_path).create(
        GenrePackCreate(
            name="禁词题材", genre_tag="测试", payload=_PACK_PAYLOAD, pack_id="gp_s2"
        )
    )
    GenrePackService(db_path).bind(project_id, "gp_s2")
    _cache_reset()


def _writer_words(db_path: str, chapter_id: str, **kwargs) -> list[str]:
    payload = build_writer_input(db_path, chapter_id, {"purpose": "开场", "scenes": []}, **kwargs)
    return payload["style_constraints"]["forbidden_words"]


def test_writer_full_and_paged_carry_pack_forbidden_words(tmp_path: Path) -> None:
    db_path = _db(tmp_path)
    project_id = _project(db_path)
    chapter_id = _chapter(db_path, project_id)
    _bind_pack(db_path, project_id)

    expected = list(DEFAULT_FORBIDDEN_WORDS) + [_PACK_WORD]
    assert _writer_words(db_path, chapter_id) == expected
    assert _writer_words(db_path, chapter_id, context_mode="paged") == expected


def test_planner_and_loader_carry_pack_forbidden_words(tmp_path: Path) -> None:
    db_path = _db(tmp_path)
    project_id = _project(db_path)
    chapter_id = _chapter(db_path, project_id)
    _bind_pack(db_path, project_id)

    expected = list(DEFAULT_FORBIDDEN_WORDS) + [_PACK_WORD]
    assert collect_planner_context(db_path, chapter_id)["style_constraints"][
        "forbidden_words"
    ] == expected
    planner = build_director_planner_input(db_path, project_id, chapter_id, "意图")
    assert planner["style_constraints"]["forbidden_words"] == expected
    assert load_forbidden_words_for_chapter(db_path, chapter_id) == expected


def test_unbound_project_keeps_default_forbidden_words(tmp_path: Path) -> None:
    db_path = _db(tmp_path)
    project_id = _project(db_path)
    chapter_id = _chapter(db_path, project_id)
    _cache_reset()

    expected = list(DEFAULT_FORBIDDEN_WORDS)
    assert _writer_words(db_path, chapter_id) == expected
    assert collect_planner_context(db_path, chapter_id)["style_constraints"][
        "forbidden_words"
    ] == expected


def test_review_pipeline_dead_constant_is_removed() -> None:
    from packages.workflows.chapter_review import pipeline

    assert not hasattr(pipeline, "DEFAULT_FORBIDDEN_WORDS")
