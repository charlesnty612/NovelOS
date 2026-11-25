-- =============================================================================
-- NovelOS Database Migration 0039: commit_impacts（改动影响面台账）
--
-- 竞品对标 Wave 3 / A3（2026-11-25）。目的：改早期章之前，能确定性回答「哪些后章
-- 触碰过同一实体」，而不是让作者凭记忆翻全书。
--
-- 设计要点：
--   1. 纯台账，**零 LLM**：commit 时从 delta 的 7 个数组确定性提取，随 commit 同事务写入。
--   2. 回滚必清派生面：rollback_commit 删除被回滚 commit 的 impacts 行（硬规则）。
--   3. 「判不出来」显式登记：老章（本表上线前已提交）没有指纹 ⇒ 查询侧标
--      reason='no_impact_fingerprint'，不静默漏报。
--
-- 索引：按 (project_id, chapter_number) 查「某章之后各章触碰了什么」，
-- 以及 (entity_kind, entity_id) 反查「谁碰过这个实体」。
-- =============================================================================

CREATE TABLE IF NOT EXISTS commit_impacts (
    impact_id       TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL,
    commit_id       TEXT NOT NULL,
    chapter_id      TEXT NOT NULL,
    chapter_number  INTEGER NOT NULL,
    entity_kind     TEXT NOT NULL,  -- 'character'|'hook'|'debt'|'world_rule'|'location'|'faction'|'relationship'
    entity_id       TEXT NOT NULL,
    action          TEXT NOT NULL,  -- 'write'|'resolve'|'create'|'delete'
    fingerprint     TEXT NOT NULL,  -- 变更后关键字段 sha1[:12]
    created_at      TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(project_id),
    FOREIGN KEY (commit_id) REFERENCES commits(commit_id),
    FOREIGN KEY (chapter_id) REFERENCES chapters(chapter_id)
);

CREATE INDEX IF NOT EXISTS idx_commit_impacts_lookup
    ON commit_impacts(project_id, chapter_number, entity_kind, entity_id);

CREATE INDEX IF NOT EXISTS idx_commit_impacts_entity
    ON commit_impacts(project_id, entity_kind, entity_id, chapter_number);

CREATE INDEX IF NOT EXISTS idx_commit_impacts_commit
    ON commit_impacts(commit_id);
