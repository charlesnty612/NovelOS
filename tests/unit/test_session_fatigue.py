"""B 级（2026-11-25 · 竞品对标 Wave 4）：会话疲劳只读告警。"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from packages.core.config import Settings
from packages.core.db import apply_migrations, get_connection
from packages.core.ids import new_id
from packages.core.quality.session_fatigue import detect_session_fatigue
from packages.domain.project.models import ProjectCreate
from packages.domain.project.service import ProjectService


def _setup(tmp_path: Path, second_half_chars: int):
    settings = Settings(data_dir=tmp_path, log_level="WARNING")
    apply_migrations(settings.db_path)
    db_path = settings.db_path
    project_id = ProjectService(db_path).create(ProjectCreate(name="疲劳项目"))["project_id"]
    start = datetime.now().astimezone() - timedelta(hours=3)
    conn = get_connection(db_path)
    try:
        for number in range(1, 9):
            chapter_id = new_id("ch")
            conn.execute(
                """
                INSERT INTO chapters
                    (chapter_id, project_id, number, title, plan_json,
                     status, visibility, who_knows, created_at, updated_at)
                VALUES (?, ?, ?, ?, '{}', 'DRAFTED', 'VISIBLE', NULL, ?, ?)
                """,
                (chapter_id, project_id, number, f"第{number}章", start.isoformat(), start.isoformat()),
            )
            chars = 1000 if number <= 4 else second_half_chars
            conn.execute(
                """
                INSERT INTO drafts
                    (draft_id, chapter_id, version, content, created_by,
                     prompt_version, model_id, created_at)
                VALUES (?, ?, 1, ?, 'agent:writer:v1', 'writer:v1', 'mock', ?)
                """,
                (
                    new_id("dr"),
                    chapter_id,
                    "字" * chars,
                    (start + timedelta(minutes=20 * (number - 1))).isoformat(),
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return db_path, project_id


def test_detects_decay_within_one_session_window(tmp_path: Path):
    db_path, project_id = _setup(tmp_path, second_half_chars=600)
    advisories = detect_session_fatigue(db_path, project_id)
    assert len(advisories) == 1
    item = advisories[0]
    assert item["rule_id"] == "WRITE-SESSION-FATIGUE"
    assert item["severity"] == "info"
    assert item["source"] == "deterministic"
    assert item["detail"]["chapters"] == list(range(1, 9))
    assert item["detail"]["ratio"] == 0.6
    assert item["detail"]["window_hours"] <= 4


def test_no_advisory_when_lengths_stable(tmp_path: Path):
    db_path, project_id = _setup(tmp_path, second_half_chars=900)
    assert detect_session_fatigue(db_path, project_id) == []
