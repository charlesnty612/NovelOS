-- =============================================================================
-- NovelOS Database Migration 0041: draft_proposals（提案制修订）
--
-- 竞品对标 Wave 4 / A4（2026-11-25）。核心不变量（吸收 dsh-forge + StoryForge）：
--
--   1. **旧版永不覆盖**：任何自动润色 / AI 改稿 / 外部建议先落本表；应用时在
--      `drafts` 表**新建** version=current+1（旧版本一行不删不改）；
--   2. **乐观哈希校验**：base_draft_version + base_content_hash 对不上当前最新稿
--      ⇒ strict 模式 409、three_way 模式段落级合并（冲突段保留作者当前稿）；
--   3. **权限边界**：模型 / 工作流只能 create_proposal；apply 是显式用户端点。
--
-- status ∈ pending / applied / rejected / superseded。
-- =============================================================================

CREATE TABLE IF NOT EXISTS draft_proposals (
    proposal_id         TEXT PRIMARY KEY,
    project_id          TEXT NOT NULL,
    chapter_id          TEXT NOT NULL,
    base_draft_version  INTEGER NOT NULL,     -- 生成提案时的草稿版本（0=无草稿）
    base_content_hash   TEXT NOT NULL,        -- sha256(base 正文)
    proposed_content    TEXT NOT NULL,
    rationale           TEXT,
    source              TEXT NOT NULL DEFAULT 'manual',  -- manual / agent:* / external:*
    status              TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'applied', 'rejected', 'superseded')),
    created_by          TEXT,
    applied_draft_version INTEGER,            -- 应用后新草稿版本号（留痕）
    applied_by          TEXT,
    applied_at          TEXT,
    created_at          TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(project_id),
    FOREIGN KEY (chapter_id) REFERENCES chapters(chapter_id)
);

CREATE INDEX IF NOT EXISTS idx_draft_proposals_lookup
    ON draft_proposals(project_id, chapter_id, status, created_at);
