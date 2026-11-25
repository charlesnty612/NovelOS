-- =============================================================================
-- NovelOS Database Migration 0040: chapter_forecasts（写前叙事预报）
--
-- 竞品对标 Wave 4 / A1（2026-11-25）。边界铁律（吸收 InkOS v2 与
-- webnovel-opencode v3.0 的共同收敛）：
--
--   1. 推演产物**绝不写 story_states**、不改 state_version、不写领域表；
--   2. 选中分支**只写入 chapters.outline_json**（策展面，受 outline 缓存键保护）；
--   3. 正史 state_version 一旦推进，旧预报 `is_stale=True`（查询侧计算，不落库）。
--
-- branches_json = 候选分支数组（每条固定 5 维：beats / character_decisions /
-- expected_state_changes / risks / intent_alignment）。
-- =============================================================================

CREATE TABLE IF NOT EXISTS chapter_forecasts (
    forecast_id         TEXT PRIMARY KEY,
    project_id          TEXT NOT NULL,
    chapter_id          TEXT NOT NULL,
    base_state_version  INTEGER NOT NULL,     -- 生成时的正史版本（stale 判据）
    branches_json       TEXT NOT NULL,        -- JSON 数组：候选分支（含 5 维横评）
    selected_index      INTEGER,              -- 选中的分支下标；NULL=未选
    status              TEXT NOT NULL DEFAULT 'open'
                        CHECK (status IN ('open', 'selected', 'superseded')),
    created_at          TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(project_id),
    FOREIGN KEY (chapter_id) REFERENCES chapters(chapter_id)
);

CREATE INDEX IF NOT EXISTS idx_chapter_forecasts_lookup
    ON chapter_forecasts(project_id, chapter_id, created_at);
