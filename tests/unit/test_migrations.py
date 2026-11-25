"""迁移 runner 测试（Sprint 0）。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from packages.core.db import apply_migrations, get_connection

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "database" / "migrations"


def _fresh_db(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


# ---------------------------------------------------------------------------
# 1. 迁移主链：空库顺序应用 0001~0032
#    （迁移后总表 43 = 42 业务表 + `_migrations`）
# ---------------------------------------------------------------------------


def test_apply_migrations_creates_46_tables_total(tmp_path: Path):
    db_path = _fresh_db(tmp_path)
    result = apply_migrations(db_path, MIGRATIONS_DIR)
    # 业务表 = 总表 - _migrations
    # Sprint 11 上半：新增 0004_reference_canon（reference_canons + canon_extracts）→ 业务表 31（29+2），总数 32。
    # Sprint 10：0005 是「表重建」（不改表数），仍 32。
    # Sprint 14：0007_chapter_summaries 加 chapter_summaries 业务表 → 业务表 32（31+1），总数 33。
    # Sprint 15 / V1.3：0008_author_style_samples_and_overdue 加 author_style_samples
    #   业务表 → 业务表 33（32+1），总数 34。
    # V2.0 Wave B 任务二：0010_trigger_keys 只加列，不增表 → 业务表 33，总数 34。
    # V2.0 Wave B 任务一：0009_branch_snapshots 加 branch_snapshots
    #   业务表 → 业务表 34（33+1），总数 35。
    # V2.0 Wave C 任务一：0011_fts_index 加 FTS5 虚表（chapter_fts + 4 内部表），但
    #   count_tables 口径排除 ``chapter_fts%`` 前缀 → 业务表仍 34，总表仍 35。
    # V3.1 P1-2：0012_judge_scores 仅 ALTER TABLE quality_reports 加 judge_json 列，
    #   不增表 → 业务表 34，总表 35。
    # V3.1 P1-1.1：0013_plot_events_description 仅 ALTER TABLE plot_events 加 description
    #   列，不增表 → 业务表 34，总表 35。
    # V3.3 P0-2（知识权限补全）：0014_knowledge_reveal 给 relationships/timeline_events/scenes
    #   三表加 visibility+who_knows 列；DROP 旧 reveal_policies（0001 v1.1）后按 v3.3 schema
    #   重建——表数不变，业务表 34，总表 35。
    # V3.4 多卷与规模（组织层）：0015_volumes 加 volumes 业务表 → 业务表 35（34+1），总表 36。
    # V3.7 模型档案 + 环节绑定：0016 加 model_profiles + capability_bindings → 业务表 37（35+2），总表 38。
    # 题材库 P1a：0025_genre_packs 加 genre_packs 业务表 → 业务表 38（37+1），总表 39。
    # V3.9 全量检修 F6：0026_workflow_runs_instance_id 仅给 workflow_runs 加
    #   instance_id 可空列（启动自愈归属标记）→ **不增表**，业务表仍 38，总表仍 39。
    # P1 规划合并：0027_chapter_scene_plans 加 chapter_scene_plans 业务表
    #   → 业务表 39，总表 40。
    # 内部消费外部 skill（0032）：0024 之后… 0032_skills.sql 加 skills +
    #   project_skills 两张业务表 → 业务表 41，总表 42。
    # 0034_commits_draft_version（2026-10-23 · D-10）：仅 ALTER TABLE commits 加
    #   draft_version 可空列（记录「这次定稿的是哪一版草稿」）→ **不增表**，
    #   业务表仍 42，总表仍 43；存量 commits 行该列为 NULL ⇒ 导出侧回退取最新。
    assert result["tables"] == 46, f"expected 46 (45+_migrations), got {result['tables']}"
    assert "0001_init.sql" in result["applied"]
    assert "0001_init.sql" not in result["skipped"]
    # Sprint 5 review F2：0002_drafts_unique.sql 也应被应用
    assert "0002_drafts_unique.sql" in result["applied"]
    # Sprint 6 下半：0003_quality_reports.sql 也应被应用
    assert "0003_quality_reports.sql" in result["applied"]
    # Sprint 11 上半：0004_reference_canon.sql 也应被应用
    assert "0004_reference_canon.sql" in result["applied"]
    # Sprint 10：0005_branches_archived_status.sql（不增表，扩展 CHECK）也应被应用
    assert "0005_branches_archived_status.sql" in result["applied"]
    # Sprint 12：0006_quality_reports_project_idx.sql（补索引）
    assert "0006_quality_reports_project_idx.sql" in result["applied"]
    # Sprint 14：0007_chapter_summaries.sql
    assert "0007_chapter_summaries.sql" in result["applied"]
    # Sprint 15 / V1.3：0008_author_style_samples_and_overdue.sql
    assert "0008_author_style_samples_and_overdue.sql" in result["applied"]
    # V2.0 Wave B 任务一：0009_branch_snapshots.sql（加 branch_snapshots 表）
    assert "0009_branch_snapshots.sql" in result["applied"]
    # V2.0 Wave B 任务二：0010_trigger_keys.sql（仅 ALTER TABLE 加 aliases + inject_mode）
    assert "0010_trigger_keys.sql" in result["applied"]
    # V2.0 Wave C 任务一：0011_fts_index.sql（建 FTS5 虚表 chapter_fts，不进业务表计数）
    assert "0011_fts_index.sql" in result["applied"]
    # V3.1 P1-2：0012_judge_scores.sql（仅 ALTER TABLE 加 judge_json 列，不增表）
    assert "0012_judge_scores.sql" in result["applied"]
    # V3.1 P1-1.1：0013_plot_events_description.sql（仅 ALTER TABLE 加 description 列，不增表）
    assert "0013_plot_events_description.sql" in result["applied"]
    # V3.3 P0-2（知识权限补全）：0014_knowledge_reveal.sql（三表加列 + reveal_policies 重建，
    #   表数不变；总表仍 35）。
    assert "0014_knowledge_reveal.sql" in result["applied"]
    # V3.4 多卷与规模（组织层）：0015_volumes.sql（volumes 表 + chapters.volume_id；总表 36）。
    assert "0015_volumes.sql" in result["applied"]
    # V3.7 模型档案 + 环节绑定：0016_model_profiles.sql（model_profiles + capability_bindings；总表 38）。
    assert "0016_model_profiles.sql" in result["applied"]
    # 0017 关键表 UNIQUE 兜底（relationships / workflow_runs 部分索引）
    assert "0017_unique_constraints.sql" in result["applied"]
    # V3.9.3 observer 独立 capability 绑定：0018_observer_capability_binding.sql
    assert "0018_observer_capability_binding.sql" in result["applied"]
    # V3.1 P1-1.1 B3 修复：0019_backfill_timeline_events.sql（不回填新表，仅补数据）
    assert "0019_backfill_timeline_events.sql" in result["applied"]
    # V3.10 init 空壳 plot_event 修复：0020_backfill_init_plot_event_description.sql
    # （仅 ALTER TABLE 加列 + UPDATE 回填，不增表；总表 38 不变）
    assert "0020_backfill_init_plot_event_description.sql" in result["applied"]
    # 2026-08-31 双重回滚事故修复：0021_repair_ch2_status_after_double_rollback.sql
    # （一次性数据校正，带 chapter_id+status 双守卫，重跑 0 行影响）
    assert "0021_repair_ch2_status_after_double_rollback.sql" in result["applied"]
    # 修复 wfr_6619a7bfa6fa：0022_faction_relationship_endpoints.sql
    # - 重建 relationships 表去掉 from/to 两个 FK 子句（保留 project_id FK），让
    #   faction 端点（fac_ 前缀）合法写入；其余列/索引逐字保留；
    # - 同步给 commits.rollback_of 加部分唯一索引（idx_commits_rollback_of），
    #   双重回滚在 SQLite 层被拦截。
    assert "0022_faction_relationship_endpoints.sql" in result["applied"]
    # V3.7 字数带覆盖：0023_project_word_band.sql
    # - 给 projects 加 word_band_json TEXT 可空列（NULL=无覆盖走模块默认 0.85/1.15/1200）；
    # - 仅 ALTER TABLE 加列，不增表（总表 38 不变）。
    assert "0023_project_word_band.sql" in result["applied"]
    # V3.9 批次 4.3：0024_quality_reports_draft_version.sql
    # - 给 quality_reports 加 draft_version INTEGER 可空列（NULL=未记录）；
    # - 仅 ALTER TABLE 加列，不增表（总表 38 不变）。
    assert "0024_quality_reports_draft_version.sql" in result["applied"]
    # 题材库 P1a（2026-09-13）：0025_genre_packs.sql
    # - 新建 genre_packs 表（题材包结构化 payload + 版本线）；
    # - 给 projects 加 genre_pack_id TEXT 可空列 + REFERENCES genre_packs(pack_id)
    #   ON DELETE SET NULL（SQLite ADD COLUMN 带 REFERENCES 要求默认值为 NULL，满足）；
    # - 新增 1 张业务表（业务表 37 → 38，总表 38 → 39）。
    assert "0025_genre_packs.sql" in result["applied"]
    # V3.9 全量检修 F6（启动自愈跨实例互杀）：0026_workflow_runs_instance_id.sql
    # - 仅 ALTER TABLE workflow_runs 加 instance_id TEXT 可空列（归属标记）；
    # - 不增表（业务表 38，总表 39 不变），无回填。
    assert "0026_workflow_runs_instance_id.sql" in result["applied"]
    # P1 规划合并（2026-09-14）：0027_chapter_scene_plans.sql
    # - 新建 chapter_scene_plans 表（scene_plan 落库面，1 章 1 面 UNIQUE）；
    # - 纯新增表、无回填；业务表 38 → 39，总表 39 → 40。
    assert "0027_chapter_scene_plans.sql" in result["applied"]
    # 大纲槽（2026-09-15）：0028_chapter_outline_json.sql
    # - 仅 ALTER TABLE chapters 加 outline_json TEXT 可空列（策展大纲稳定面）；
    # - 不增表（业务表 39，总表 40 不变），无回填 → 存量库走 plan_json 回落路径。
    assert "0028_chapter_outline_json.sql" in result["applied"]
    # 项目写作圣经（2026-09-18）：0029_project_writing_bible.sql
    # - 仅 ALTER TABLE projects 加 writing_bible TEXT 可空列（项目级长期作者约束）；
    # - 不增表（业务表 39，总表 40 不变），无回填 → 存量库 NULL，装配逐字不变。
    assert "0029_project_writing_bible.sql" in result["applied"]
    # R-1 备份重导入修复（2026-09-26）：0030_commits_rollback_of_project_scope.sql
    # - 仅替换 idx_commits_rollback_of 索引定义为项目域 (project_id, rollback_of)；
    # - 不增表（业务表 39，总表 40 不变），无回填。
    assert "0030_commits_rollback_of_project_scope.sql" in result["applied"]
    # 快通道（2026-10-14）：0031_project_fast_mode.sql
    # - 仅 ALTER TABLE projects 加 fast_mode INTEGER 可空列（NULL=未设置→走默认关）；
    # - 不增表（业务表 39，总表 40 不变），无回填 → 存量项目行为逐字不变。
    assert "0031_project_fast_mode.sql" in result["applied"]
    # 内部消费外部 skill（2026-10-19）：0032_skills.sql
    # - 新建 skills（skill 主表）+ project_skills（项目 ↔ skill 多 slot 有序绑定）；
    # - 纯新增表、无回填；业务表 39 → 41，总表 40 → 42。
    # - 0033_model_connections.sql 再加 1 张业务表（model_connections）⇒ 业务表 42 / 总表 43。
    assert "0032_skills.sql" in result["applied"]
    # 连接层（2026-10-21 批次十五）：0033_model_connections.sql
    # - 新建 model_connections 表（连接层）+ model_profiles 加可空列 connection_id；
    # - **不回填**（回填必须按「生效 key」分组，而生效 key 只有运行期的解析函数算得出来
    #   ——见 database/migrations/0033_model_connections.sql 文件头的留痕）。
    assert "0033_model_connections.sql" in result["applied"]
    # commits 记「定稿的是哪一版草稿」（2026-10-23 · D-10）：0034_commits_draft_version.sql
    # - 仅 ALTER TABLE commits 加 draft_version INTEGER 可空列；**不增表**（业务表 42 / 总表 43）；
    # - **不回填**：存量 commit 无法可靠推断「当时定的是哪一版」（drafts 无「被定稿」标记位，
    #   按时间戳倒推会把「审完又改稿」的那一版误认成定稿版）⇒ 回填即造假，刻意不做。
    assert "0034_commits_draft_version.sql" in result["applied"]
    # 连接层「协议地址池」（2026-10-24）：0035_connection_protocol_base_urls.sql
    # - 仅 ALTER TABLE model_connections 加 protocol_base_urls TEXT 可空列
    #   （JSON 覆盖表：协议 → 该网关此协议的 base_url）；**不增表**（业务表 42 / 总表 43）；
    # - **不回填**：存量连接 NULL ⇒ 无覆盖，绑定态全部走 base_url（存量零行为突变）。
    assert "0035_connection_protocol_base_urls.sql" in result["applied"]
    # 环节级思考档覆盖（2026-10-24）：0036_capability_thinking_override.sql
    # - 仅 ALTER TABLE capability_bindings 加 thinking_override TEXT 可空列
    #   （NULL=跟随档案，8 档枚举见 effective.THINKING_MODES）；**不增表**（业务表 42 / 总表 43）；
    # - **不回填**：此前不存在环节级强度概念，无可回填的历史值。
    assert "0036_capability_thinking_override.sql" in result["applied"]
    # run 归属列（2026-10-24 · C-1/C-2）：0037_workflow_runs_project_id.sql
    # - 仅 ALTER TABLE workflow_runs 加 project_id TEXT 可空列 + 按
    #   json_extract(checkpoint_json,'$.project_id') 回填存量行；**不增表**
    #   （业务表 42 / 总表 43）；outline-batch 项目级原子并发守卫的归属列。
    assert "0037_workflow_runs_project_id.sql" in result["applied"]
    # 章号唯一约束（2026-10-24 · C-28）：0038_chapters_project_number_unique.sql
    # - 先对存量重号做**确定序重编号**（同 project_id 同 number 组内 created_at,rowid
    #   首行保留，其余改到 max(number)+1...），再建 UNIQUE INDEX；**不增表**
    #   （业务表 42 / 总表 43）
    assert "0038_chapters_project_number_unique.sql" in result["applied"]


# ---------------------------------------------------------------------------
# 2. 幂等：重复执行不重跑已应用脚本，表数不变
# ---------------------------------------------------------------------------


def test_apply_migrations_is_idempotent(tmp_path: Path):
    db_path = _fresh_db(tmp_path)
    first = apply_migrations(db_path, MIGRATIONS_DIR)
    # V3.7 模型档案 + 环节绑定：0016 加入；V3.9.3 observer 独立 capability 绑定
    # 0018 也要首次应用；V3.1 P1-1.1 B3 修复 0019 回填 timeline_events 也要首次应用。
    # 迁移目录下一共 29 个脚本都应被首次应用。
    assert first["applied"] == [
        "0001_init.sql",
        "0002_drafts_unique.sql",
        "0003_quality_reports.sql",
        "0004_reference_canon.sql",
        "0005_branches_archived_status.sql",
        "0006_quality_reports_project_idx.sql",
        "0007_chapter_summaries.sql",
        "0008_author_style_samples_and_overdue.sql",
        "0009_branch_snapshots.sql",
        "0010_trigger_keys.sql",
        "0011_fts_index.sql",
        "0012_judge_scores.sql",
        "0013_plot_events_description.sql",
        "0014_knowledge_reveal.sql",
        "0015_volumes.sql",
        "0016_model_profiles.sql",
        "0017_unique_constraints.sql",
        "0018_observer_capability_binding.sql",
        "0019_backfill_timeline_events.sql",
        "0020_backfill_init_plot_event_description.sql",
        "0021_repair_ch2_status_after_double_rollback.sql",
        "0022_faction_relationship_endpoints.sql",
        "0023_project_word_band.sql",
        "0024_quality_reports_draft_version.sql",
        "0025_genre_packs.sql",
        "0026_workflow_runs_instance_id.sql",
        "0027_chapter_scene_plans.sql",
        "0028_chapter_outline_json.sql",
        "0029_project_writing_bible.sql",
        "0030_commits_rollback_of_project_scope.sql",
        "0031_project_fast_mode.sql",
        "0032_skills.sql",
        "0033_model_connections.sql",
        "0034_commits_draft_version.sql",
        "0035_connection_protocol_base_urls.sql",
        "0036_capability_thinking_override.sql",
        "0037_workflow_runs_project_id.sql",
        "0038_chapters_project_number_unique.sql",
        "0039_commit_impacts.sql",
        "0040_chapter_forecasts.sql",
        "0041_draft_proposals.sql",
    ]

    second = apply_migrations(db_path, MIGRATIONS_DIR)
    assert second["applied"] == []
    assert "0001_init.sql" in second["skipped"]
    assert "0002_drafts_unique.sql" in second["skipped"]
    assert "0003_quality_reports.sql" in second["skipped"]
    assert "0004_reference_canon.sql" in second["skipped"]
    assert "0005_branches_archived_status.sql" in second["skipped"]
    assert "0006_quality_reports_project_idx.sql" in second["skipped"]
    assert "0007_chapter_summaries.sql" in second["skipped"]
    assert "0008_author_style_samples_and_overdue.sql" in second["skipped"]
    assert "0009_branch_snapshots.sql" in second["skipped"]
    assert "0010_trigger_keys.sql" in second["skipped"]
    assert "0011_fts_index.sql" in second["skipped"]
    assert "0012_judge_scores.sql" in second["skipped"]
    assert "0013_plot_events_description.sql" in second["skipped"]
    # V3.3 P0-2（知识权限补全）：0014 也应被幂等跳过
    assert "0014_knowledge_reveal.sql" in second["skipped"]
    # V3.4 多卷与规模（组织层）：0015 也应被幂等跳过
    assert "0015_volumes.sql" in second["skipped"]
    # V3.7 模型档案 + 环节绑定：0016 也应被幂等跳过
    assert "0016_model_profiles.sql" in second["skipped"]
    # 0017 关键表 UNIQUE 兜底：也应被幂等跳过
    assert "0017_unique_constraints.sql" in second["skipped"]
    # V3.9.3 observer 拆为独立 capability 绑定：0018 也应被幂等跳过
    assert "0018_observer_capability_binding.sql" in second["skipped"]
    # V3.1 P1-1.1 B3 修复：0019 回填 timeline_events 也应被幂等跳过
    assert "0019_backfill_timeline_events.sql" in second["skipped"]
    # V3.10 init 空壳 plot_event 修复：0020 也应被幂等跳过
    assert "0020_backfill_init_plot_event_description.sql" in second["skipped"]
    # 双重回滚事故修复：0021 也应被幂等跳过
    assert "0021_repair_ch2_status_after_double_rollback.sql" in second["skipped"]
    # faction 端点修复 + commits.rollback_of 部分唯一索引：0022 也应被幂等跳过
    assert "0022_faction_relationship_endpoints.sql" in second["skipped"]
    # V3.7 字数带覆盖：0023_project_word_band.sql 也应被幂等跳过
    assert "0023_project_word_band.sql" in second["skipped"]
    # V3.9 批次 4.3：0024_quality_reports_draft_version.sql 也应被幂等跳过
    assert "0024_quality_reports_draft_version.sql" in second["skipped"]
    # 题材库 P1a：0025_genre_packs.sql 也应被幂等跳过（CREATE TABLE / ADD COLUMN 无
    # IF NOT EXISTS，幂等靠 _migrations 文件粒度追踪）
    assert "0025_genre_packs.sql" in second["skipped"]
    # V3.9 全量检修 F6：0026 也应被幂等跳过
    assert "0026_workflow_runs_instance_id.sql" in second["skipped"]
    # P1 规划合并：0027_chapter_scene_plans.sql（CREATE TABLE IF NOT EXISTS 自幂等 +
    # _migrations 文件粒度追踪）也应被幂等跳过
    assert "0027_chapter_scene_plans.sql" in second["skipped"]
    # 大纲槽：0028 也应被幂等跳过
    assert "0028_chapter_outline_json.sql" in second["skipped"]
    # 项目写作圣经：0029 也应被幂等跳过（ALTER TABLE ADD COLUMN 无 IF NOT EXISTS，
    # 幂等靠 _migrations 文件粒度追踪）
    assert "0029_project_writing_bible.sql" in second["skipped"]
    # R-1 修复：0030 也应被幂等跳过（DROP INDEX IF EXISTS + CREATE UNIQUE INDEX
    # IF NOT EXISTS 自幂等 + _migrations 文件粒度追踪）
    assert "0030_commits_rollback_of_project_scope.sql" in second["skipped"]
    # 快通道：0031 也应被幂等跳过（同 0029，靠 _migrations 文件粒度追踪）
    assert "0031_project_fast_mode.sql" in second["skipped"]
    # 内部消费外部 skill：0032 也应被幂等跳过（同 0029，靠 _migrations 文件粒度追踪）
    assert "0032_skills.sql" in second["skipped"]
    assert "0033_model_connections.sql" in second["skipped"]
    # 协议地址池：0035 也应被幂等跳过（同 0029/0031，靠 _migrations 文件粒度追踪）
    assert "0035_connection_protocol_base_urls.sql" in second["skipped"]
    # run 归属列：0037 也应被幂等跳过（同 0035，靠 _migrations 文件粒度追踪）
    assert "0037_workflow_runs_project_id.sql" in second["skipped"]
    # 章号唯一约束：0038 也应被幂等跳过
    assert "0038_chapters_project_number_unique.sql" in second["skipped"]
    assert second["tables"] == first["tables"]


# ---------------------------------------------------------------------------
# 2b. 单迁移幂等：每条「只加列 / 建表」的迁移单独跑两遍都不炸
#
# ⚠️ 2026-10-24 瘦身：原 8 个同构用例（0023 / 0024 / 0025 / 0026 / 0027 /
# 0029 / 0030 / 0031 的 ``*_migration_is_idempotent``）⇒ 合成本参数化
# ⇒ **参数 id 用迁移号**（失败仍能点名是哪条迁移）。
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "migration_file",
    [
        "0023_project_word_band.sql",
        "0024_quality_reports_draft_version.sql",
        "0025_genre_packs.sql",
        "0026_workflow_runs_instance_id.sql",
        "0027_chapter_scene_plans.sql",
        "0029_project_writing_bible.sql",
        "0030_commits_rollback_of_project_scope.sql",
        "0031_project_fast_mode.sql",
        "0035_connection_protocol_base_urls.sql",
        "0037_workflow_runs_project_id.sql",
        "0038_chapters_project_number_unique.sql",
    ],
    ids=["0023", "0024", "0025", "0026", "0027", "0029", "0030", "0031", "0035", "0037", "0038"],
)
def test_single_migration_is_idempotent(tmp_path: Path, migration_file: str) -> None:
    """单条迁移跑两遍不炸（幂等靠 ``_migrations`` 的**文件粒度**追踪）。

    ⚠️ **断言口径**：第一遍**确实应用**了它；第二遍**不再应用**（落在 ``skipped`` 里）
    且**表数不变** ⇒ 「重复执行不重跑已应用脚本」这条机制对**每一条**迁移都成立，
    而不只是全链那一条（见 ``test_apply_migrations_is_idempotent``）。

    ⚠️ **绝对表数（43）不在此断言**：它已由 ``test_apply_migrations_creates_43_tables_total``
    （总表口径）与 ``test_business_table_count_is_42``（业务表口径）**双口径**钉住
    ⇒ 此处再钉一次只是多一处「加表要改」的地方，零额外判别力。

    ⚠️ 原 0023 用例还有一次「第三遍再跑也安全」：它与第二遍走**同一条代码路径**
    （同一份 ``_migrations`` 状态、同一份库）⇒ 机械等价 ⇒ 不重复钉。
    """
    db_path = _fresh_db(tmp_path)
    first = apply_migrations(db_path, MIGRATIONS_DIR)
    assert migration_file in first["applied"], f"{migration_file} 首跑应当被应用"

    second = apply_migrations(db_path, MIGRATIONS_DIR)
    assert migration_file not in second["applied"], f"{migration_file} 第二跑不得重跑"
    assert migration_file in second["skipped"], f"{migration_file} 第二跑应当被幂等跳过"
    # 表数不变（这些迁移要么不增表，要么增的表在首跑就已建好）。
    assert second["tables"] == first["tables"], (
        f"{migration_file}：表数不变（首跑 {first['tables']} / 第二跑 {second['tables']}）"
    )


# ---------------------------------------------------------------------------
# 3. 迁移登记表：`_migrations` 落 filename / applied_at
# ---------------------------------------------------------------------------


def test_migrations_table_records_filename(tmp_path: Path):
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT filename, applied_at FROM _migrations").fetchall()
    finally:
        conn.close()
    # V3.7 模型档案 + 环节绑定：十六条迁移都应记录
    # 0017 关键表 UNIQUE 兜底（relationships / workflow_runs）
    # 0018 V3.9.3 observer 独立 capability 绑定（profile_ids 继承 reasoning）
    # 0019 V3.1 P1-1.1 B3 回填 timeline_events 索引
    filenames = {r["filename"] for r in rows}
    # 动态断言（2026-10-23 改 · 对抗审查A B1）：_migrations 登记的 filename 集合
    # 必须与 database/migrations/ 下实际存在的 *.sql 集合**逐位相同**——
    # 既不缺登（漏登记 ⇒ 该迁移下次会被重跑，半迁移状态静默）也不多登。
    #
    # 原为手写硬编码集合，与 test_apply_migrations_is_idempotent 的 `applied`
    # 清单构成**两处**人工注册表 ⇒ 每加一个迁移要手改两处，漏改即红。
    # 本仓已因此漏改过两次（0033 改表数那轮、0034 加列这轮）。
    # 现在：人工注册表只保留 `applied` 那一份（顺序 + 显式名单），
    # 本断言改为与磁盘目录对账 ⇒ 加迁移只需改一处，且漏改会被 `applied` 断言抓住。
    on_disk = {p.name for p in MIGRATIONS_DIR.glob("*.sql") if p.is_file()}
    assert filenames == on_disk, (
        f"_migrations 登记集合与磁盘不一致：缺登={sorted(on_disk - filenames)} "
        f"多登={sorted(filenames - on_disk)}"
    )
    for r in rows:
        assert r["applied_at"]


# ---------------------------------------------------------------------------
# 4. 连接开关：`get_connection` 开启 foreign_keys
# ---------------------------------------------------------------------------


def test_get_connection_enables_foreign_keys(tmp_path: Path):
    db_path = _fresh_db(tmp_path)
    conn = get_connection(db_path)
    try:
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    finally:
        conn.close()
    assert fk == 1


# ---------------------------------------------------------------------------
# 「只加可空列、不带 DEFAULT」范式：0023 / 0029 / 0031
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("migration_id", "column_name", "column_type"),
    [
        ("0023", "word_band_json", "TEXT"),
        ("0029", "writing_bible", "TEXT"),
        ("0031", "fast_mode", "INTEGER"),
    ],
    ids=["0023_word_band_json", "0029_writing_bible", "0031_fast_mode"],
)
def test_project_nullable_column_added_by_migration(
    tmp_path: Path, migration_id: str, column_name: str, column_type: str
) -> None:
    """三条「只加**可空**列、**不带 DEFAULT**」的迁移 ⇒ 列存在 / 类型对 / 可空 / 无默认值。

    - 0023 ``projects.word_band_json``（TEXT）：NULL = 无覆盖走模块默认；
    - 0029 ``projects.writing_bible``（TEXT）：NULL = 项目无写作圣经；
    - 0031 ``projects.fast_mode``（INTEGER）：NULL = **未设置**——必须能区分
      「作者未设置」与「作者显式关闭」⇒ 刻意**不加 DEFAULT 0**（否则将来改默认值
      时无法与作者既有选择区分）。

    ⚠️ 与 0008（``foreshadow_overdue_chapters NOT NULL DEFAULT 30``）形成对照：
    这三列不带 DEFAULT，全靠 NULL 语义表达「无此约束」。

    ⚠️ 2026-10-24 瘦身：原三条同构用例（0023 / 0029 / 0031）⇒ 合成本参数化。
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        cols = conn.execute("PRAGMA table_info(projects)").fetchall()
    finally:
        conn.close()
    col_map = {c["name"]: c for c in cols}
    assert column_name in col_map, f"{column_name} column missing after {migration_id}"
    col = col_map[column_name]
    assert col["type"].upper() == column_type, f"expected {column_type}, got {col['type']!r}"
    assert col["notnull"] == 0, f"{column_name} must be nullable"
    assert col["dflt_value"] is None, f"{column_name} has no DEFAULT (NULL=无此约束)"


# ---------------------------------------------------------------------------
# 2026-09-18：0029_project_writing_bible.sql 专项回归
# ---------------------------------------------------------------------------


# ⚠️ 2026-10-24 瘦身：本节原两条用例已并入参数化——
#   ① ``test_0029_writing_bible_column_exists_and_nullable`` ⇒
#      ``test_project_nullable_column_added_by_migration``（参数 id = ``0029_writing_bible``）；
#   ② ``test_0029_writing_bible_migration_is_idempotent`` ⇒
#      ``test_single_migration_is_idempotent``（参数 id = ``0029``）。


def test_0029_writing_bible_does_not_touch_existing_rows(tmp_path: Path):
    """add-only：升级前建好的行回读 writing_bible 为 NULL（无回填、零行为突变）。"""
    db_path = _fresh_db(tmp_path)
    # 先只跑 0028 之前的部分（模拟存量库），再补跑 0029。
    migrations_dir = tmp_path / "mig_pre"
    migrations_dir.mkdir()
    for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if sql_file.name.startswith("0029"):
            continue
        (migrations_dir / sql_file.name).write_text(
            sql_file.read_text(encoding="utf-8"), encoding="utf-8",
        )
    apply_migrations(db_path, migrations_dir)

    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES "
            "('prj_pre0029', '存量项目', NULL, NULL, NULL, 'ACTIVE', 't', 't')"
        )
        conn.commit()
    finally:
        conn.close()

    apply_migrations(db_path, MIGRATIONS_DIR)

    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT writing_bible FROM projects WHERE project_id = 'prj_pre0029'"
        ).fetchone()
    finally:
        conn.close()
    assert row["writing_bible"] is None


# ⚠️ 2026-10-24 瘦身：原 ``test_0023_word_band_migration_is_idempotent`` 已并入参数化的
# ``test_single_migration_is_idempotent``（参数 id = ``0023``）
# ⇒ 八条「单迁移幂等」共用一条断言（迁移号进参数 id ⇒ 失败仍能点名）。


def test_business_table_count_is_45(tmp_path: Path):
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            # V2.0 Wave C 任务一：FTS5 虚表 chapter_fts + 4 个内部表
            # (chapter_fts_config/data/docsize/idx) 均以 chapter_fts 为前缀。
            # 业务表口径排除 ``chapter_fts%`` 前缀，与 packages.core.db.count_tables 对齐。
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name <> '_migrations' "
            "AND name NOT LIKE 'chapter_fts%'"
        ).fetchall()
    finally:
        conn.close()
    names = {r["name"] for r in rows}
    # Sprint 15 / V1.3：业务表 32 + author_style_samples = 33
    # V2.0 Wave B 任务一：0009_branch_snapshots 加 branch_snapshots → 业务表 34
    # V2.0 Wave C 任务一：0011_fts_index 加 FTS5 虚表，但口径排除 → 业务表仍 34
    # V3.4 多卷与规模（组织层）：0015_volumes 加 volumes 业务表 → 业务表 35
    # V3.7 模型档案 + 环节绑定：0016 加 model_profiles + capability_bindings → 业务表 37
    # 题材库 P1a：0025_genre_packs 加 genre_packs → 业务表 38
    # V3.9 全量检修 F6：0026 仅给 workflow_runs 加 instance_id 列 → 业务表仍 38
    # P1 规划合并：0027_chapter_scene_plans 加 chapter_scene_plans → 业务表 39
    # 内部消费外部 skill：0032_skills 加 skills + project_skills → 业务表 41
    assert len(names) == 45, f"expected 45 business tables, got {len(names)}"
    # 抽检：PRD §67 关键表
    for expected in ("projects", "characters", "chapters", "commits", "state_deltas", "ai_call_logs"):
        assert expected in names, f"missing table {expected}"
    assert "quality_reports" in names, "quality_reports table should exist (Sprint 6 下半)"
    assert "reference_canons" in names, "reference_canons table should exist (Sprint 11 上半)"
    assert "canon_extracts" in names, "canon_extracts table should exist (Sprint 11 上半)"
    # 题材库 P1a：题材包主表（独立资源，与 canon 分开）
    assert "genre_packs" in names, "genre_packs table should exist (题材库 P1a)"
    assert "chapter_summaries" in names, "chapter_summaries table should exist (Sprint 14)"
    assert "author_style_samples" in names, "author_style_samples table should exist (Sprint 15 / V1.3)"
    assert "branch_snapshots" in names, "branch_snapshots table should exist (V2.0 Wave B 任务一)"
    assert "volumes" in names, "volumes table should exist (V3.4 多卷与规模组织层)"
    assert "model_profiles" in names, "model_profiles table should exist (V3.7 模型档案 + 环节绑定)"
    assert "capability_bindings" in names, "capability_bindings table should exist (V3.7 模型档案 + 环节绑定)"
    # 内部消费外部 skill：skill 主表 + 项目 ↔ skill 多 slot 有序绑定关联表
    assert "skills" in names, "skills table should exist (内部消费外部 skill)"
    assert "project_skills" in names, "project_skills table should exist (内部消费外部 skill)"


def test_0011_chapter_fts_virtual_table_exists(tmp_path: Path):
    """V2.0 Wave C 任务一：0011 落地 FTS5 虚表 chapter_fts。"""
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT name, type FROM sqlite_master WHERE name = 'chapter_fts'"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None, "chapter_fts virtual table should exist after 0011"
    assert row["type"] == "table", f"chapter_fts should be registered as table, got {row['type']}"


def test_0012_quality_reports_has_judge_json_column(tmp_path: Path):
    """V3.1 P1-2：0012 给 quality_reports 加 judge_json TEXT（默认 NULL）。"""
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        cols = conn.execute("PRAGMA table_info(quality_reports)").fetchall()
    finally:
        conn.close()
    col_names = {c["name"] for c in cols}
    assert "judge_json" in col_names, (
        f"quality_reports missing judge_json after 0012; got={col_names}"
    )
    # 验证该列可空（用于「该章节暂未评审」语义；旧行迁移后保持 NULL）
    judge_col = next(c for c in cols if c["name"] == "judge_json")
    assert judge_col["type"] == "TEXT", judge_col
    assert judge_col["notnull"] == 0, judge_col
    assert judge_col["dflt_value"] is None, judge_col


def test_0024_quality_reports_has_draft_version_column(tmp_path: Path):
    """V3.9 批次 4.3：0024 给 quality_reports 加 draft_version INTEGER（默认 NULL）。

    NULL 语义 = 未记录（存量行 / 评估时该章尚无 draft），与 QualityReport.draft_version
    的可空口径对齐。
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        cols = conn.execute("PRAGMA table_info(quality_reports)").fetchall()
    finally:
        conn.close()
    col_map = {c["name"]: c for c in cols}
    assert "draft_version" in col_map, (
        f"quality_reports missing draft_version after 0024; got={set(col_map)}"
    )
    col = col_map["draft_version"]
    assert col["type"].upper() == "INTEGER", col
    assert col["notnull"] == 0, col
    assert col["dflt_value"] is None, col


def test_0035_protocol_base_urls_column_exists_and_nullable(tmp_path: Path):
    """连接层「协议地址池」（2026-10-24）：0035 给 model_connections 加
    protocol_base_urls TEXT 可空列（JSON 覆盖表：协议 → 该网关此协议的 base_url）。

    - 列存在 / 类型 TEXT / 可空 / 无默认值（与 0023/0029/0031 同款「只加可空列」范式）；
    - NULL = 无覆盖 ⇒ 绑定态全部走连接 base_url（存量行零行为突变）；
    - 存量连接行（0035 前建好）回读该列为 NULL（add-only、无回填）；
    - provider / base_url 两列原样保留（协议地址池是**覆盖**不是替换）。
    """
    db_path = _fresh_db(tmp_path)
    # 模拟存量库：0035 前建好一条连接
    migrations_dir = tmp_path / "mig_pre"
    migrations_dir.mkdir()
    for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if sql_file.name.startswith("0035"):
            continue
        (migrations_dir / sql_file.name).write_text(
            sql_file.read_text(encoding="utf-8"), encoding="utf-8",
        )
    apply_migrations(db_path, migrations_dir)
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO model_connections (connection_id, name, provider, base_url, "
            "params_json, enabled, created_at, updated_at) VALUES "
            "('mconn_pre0035', '存量连接', 'openai_compatible', "
            "'https://opencode.ai/inference/go/openai/v1', '{}', 1, 't', 't')"
        )
        conn.commit()
    finally:
        conn.close()

    apply_migrations(db_path, MIGRATIONS_DIR)

    conn = get_connection(db_path)
    try:
        cols = {c["name"]: c for c in conn.execute("PRAGMA table_info(model_connections)").fetchall()}
        row = conn.execute(
            "SELECT provider, base_url, protocol_base_urls FROM model_connections "
            "WHERE connection_id = 'mconn_pre0035'"
        ).fetchone()
    finally:
        conn.close()
    assert "protocol_base_urls" in cols, f"0035 后缺 protocol_base_urls 列; got={sorted(cols)}"
    col = cols["protocol_base_urls"]
    assert col["type"].upper() == "TEXT", col
    assert col["notnull"] == 0, col
    assert col["dflt_value"] is None, col
    # 存量行：地址池 NULL，原两列逐字保留
    assert row["protocol_base_urls"] is None, "0035 不得回填：存量行协议池必须仍为 NULL"
    assert row["provider"] == "openai_compatible"
    assert row["base_url"] == "https://opencode.ai/inference/go/openai/v1"


# ⚠️ 2026-10-24 瘦身：原 ``test_0024_draft_version_migration_is_idempotent`` 已并入参数化的
# ``test_single_migration_is_idempotent``（参数 id = ``0024``）
# ⇒ 八条「单迁移幂等」共用一条断言（迁移号进参数 id ⇒ 失败仍能点名）。


def test_0037_workflow_runs_project_id_column_and_backfill(tmp_path: Path):
    """run 归属列（2026-10-24 · C-1/C-2）：0037 给 workflow_runs 加 project_id TEXT
    可空列，并按 ``json_extract(checkpoint_json, '$.project_id')`` 回填存量行。

    - 列存在 / 类型 TEXT / 可空 / 无默认值（与 0026/0031/0035 同款「只加可空列」）；
    - 回填是**原文拷贝不是推断**：checkpoint_json 顶层带 project_id 的存量行
      （chapter 级工作流 / outline-batch / project-init 挂载模式的 ctx 快照）⇒ 回填；
    - checkpoint_json 无该键（adhoc 裸 run 的 ``'{}'``）或键为 JSON null ⇒ 保持 NULL
      （不造假）；
    - 回填不改其它列（checkpoint_json / status 逐位保留）。
    """
    db_path = _fresh_db(tmp_path)
    # 模拟存量库：0037 前建好 workflows 行 + 三种形态的 run 行
    migrations_dir = tmp_path / "mig_pre"
    migrations_dir.mkdir()
    for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if sql_file.name.startswith("0037"):
            continue
        (migrations_dir / sql_file.name).write_text(
            sql_file.read_text(encoding="utf-8"), encoding="utf-8",
        )
    apply_migrations(db_path, migrations_dir)
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO workflows (workflow_id, name, version, definition_json, "
            "created_at, updated_at) VALUES ('wf_pre0037', 'outline-batch', 'v1', "
            "'{}', 't', 't')"
        )
        conn.execute(
            "INSERT INTO workflow_runs (run_id, workflow_id, chapter_id, status, "
            "current_node, checkpoint_json, error, retry_count, started_at, ended_at) "
            "VALUES "
            # ① checkpoint 顶层带 project_id（outline-batch / chapter 级 run 的 ctx 快照）
            "('wfr_with_pid', 'wf_pre0037', NULL, 'COMPLETED', NULL, "
            "'{\"project_id\":\"prj_a\",\"chapter_count\":3}', NULL, 0, 't', 't'), "
            # ② checkpoint 空 dict（adhoc 裸 run）⇒ 无从归属，必须保持 NULL
            "('wfr_no_pid', 'wf_pre0037', NULL, 'FAILED', NULL, '{}', 'boom', 0, 't', 't'), "
            # ③ 键存在但 JSON null ⇒ json_extract 返回 NULL ⇒ 保持 NULL
            "('wfr_null_pid', 'wf_pre0037', NULL, 'COMPLETED', NULL, "
            "'{\"project_id\":null}', NULL, 0, 't', 't')"
        )
        conn.commit()
    finally:
        conn.close()

    apply_migrations(db_path, MIGRATIONS_DIR)

    conn = get_connection(db_path)
    try:
        cols = {c["name"]: c for c in conn.execute("PRAGMA table_info(workflow_runs)").fetchall()}
        rows = {
            r["run_id"]: r
            for r in conn.execute(
                "SELECT run_id, project_id, checkpoint_json, status FROM workflow_runs"
            ).fetchall()
        }
    finally:
        conn.close()
    assert "project_id" in cols, f"0037 后缺 project_id 列; got={sorted(cols)}"
    col = cols["project_id"]
    assert col["type"].upper() == "TEXT", col
    assert col["notnull"] == 0, col
    assert col["dflt_value"] is None, col
    # ① 原文拷贝回填
    assert rows["wfr_with_pid"]["project_id"] == "prj_a", (
        "0037 必须把 checkpoint 顶层 project_id 回填进归属列"
    )
    # ②/③ 无从归属的行保持 NULL（不造假）
    assert rows["wfr_no_pid"]["project_id"] is None
    assert rows["wfr_null_pid"]["project_id"] is None
    # 回填不动其它列
    assert rows["wfr_with_pid"]["checkpoint_json"] == '{"project_id":"prj_a","chapter_count":3}'
    assert rows["wfr_with_pid"]["status"] == "COMPLETED"
    assert rows["wfr_no_pid"]["checkpoint_json"] == "{}"


def test_0025_genre_packs_table_and_project_binding_column(tmp_path: Path):
    """题材库 P1a：0025 建 genre_packs 表 + projects.genre_pack_id 可空绑定列。

    - 绑定列必须可空（NULL = 未绑定），默认值为 NULL（SQLite ADD COLUMN + REFERENCES
      的兼容性前提）；
    - 外键指向 genre_packs.pack_id，删除动作 SET NULL（service 层另有 409 前置拦截）。
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        pack_cols = {c["name"]: c for c in conn.execute("PRAGMA table_info(genre_packs)").fetchall()}
        proj_cols = {c["name"]: c for c in conn.execute("PRAGMA table_info(projects)").fetchall()}
        fks = conn.execute("PRAGMA foreign_key_list(projects)").fetchall()
    finally:
        conn.close()

    assert set(pack_cols) == {
        "pack_id", "name", "genre_tag", "version", "payload_json",
        "source_path", "created_at", "updated_at",
    }, f"genre_packs columns mismatch; got={set(pack_cols)}"
    assert pack_cols["pack_id"]["pk"] == 1, pack_cols["pack_id"]

    assert "genre_pack_id" in proj_cols, (
        f"projects missing genre_pack_id after 0025; got={set(proj_cols)}"
    )
    bind_col = proj_cols["genre_pack_id"]
    assert bind_col["type"].upper() == "TEXT", bind_col
    assert bind_col["notnull"] == 0, bind_col
    assert bind_col["dflt_value"] is None, bind_col

    fk = next((f for f in fks if f["from"] == "genre_pack_id"), None)
    assert fk is not None, f"projects.genre_pack_id 缺 FK 约束; fks={[tuple(f) for f in fks]}"
    assert fk["table"] == "genre_packs" and fk["to"] == "pack_id", fk
    assert fk["on_delete"] == "SET NULL", fk


def test_0025_project_binding_fk_enforced_and_set_null_on_pack_delete(tmp_path: Path):
    """0025 绑定列的外键真被 SQLite 执行（ADD COLUMN REFERENCES 的版本兼容性验证）。

    - 指向不存在的 pack_id → IntegrityError（外键拒绝）；
    - 删除被绑定的 pack → projects.genre_pack_id 置 NULL（ON DELETE SET NULL）。
      注：service / router 层的 DELETE 走 409 前置拦截，本用例只验证 DDL 兜底行为。
    """
    from packages.core.ids import new_id, now_iso

    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    pid = new_id("prj")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES (?, '题材项目', NULL, NULL, NULL, "
            "'ACTIVE', ?, ?)",
            (pid, now, now),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE projects SET genre_pack_id = 'gp_not_exist' WHERE project_id = ?",
                (pid,),
            )
        conn.rollback()

        conn.execute(
            "INSERT INTO genre_packs (pack_id, name, genre_tag, version, payload_json, "
            "source_path, created_at, updated_at) VALUES ('gp_tmp', '快穿', '快穿', 1, "
            "'{}', NULL, ?, ?)",
            (now, now),
        )
        conn.execute(
            "UPDATE projects SET genre_pack_id = 'gp_tmp' WHERE project_id = ?", (pid,)
        )
        conn.commit()
        conn.execute("DELETE FROM genre_packs WHERE pack_id = 'gp_tmp'")
        conn.commit()
        row = conn.execute(
            "SELECT genre_pack_id FROM projects WHERE project_id = ?", (pid,)
        ).fetchone()
    finally:
        conn.close()
    assert row["genre_pack_id"] is None, "删除 pack 后绑定列应被 SET NULL"


# ⚠️ 2026-10-24 瘦身：原 ``test_0025_genre_packs_migration_is_idempotent`` 已并入参数化的
# ``test_single_migration_is_idempotent``（参数 id = ``0025``）
# ⇒ 八条「单迁移幂等」共用一条断言（迁移号进参数 id ⇒ 失败仍能点名）。


def test_0026_workflow_runs_instance_id_column(tmp_path: Path):
    """V3.9 全量检修 F6：0026 给 workflow_runs 加 instance_id TEXT 可空列（归属标记）。

    NULL = 0026 前历史行（recover_interrupted_runs 仍按旧语义一次性收敛）；
    新行由引擎写入当前进程实例 id（uuid4 hex）。纯加列、不增表、无回填。
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        cols = {c["name"]: c for c in conn.execute("PRAGMA table_info(workflow_runs)").fetchall()}
    finally:
        conn.close()
    assert "instance_id" in cols, (
        f"workflow_runs missing instance_id after 0026; got={set(cols)}"
    )
    col = cols["instance_id"]
    assert col["type"].upper() == "TEXT", col
    assert col["notnull"] == 0, col
    assert col["dflt_value"] is None, col


# ⚠️ 2026-10-24 瘦身：原 ``test_0026_instance_id_migration_is_idempotent`` 已并入参数化的
# ``test_single_migration_is_idempotent``（参数 id = ``0026``）
# ⇒ 八条「单迁移幂等」共用一条断言（迁移号进参数 id ⇒ 失败仍能点名）。


def test_0027_chapter_scene_plans_table(tmp_path: Path):
    """P1 规划合并：0027 新建 chapter_scene_plans（scene_plan 落库面，1 章 1 面 UNIQUE）。

    - 列齐全：scene_plan_id / chapter_id / project_id / run_id / source / prompt_version /
      scene_count / payload_json / created_at / updated_at；
    - ``chapter_id`` 唯一（重规划即覆盖，不累积历史行）；
    - 外键：不存在的 chapter_id 被拒（get_connection 已开 ``PRAGMA foreign_keys``）；
    - ``chapter_id`` 为 ON DELETE CASCADE（派生数据随章节删除清理，不新增删除阻断源）。
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    dupe_blocked = False
    fk_blocked = False
    try:
        cols = {c["name"]: c for c in conn.execute("PRAGMA table_info(chapter_scene_plans)").fetchall()}
        conn.execute(
            "INSERT INTO projects (project_id, name, created_at, updated_at) "
            "VALUES ('prj_t', 'p', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO chapters (chapter_id, project_id, number, created_at, updated_at) "
            "VALUES ('ch_t', 'prj_t', 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO chapter_scene_plans (scene_plan_id, chapter_id, project_id, run_id, "
            "source, prompt_version, scene_count, payload_json, created_at, updated_at) "
            "VALUES ('csp_1', 'ch_t', 'prj_t', 'wfr_1', 'director_planner', "
            "'director_planner:v1', 1, '{}', '2026-01-01T00:00:00+00:00', "
            "'2026-01-01T00:00:00+00:00')"
        )
        try:
            # 同 chapter 第二行（不同 scene_plan_id）→ 撞 chapter_id UNIQUE
            conn.execute(
                "INSERT INTO chapter_scene_plans (scene_plan_id, chapter_id, project_id, run_id, "
                "source, prompt_version, scene_count, payload_json, created_at, updated_at) "
                "VALUES ('csp_2', 'ch_t', 'prj_t', NULL, 'director_planner', NULL, 1, '{}', "
                "'2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
            )
        except sqlite3.IntegrityError:
            dupe_blocked = True
        try:
            # 不存在的 chapter_id → 撞 chapters 外键
            conn.execute(
                "INSERT INTO chapter_scene_plans (scene_plan_id, chapter_id, project_id, run_id, "
                "source, prompt_version, scene_count, payload_json, created_at, updated_at) "
                "VALUES ('csp_3', 'ch_missing', 'prj_t', NULL, 'director_planner', NULL, 1, '{}', "
                "'2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
            )
        except sqlite3.IntegrityError:
            fk_blocked = True
    finally:
        conn.close()
    for name in (
        "scene_plan_id", "chapter_id", "project_id", "run_id", "source",
        "prompt_version", "scene_count", "payload_json", "created_at", "updated_at",
    ):
        assert name in cols, f"chapter_scene_plans missing column {name!r}; got={sorted(cols)}"
    assert cols["payload_json"]["notnull"] == 1
    assert cols["chapter_id"]["notnull"] == 1
    assert cols["source"]["notnull"] == 1
    assert dupe_blocked is True, "chapter_scene_plans.chapter_id 应为 UNIQUE（1 章 1 面）"
    assert fk_blocked is True, "chapter_scene_plans.chapter_id 外键未被强制"

    # ON DELETE CASCADE：删除章节后本行随删（派生数据不新增删除阻断源）
    conn = get_connection(db_path)
    try:
        conn.execute("DELETE FROM chapters WHERE chapter_id = 'ch_t'")
        conn.commit()
        left = conn.execute(
            "SELECT COUNT(*) AS n FROM chapter_scene_plans WHERE chapter_id = 'ch_t'"
        ).fetchone()
    finally:
        conn.close()
    assert left["n"] == 0, "删除章节后 scene_plan 行应级联清理"


# ⚠️ 2026-10-24 瘦身：原 ``test_0027_chapter_scene_plans_migration_is_idempotent`` 已并入参数化的
# ``test_single_migration_is_idempotent``（参数 id = ``0027``）
# ⇒ 八条「单迁移幂等」共用一条断言（迁移号进参数 id ⇒ 失败仍能点名）。


def test_0013_plot_events_has_description_column(tmp_path: Path):
    """V3.1 P1-1.1：0013 给 plot_events 加 description TEXT（默认 NULL）。

    observer 在 ``new_events[]`` 给出的 description 字段经 write_through 落库；
    旧行迁移后保持 NULL（与 Schema ``description: string|null`` 对齐）。
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        cols = conn.execute("PRAGMA table_info(plot_events)").fetchall()
    finally:
        conn.close()
    col_names = {c["name"] for c in cols}
    assert "description" in col_names, (
        f"plot_events missing description after 0013; got={col_names}"
    )
    desc_col = next(c for c in cols if c["name"] == "description")
    assert desc_col["type"] == "TEXT", desc_col
    # 可空：observer 给出 None / 缺失时落库即为 NULL；旧行迁移后保持 NULL。
    assert desc_col["notnull"] == 0, desc_col
    assert desc_col["dflt_value"] is None, desc_col


def test_projects_has_foreshadow_overdue_chapters_default(tmp_path: Path):
    """0008 给 projects 加 foreshadow_overdue_chapters 默认 30。"""
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        # 列存在
        cols = conn.execute("PRAGMA table_info(projects)").fetchall()
    finally:
        conn.close()
    col_names = {c["name"] for c in cols}
    assert "foreshadow_overdue_chapters" in col_names, col_names

    # 新插一行 → 默认值 30
    from packages.core.ids import new_id, now_iso
    pid = new_id("prj")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES (?, ?, NULL, NULL, NULL, "
            "'ACTIVE', ?, ?)",
            (pid, "p", now, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT foreshadow_overdue_chapters FROM projects WHERE project_id = ?",
            (pid,),
        ).fetchone()
    finally:
        conn.close()
    assert dict(row)["foreshadow_overdue_chapters"] == 30


def test_0010_trigger_keys_columns_exist_with_defaults(tmp_path: Path):
    """V2.0 Wave B 任务二：0010 给 characters/locations/factions 加 aliases + inject_mode。

    - aliases: TEXT NOT NULL DEFAULT '[]'
    - inject_mode: TEXT NOT NULL DEFAULT 'auto' CHECK in (auto, always, never)
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        for table in ("characters", "locations", "factions"):
            cols = conn.execute(f"PRAGMA table_info({table})").fetchall()
            col_names = {c["name"] for c in cols}
            assert "aliases" in col_names, f"{table} 缺 aliases 列; got={col_names}"
            assert "inject_mode" in col_names, f"{table} 缺 inject_mode 列; got={col_names}"
            # 默认值校验
            row = next(c for c in cols if c["name"] == "aliases")
            assert row["dflt_value"] == "'[]'"
            row2 = next(c for c in cols if c["name"] == "inject_mode")
            assert row2["dflt_value"] == "'auto'"
    finally:
        conn.close()

    # 新插一行 → 默认值生效
    from packages.core.ids import new_id, now_iso
    pid = new_id("prj")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES (?, ?, NULL, NULL, NULL, "
            "'ACTIVE', ?, ?)",
            (pid, "p", now, now),
        )
        cid = new_id("char")
        conn.execute(
            "INSERT INTO characters (character_id, project_id, name, role, "
            "core_json, visibility, who_knows, created_at, updated_at) "
            "VALUES (?, ?, '测试角色', 'supporting', '{}', 'PUBLIC', NULL, ?, ?)",
            (cid, pid, now, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT aliases, inject_mode FROM characters WHERE character_id = ?",
            (cid,),
        ).fetchone()
    finally:
        conn.close()
    assert dict(row)["aliases"] == "[]"
    assert dict(row)["inject_mode"] == "auto"


def test_0014_relationships_timeline_events_scenes_have_visibility_columns(tmp_path: Path):
    """V3.3 P0-2（知识权限补全）：0014 给 relationships / timeline_events / scenes
    三表补齐 visibility + who_knows 字段（与既有 9 张实体表对齐）。

    - visibility NOT NULL DEFAULT 'PUBLIC'；
    - who_knows 可空（与 9 张表口径一致；NULL=沿用默认）；
    - 三表旧行迁移后默认值生效。
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        for table in ("relationships", "timeline_events", "scenes"):
            cols = conn.execute(f"PRAGMA table_info({table})").fetchall()
            col_names = {c["name"] for c in cols}
            assert "visibility" in col_names, (
                f"{table} 缺 visibility 列（0014 应补）; got={col_names}"
            )
            assert "who_knows" in col_names, (
                f"{table} 缺 who_knows 列（0014 应补）; got={col_names}"
            )
            vis_col = next(c for c in cols if c["name"] == "visibility")
            assert vis_col["type"] == "TEXT", vis_col
            assert vis_col["notnull"] == 1, vis_col
            assert vis_col["dflt_value"] == "'PUBLIC'", vis_col
            wk_col = next(c for c in cols if c["name"] == "who_knows")
            assert wk_col["type"] == "TEXT", wk_col
            # who_knows 可空（旧行 NULL=沿用默认）
            assert wk_col["notnull"] == 0, wk_col
            assert wk_col["dflt_value"] is None, wk_col
    finally:
        conn.close()


def test_0014_reveal_policies_table_v3_3_schema(tmp_path: Path):
    """V3.3 P0-2（知识权限补全）：0014 重建 reveal_policies 表（按 v3.3 schema 替换 0001 v1.1）。

    - 必含列：policy_id / project_id / target_kind / target_id /
      reveal_by_chapter / audience / status / revealed_chapter / notes /
      created_at / updated_at；
    - target_kind CHECK 枚举 8 种（character/location/faction/world_rule/event/hook/debt/relationship）；
    - status CHECK planned/revealed/cancelled；
    - audience 默认 'reader'；
    - status 默认 'planned'；
    - 索引 idx_rp_target(project_id, target_kind, target_id) 存在；
    - 旧索引 idx_reveal_policies_project_id/target 已删。
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        cols = conn.execute("PRAGMA table_info(reveal_policies)").fetchall()
    finally:
        conn.close()
    col_names = {c["name"] for c in cols}
    expected_cols = {
        "policy_id", "project_id", "target_kind", "target_id",
        "reveal_by_chapter", "audience", "status", "revealed_chapter",
        "notes", "created_at", "updated_at",
    }
    assert expected_cols <= col_names, (
        f"reveal_policies 缺列; got={col_names}, expected⊆={expected_cols}"
    )
    # 必无 v1.1 老字段
    for old_col in ("target_type", "from_chapter_id", "until_chapter_id", "policy", "note"):
        assert old_col not in col_names, (
            f"reveal_policies 不应再有 v1.1 列 {old_col!r}; got={col_names}"
        )

    # status / audience 默认值
    status_col = next(c for c in cols if c["name"] == "status")
    assert status_col["dflt_value"] == "'planned'", status_col
    audience_col = next(c for c in cols if c["name"] == "audience")
    assert audience_col["dflt_value"] == "'reader'", audience_col

    # 索引校验
    conn = get_connection(db_path)
    try:
        idx_names = {
            r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='reveal_policies'"
            ).fetchall()
        }
    finally:
        conn.close()
    assert "idx_rp_target" in idx_names, (
        f"reveal_policies 缺 idx_rp_target 索引; got={idx_names}"
    )
    # 旧索引已 DROP
    for old_idx in ("idx_reveal_policies_project_id", "idx_reveal_policies_target"):
        assert old_idx not in idx_names, (
            f"reveal_policies 不应再有旧索引 {old_idx!r}; got={idx_names}"
        )


def test_0014_reveal_policies_target_kind_check_constraint(tmp_path: Path):
    """V3.3 P0-2（知识权限补全）：0014 给 reveal_policies.target_kind 加 CHECK 约束，
    非法值 → IntegrityError。"""
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    from packages.core.ids import new_id, now_iso

    pid = new_id("prj")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES (?, ?, NULL, NULL, NULL, "
            "'ACTIVE', ?, ?)",
            (pid, "p", now, now),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO reveal_policies "
                "(policy_id, project_id, target_kind, target_id, "
                "reveal_by_chapter, audience, status, "
                "revealed_chapter, notes, created_at, updated_at) "
                "VALUES (?, ?, 'bogus_kind', 'x', NULL, 'reader', 'planned', "
                "NULL, NULL, ?, ?)",
                (new_id("rp"), pid, now, now),
            )
    finally:
        conn.close()


def test_0014_reveal_policies_status_check_constraint(tmp_path: Path):
    """V3.3 P0-2（知识权限补全）：0014 给 reveal_policies.status 加 CHECK 约束。"""
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    from packages.core.ids import new_id, now_iso

    pid = new_id("prj")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES (?, ?, NULL, NULL, NULL, "
            "'ACTIVE', ?, ?)",
            (pid, "p", now, now),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO reveal_policies "
                "(policy_id, project_id, target_kind, target_id, "
                "reveal_by_chapter, audience, status, "
                "revealed_chapter, notes, created_at, updated_at) "
                "VALUES (?, ?, 'character', 'char_x', NULL, 'reader', "
                "'bogus_status', NULL, NULL, ?, ?)",
                (new_id("rp"), pid, now, now),
            )
    finally:
        conn.close()


def test_0010_inject_mode_check_constraint_enforced(tmp_path: Path):
    """0010 给 inject_mode 加的 CHECK 约束生效：非法值 → IntegrityError。"""
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    from packages.core.ids import new_id, now_iso
    pid = new_id("prj")
    now = now_iso()
    cid = new_id("char")
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES (?, ?, NULL, NULL, NULL, "
            "'ACTIVE', ?, ?)",
            (pid, "p", now, now),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO characters (character_id, project_id, name, role, "
                "core_json, visibility, who_knows, created_at, updated_at, "
                "inject_mode) VALUES (?, ?, 'x', 'supporting', '{}', 'PUBLIC', "
                "NULL, ?, ?, 'bogus')",
                (cid, pid, now, now),
            )
    finally:
        conn.close()


def test_0015_volumes_table_and_chapters_volume_id_column(tmp_path: Path):
    """V3.4 多卷与规模（组织层）：0015_volumes 落地 volumes 表 + chapters.volume_id。

    - volumes 表存在且列齐（volume_id / project_id / number / title / status /
      terminal_snapshot_json / created_at / updated_at）；
    - status 默认 'active'；CHECK 枚举 active/sealed；
    - UNIQUE(project_id, number) 约束生效；
    - chapters.volume_id 列存在、可空、与 volumes.volume_id FK 关联。
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        # 1) volumes 表存在
        cols = conn.execute("PRAGMA table_info(volumes)").fetchall()
    finally:
        conn.close()
    col_names = {c["name"] for c in cols}
    expected = {
        "volume_id", "project_id", "number", "title", "status",
        "terminal_snapshot_json", "created_at", "updated_at",
    }
    assert expected <= col_names, (
        f"volumes 缺列; got={col_names}, expected⊆={expected}"
    )

    # 2) status 默认值与 CHECK（合法值写入成功）
    from packages.core.ids import new_id, now_iso
    pid = new_id("prj")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES (?, ?, NULL, NULL, NULL, "
            "'ACTIVE', ?, ?)",
            (pid, "p", now, now),
        )
        vid = new_id("vol")
        conn.execute(
            """
            INSERT INTO volumes
                (volume_id, project_id, number, title, status,
                 terminal_snapshot_json, created_at, updated_at)
            VALUES (?, ?, 1, '第一卷', 'active', NULL, ?, ?)
            """,
            (vid, pid, now, now),
        )
        conn.commit()

        # 3) CHECK 非法 status → IntegrityError
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO volumes
                    (volume_id, project_id, number, title, status,
                     terminal_snapshot_json, created_at, updated_at)
                VALUES (?, ?, 2, 'x', 'bogus_status', NULL, ?, ?)
                """,
                (new_id("vol"), pid, now, now),
            )

        # 4) UNIQUE(project_id, number) 生效
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO volumes
                    (volume_id, project_id, number, title, status,
                     terminal_snapshot_json, created_at, updated_at)
                VALUES (?, ?, 1, 'dup', 'active', NULL, ?, ?)
                """,
                (new_id("vol"), pid, now, now),
            )
    finally:
        conn.close()

    # 5) chapters.volume_id 列存在
    conn = get_connection(db_path)
    try:
        ch_cols = conn.execute("PRAGMA table_info(chapters)").fetchall()
    finally:
        conn.close()
    ch_col_names = {c["name"] for c in ch_cols}
    assert "volume_id" in ch_col_names, (
        f"chapters 缺 volume_id 列（0015 应补）; got={ch_col_names}"
    )
    vid_col = next(c for c in ch_cols if c["name"] == "volume_id")
    assert vid_col["type"] == "TEXT"
    # 可空（旧章节不强制回填）
    assert vid_col["notnull"] == 0
    assert vid_col["dflt_value"] is None

    # 6) chapters.volume_id FK 存在（FOREIGN KEY(volume_id) REFERENCES volumes(volume_id)）
    conn = get_connection(db_path)
    try:
        fks = conn.execute("PRAGMA foreign_key_list(chapters)").fetchall()
    finally:
        conn.close()
    fk_targets = {(fk["from"], fk["table"], fk["to"]) for fk in fks}
    assert ("volume_id", "volumes", "volume_id") in fk_targets, (
        f"chapters.volume_id FK 到 volumes(volume_id) 缺失; got={fk_targets}"
    )


def test_0015_volumes_status_check_constraint_enforced(tmp_path: Path):
    """V3.4 多卷与规模（组织层）：0015 给 volumes.status 加的 CHECK 约束生效。"""
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    from packages.core.ids import new_id, now_iso
    pid = new_id("prj")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES (?, ?, NULL, NULL, NULL, "
            "'ACTIVE', ?, ?)",
            (pid, "p", now, now),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO volumes
                    (volume_id, project_id, number, title, status,
                     terminal_snapshot_json, created_at, updated_at)
                VALUES (?, ?, 1, 'x', 'archived', NULL, ?, ?)
                """,
                (new_id("vol"), pid, now, now),
            )
    finally:
        conn.close()


def test_0020_volumes_has_arc_summary_column(tmp_path: Path):
    """V3.10 init 空壳修复：0020 给 volumes 加 arc_summary TEXT（可空）。"""
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        cols = conn.execute("PRAGMA table_info(volumes)").fetchall()
    finally:
        conn.close()
    col_names = {c["name"] for c in cols}
    assert "arc_summary" in col_names, (
        f"volumes missing arc_summary after 0020; got={col_names}"
    )
    arc_col = next(c for c in cols if c["name"] == "arc_summary")
    assert arc_col["type"] == "TEXT", arc_col
    assert arc_col["notnull"] == 0, arc_col
    assert arc_col["dflt_value"] is None, arc_col


def test_0020_backfills_empty_shell_plot_event_description(tmp_path: Path):
    """V3.10 init 空壳修复：0020 把 workflow_runs.checkpoint_json 里的
    volume.arc_summary 反向写入 volumes.arc_summary，并用其回填 plot_events
    与 timeline_events 空壳事件的 description。

    - volumes.arc_summary 被回填（取 workflow_runs.checkpoint_json 中
      $.volume.arc_summary，按 chapter_id → chapters.project_id 关联，
      number 匹配）；
    - plot_events 中 type='other' AND status='planned' AND description 空
      AND introduced_chapter_id IS NULL 的空壳被回填；
    - timeline_events 对应行（event_id 匹配且 description IS NULL）被回填；
    - 已正常描述的事件 / 已 commit 的事件 / 非空壳事件均不被覆盖。
    """
    import json

    from packages.core.ids import new_id, now_iso

    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)

    pid = new_id("prj")
    vid = new_id("vol")
    eid = new_id("event")
    tid = new_id("tle")
    cid = new_id("ch")
    run_id = new_id("wfr")
    now = now_iso()
    arc = "叶尘从废脉少年踏上星辰之路"

    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, "
            "target_words, status, created_at, updated_at) VALUES "
            "(?, ?, NULL, NULL, NULL, 'ACTIVE', ?, ?)",
            (pid, "p", now, now),
        )
        # volumes.arc_summary 留 NULL（让 0020 从 workflow_runs 回填）
        conn.execute(
            "INSERT INTO volumes (volume_id, project_id, number, title, "
            "status, terminal_snapshot_json, created_at, updated_at) "
            "VALUES (?, ?, 1, '星落青石', 'active', NULL, ?, ?)",
            (vid, pid, now, now),
        )
        conn.execute(
            "INSERT INTO chapters (chapter_id, project_id, number, title, "
            "plan_json, status, visibility, who_knows, created_at, "
            "updated_at, volume_id) VALUES (?, ?, 1, 'ch1', '{}', "
            "'PLANNED', 'VISIBLE', NULL, ?, ?, ?)",
            (cid, pid, now, now, vid),
        )
        # workflow_runs.workflow_id 需先在 workflows 落行（FK 约束）
        wf_id = new_id("wf")
        conn.execute(
            "INSERT INTO workflows (workflow_id, name, version, "
            "definition_json, created_at, updated_at) VALUES (?, 'wf', "
            "'v1', '{}', ?, ?)",
            (wf_id, now, now),
        )
        # workflow_runs.checkpoint_json 含 volume.arc_summary
        ck = json.dumps(
            {"volume": {"number": 1, "title": "星落青石", "arc_summary": arc}},
            ensure_ascii=False,
        )
        conn.execute(
            "INSERT INTO workflow_runs (run_id, workflow_id, chapter_id, "
            "status, current_node, checkpoint_json, error, retry_count, "
            "started_at, ended_at) VALUES (?, ?, ?, 'COMPLETED', NULL, "
            "?, NULL, 0, ?, ?)",
            (run_id, wf_id, cid, ck, now, now),
        )
        # 空壳 plot_event（description=NULL, introduced_chapter_id=NULL）
        conn.execute(
            "INSERT INTO plot_events (event_id, project_id, type, "
            "cause_json, effects_json, participants_json, location_id, "
            "time_json, status, introduced_chapter_id, visibility, "
            "who_knows, description) VALUES (?, ?, 'other', '[]', '[]', "
            "'[]', NULL, '{\"timeline_day\": 1, \"in_story_date\": null}', "
            "'planned', NULL, 'RESTRICTED', NULL, NULL)",
            (eid, pid),
        )
        # timeline_events 对应索引行（description=NULL）
        conn.execute(
            "INSERT INTO timeline_events (timeline_event_id, project_id, "
            "event_id, day_index, time_ref, description, visibility, "
            "who_knows) VALUES (?, ?, ?, 1, NULL, NULL, 'PUBLIC', NULL)",
            (tid, pid, eid),
        )
        # 正常事件（已有 description、已 commit、引入过 chapter）— 不应被覆盖
        normal_eid = new_id("event")
        normal_desc = "已写好的事件描述，不应被覆盖"
        conn.execute(
            "INSERT INTO plot_events (event_id, project_id, type, "
            "cause_json, effects_json, participants_json, location_id, "
            "time_json, status, introduced_chapter_id, visibility, "
            "who_knows, description) VALUES (?, ?, 'revelation', '[]', "
            "'[]', '[]', NULL, '{\"timeline_day\": 2}', 'recorded', "
            "?, 'RESTRICTED', NULL, ?)",
            (normal_eid, pid, cid, normal_desc),
        )
        # type='other' 但 status='recorded'（不应被当作空壳）
        committed_other = new_id("event")
        conn.execute(
            "INSERT INTO plot_events (event_id, project_id, type, "
            "cause_json, effects_json, participants_json, location_id, "
            "time_json, status, introduced_chapter_id, visibility, "
            "who_knows, description) VALUES (?, ?, 'other', '[]', '[]', "
            "'[]', NULL, '{\"timeline_day\": 3}', 'recorded', ?, "
            "'RESTRICTED', NULL, NULL)",
            (committed_other, pid, cid),
        )
        conn.commit()
    finally:
        conn.close()

    # 此时 apply_migrations(db_path, MIGRATIONS_DIR) 已记录 0020 为已应用；
    # _migrations 跳过 0020 → UPDATE 部分不会自动跑。
    # 拆出 0020 的 UPDATE 语句手工执行（模拟「首次执行 0020」语义）：
    # - volumes UPDATE：从 workflow_runs.checkpoint_json 反向写 volumes.arc_summary
    # - plot_events UPDATE：空壳 description 回填
    # - timeline_events UPDATE：对应索引行 description 回填
    # 这些 UPDATE 都用 WHERE 守卫，重跑幂等。
    update_sql = """
    UPDATE volumes
    SET arc_summary = (
        SELECT json_extract(wr.checkpoint_json, '$.volume.arc_summary')
        FROM workflow_runs AS wr
        JOIN chapters AS ch ON ch.chapter_id = wr.chapter_id
        WHERE ch.project_id = volumes.project_id
          AND json_extract(wr.checkpoint_json, '$.volume.arc_summary') IS NOT NULL
          AND trim(json_extract(wr.checkpoint_json, '$.volume.arc_summary')) != ''
          AND json_extract(wr.checkpoint_json, '$.volume.number') = volumes.number
        ORDER BY wr.started_at DESC
        LIMIT 1
    )
    WHERE EXISTS (
        SELECT 1
        FROM workflow_runs AS wr
        JOIN chapters AS ch ON ch.chapter_id = wr.chapter_id
        WHERE ch.project_id = volumes.project_id
          AND json_extract(wr.checkpoint_json, '$.volume.arc_summary') IS NOT NULL
          AND trim(json_extract(wr.checkpoint_json, '$.volume.arc_summary')) != ''
          AND json_extract(wr.checkpoint_json, '$.volume.number') = volumes.number
    );

    UPDATE plot_events
    SET description = (
        SELECT v.arc_summary
        FROM volumes AS v
        WHERE v.project_id = plot_events.project_id
          AND v.arc_summary IS NOT NULL
          AND trim(v.arc_summary) != ''
        ORDER BY v.number ASC
        LIMIT 1
    )
    WHERE type = 'other'
      AND status = 'planned'
      AND (description IS NULL OR trim(description) = '')
      AND introduced_chapter_id IS NULL
      AND EXISTS (
          SELECT 1
          FROM volumes AS v
          WHERE v.project_id = plot_events.project_id
            AND v.arc_summary IS NOT NULL
            AND trim(v.arc_summary) != ''
      );

    UPDATE timeline_events
    SET description = (
        SELECT v.arc_summary
        FROM plot_events AS pe
        JOIN volumes AS v
          ON v.project_id = pe.project_id
         AND v.arc_summary IS NOT NULL
         AND trim(v.arc_summary) != ''
        WHERE pe.event_id = timeline_events.event_id
        ORDER BY v.number ASC
        LIMIT 1
    )
    WHERE description IS NULL
      AND EXISTS (
          SELECT 1
          FROM plot_events AS pe
          JOIN volumes AS v
            ON v.project_id = pe.project_id
           AND v.arc_summary IS NOT NULL
           AND trim(v.arc_summary) != ''
          WHERE pe.event_id = timeline_events.event_id
      );
    """
    conn = get_connection(db_path)
    try:
        conn.executescript(update_sql)
        conn.commit()
    finally:
        conn.close()

    conn = get_connection(db_path)
    try:
        v_row = conn.execute(
            "SELECT arc_summary FROM volumes WHERE volume_id = ?", (vid,)
        ).fetchone()
        assert dict(v_row)["arc_summary"] == arc, (
            f"volumes.arc_summary 应被回填；实得 {dict(v_row)['arc_summary']!r}"
        )

        pe_row = conn.execute(
            "SELECT description FROM plot_events WHERE event_id = ?", (eid,)
        ).fetchone()
        assert dict(pe_row)["description"] == arc, (
            f"空壳 plot_events.description 应被回填；实得 {dict(pe_row)['description']!r}"
        )

        te_row = conn.execute(
            "SELECT description FROM timeline_events WHERE timeline_event_id = ?",
            (tid,),
        ).fetchone()
        assert dict(te_row)["description"] == arc, (
            f"对应 timeline_events.description 应被回填；实得 {dict(te_row)['description']!r}"
        )

        normal_row = conn.execute(
            "SELECT description FROM plot_events WHERE event_id = ?",
            (normal_eid,),
        ).fetchone()
        assert dict(normal_row)["description"] == normal_desc, (
            "正常事件 description 不应被覆盖"
        )

        committed_row = conn.execute(
            "SELECT description FROM plot_events WHERE event_id = ?",
            (committed_other,),
        ).fetchone()
        assert dict(committed_row)["description"] is None, (
            "type='other' 但 status='recorded' 的事件不视作空壳，"
            "description 应保留 NULL"
        )
    finally:
        conn.close()


def test_0020_idempotent_rerun_no_changes(tmp_path: Path):
    """V3.10 init 空壳修复：0020 重跑 SQL 不应改写已回填的行（幂等）。"""
    import json

    from packages.core.ids import new_id, now_iso

    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)

    pid = new_id("prj")
    vid = new_id("vol")
    eid = new_id("event")
    tid = new_id("tle")
    cid = new_id("ch")
    run_id = new_id("wfr")
    now = now_iso()
    arc = "回填后的 arc_summary"

    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, "
            "target_words, status, created_at, updated_at) VALUES "
            "(?, ?, NULL, NULL, NULL, 'ACTIVE', ?, ?)",
            (pid, "p", now, now),
        )
        conn.execute(
            "INSERT INTO volumes (volume_id, project_id, number, title, "
            "status, terminal_snapshot_json, created_at, updated_at) "
            "VALUES (?, ?, 1, 'vol', 'active', NULL, ?, ?)",
            (vid, pid, now, now),
        )
        conn.execute(
            "INSERT INTO chapters (chapter_id, project_id, number, title, "
            "plan_json, status, visibility, who_knows, created_at, "
            "updated_at, volume_id) VALUES (?, ?, 1, 'ch1', '{}', "
            "'PLANNED', 'VISIBLE', NULL, ?, ?, ?)",
            (cid, pid, now, now, vid),
        )
        wf_id = new_id("wf")
        conn.execute(
            "INSERT INTO workflows (workflow_id, name, version, "
            "definition_json, created_at, updated_at) VALUES (?, 'wf', "
            "'v1', '{}', ?, ?)",
            (wf_id, now, now),
        )
        ck = json.dumps(
            {"volume": {"number": 1, "title": "vol", "arc_summary": arc}},
            ensure_ascii=False,
        )
        conn.execute(
            "INSERT INTO workflow_runs (run_id, workflow_id, chapter_id, "
            "status, current_node, checkpoint_json, error, retry_count, "
            "started_at, ended_at) VALUES (?, ?, ?, 'COMPLETED', NULL, "
            "?, NULL, 0, ?, ?)",
            (run_id, wf_id, cid, ck, now, now),
        )
        conn.execute(
            "INSERT INTO plot_events (event_id, project_id, type, "
            "cause_json, effects_json, participants_json, location_id, "
            "time_json, status, introduced_chapter_id, visibility, "
            "who_knows, description) VALUES (?, ?, 'other', '[]', '[]', "
            "'[]', NULL, '{\"timeline_day\": 1, \"in_story_date\": null}', "
            "'planned', NULL, 'RESTRICTED', NULL, NULL)",
            (eid, pid),
        )
        conn.execute(
            "INSERT INTO timeline_events (timeline_event_id, project_id, "
            "event_id, day_index, time_ref, description, visibility, "
            "who_knows) VALUES (?, ?, ?, 1, NULL, NULL, 'PUBLIC', NULL)",
            (tid, pid, eid),
        )
        conn.commit()
    finally:
        conn.close()

    # 0020 的 UPDATE 部分（不含 ALTER TABLE——apply_migrations 已记录 0020，
    # _migrations 跳过 0020 → 重跑文件会先 ALTER 报 duplicate column）。
    # 直接 exec UPDATE 部分验证幂等。
    update_sql = """
    UPDATE volumes
    SET arc_summary = (
        SELECT json_extract(wr.checkpoint_json, '$.volume.arc_summary')
        FROM workflow_runs AS wr
        JOIN chapters AS ch ON ch.chapter_id = wr.chapter_id
        WHERE ch.project_id = volumes.project_id
          AND json_extract(wr.checkpoint_json, '$.volume.arc_summary') IS NOT NULL
          AND trim(json_extract(wr.checkpoint_json, '$.volume.arc_summary')) != ''
          AND json_extract(wr.checkpoint_json, '$.volume.number') = volumes.number
        ORDER BY wr.started_at DESC
        LIMIT 1
    )
    WHERE EXISTS (
        SELECT 1
        FROM workflow_runs AS wr
        JOIN chapters AS ch ON ch.chapter_id = wr.chapter_id
        WHERE ch.project_id = volumes.project_id
          AND json_extract(wr.checkpoint_json, '$.volume.arc_summary') IS NOT NULL
          AND trim(json_extract(wr.checkpoint_json, '$.volume.arc_summary')) != ''
          AND json_extract(wr.checkpoint_json, '$.volume.number') = volumes.number
    );

    UPDATE plot_events
    SET description = (
        SELECT v.arc_summary
        FROM volumes AS v
        WHERE v.project_id = plot_events.project_id
          AND v.arc_summary IS NOT NULL
          AND trim(v.arc_summary) != ''
        ORDER BY v.number ASC
        LIMIT 1
    )
    WHERE type = 'other'
      AND status = 'planned'
      AND (description IS NULL OR trim(description) = '')
      AND introduced_chapter_id IS NULL
      AND EXISTS (
          SELECT 1
          FROM volumes AS v
          WHERE v.project_id = plot_events.project_id
            AND v.arc_summary IS NOT NULL
            AND trim(v.arc_summary) != ''
      );

    UPDATE timeline_events
    SET description = (
        SELECT v.arc_summary
        FROM plot_events AS pe
        JOIN volumes AS v
          ON v.project_id = pe.project_id
         AND v.arc_summary IS NOT NULL
         AND trim(v.arc_summary) != ''
        WHERE pe.event_id = timeline_events.event_id
        ORDER BY v.number ASC
        LIMIT 1
    )
    WHERE description IS NULL
      AND EXISTS (
          SELECT 1
          FROM plot_events AS pe
          JOIN volumes AS v
            ON v.project_id = pe.project_id
           AND v.arc_summary IS NOT NULL
           AND trim(v.arc_summary) != ''
          WHERE pe.event_id = timeline_events.event_id
      );
    """
    # 第一次跑
    conn = get_connection(db_path)
    try:
        conn.executescript(update_sql)
        conn.commit()
    finally:
        conn.close()

    # 第二次跑：应当影响 0 行（WHERE 条件已不再匹配）
    conn = get_connection(db_path)
    try:
        before_v = conn.execute(
            "SELECT arc_summary FROM volumes WHERE volume_id = ?", (vid,)
        ).fetchone()["arc_summary"]
        before_pe = conn.execute(
            "SELECT description FROM plot_events WHERE event_id = ?", (eid,)
        ).fetchone()["description"]
        before_te = conn.execute(
            "SELECT description FROM timeline_events WHERE timeline_event_id = ?",
            (tid,),
        ).fetchone()["description"]
    finally:
        conn.close()

    conn = get_connection(db_path)
    try:
        conn.executescript(update_sql)
        conn.commit()
    finally:
        conn.close()

    conn = get_connection(db_path)
    try:
        after_v = conn.execute(
            "SELECT arc_summary FROM volumes WHERE volume_id = ?", (vid,)
        ).fetchone()["arc_summary"]
        after_pe = conn.execute(
            "SELECT description FROM plot_events WHERE event_id = ?", (eid,)
        ).fetchone()["description"]
        after_te = conn.execute(
            "SELECT description FROM timeline_events WHERE timeline_event_id = ?",
            (tid,),
        ).fetchone()["description"]
    finally:
        conn.close()

    assert after_v == before_v == arc
    assert after_pe == before_pe == arc
    assert after_te == before_te == arc


# ---------------------------------------------------------------------------
# 2026-09-26：0030_commits_rollback_of_project_scope.sql 专项回归（R-1）
# ---------------------------------------------------------------------------


def test_0030_rollback_of_index_is_project_scoped(tmp_path: Path):
    """0030 把 idx_commits_rollback_of 改为项目域 (project_id, rollback_of)。

    - 索引存在、UNIQUE、列序 (project_id, rollback_of)、部分索引（WHERE rollback_of
      IS NOT NULL）；
    - 「同一 commit 至多被回滚一次」约束力在**项目内**保持：同 project 两行同
      rollback_of → IntegrityError；
    - 跨项目同 rollback_of 放行（R-1 场景：各项目对各自 commit 的回滚记录共存）。
    """
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    now = "2026-09-26T00:00:00+00:00"
    conn = get_connection(db_path)
    try:
        # 索引形态
        idx = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND name='idx_commits_rollback_of'"
        ).fetchone()
        assert idx is not None, "0030 后 idx_commits_rollback_of 应存在"
        sql = idx["sql"] or ""
        assert "project_id" in sql and "rollback_of" in sql, sql
        assert "unique" in sql.lower(), sql

        # 两项目 + 各自 commits（同 rollback_of 值）
        for pid_suffix in ("p1", "p2"):
            conn.execute(
                "INSERT INTO projects (project_id, name, status, created_at, "
                "updated_at) VALUES (?, ?, 'ACTIVE', ?, ?)",
                (f"prj_{pid_suffix}", pid_suffix, now, now),
            )
            conn.execute(
                "INSERT INTO branches (branch_id, project_id, name, "
                "base_state_version, status, created_at) VALUES "
                "(?, ?, 'main', 0, 'ACTIVE', ?)",
                (f"br_{pid_suffix}", f"prj_{pid_suffix}", now),
            )
            conn.execute(
                "INSERT INTO chapters (chapter_id, project_id, number, title, "
                "plan_json, status, created_at, updated_at) VALUES "
                "(?, ?, 1, 'ch', '{}', 'COMMITTED', ?, ?)",
                (f"ch_{pid_suffix}", f"prj_{pid_suffix}", now, now),
            )
            conn.execute(
                "INSERT INTO state_deltas (delta_id, chapter_id, workflow_run_id, "
                "previous_state_version, delta_version, schema_version, payload_json, "
                "status, supersedes, created_by, created_at) VALUES "
                "(?, ?, 'wfr', 0, 1, 'state-delta-v0', '[]', 'applied', NULL, "
                "'tester', ?)",
                (f"dlt_{pid_suffix}", f"ch_{pid_suffix}", now),
            )
            conn.execute(
                "INSERT INTO commits (commit_id, project_id, branch_id, chapter_id, "
                "previous_state_version, resulting_state_version, delta_id, "
                "validation_json, author_approval_json, timestamp, workflow_run_id) "
                "VALUES (?, ?, ?, ?, 0, 1, ?, '{}', '{}', ?, 'wfr')",
                (
                    f"cmt_target_{pid_suffix}", f"prj_{pid_suffix}",
                    f"br_{pid_suffix}", f"ch_{pid_suffix}",
                    f"dlt_{pid_suffix}", now,
                ),
            )
        conn.commit()

        # 项目 1 内正常回滚一行（rollback_of=cmt_target_p1）→ 成功
        conn.execute(
            "INSERT INTO commits (commit_id, project_id, branch_id, chapter_id, "
            "previous_state_version, resulting_state_version, delta_id, "
            "validation_json, author_approval_json, timestamp, workflow_run_id, "
            "rollback_of) VALUES "
            "('cmt_rb_p1', 'prj_p1', 'br_p1', 'ch_p1', 1, 2, 'dlt_p1', '{}', '{}', "
            "?, 'wfr', 'cmt_target_p1')",
            (now,),
        )
        # 跨项目同值 rollback_of（prj_p2 行 rollback_of 也叫 cmt_target_p1…… 形态
        # 上用同一字符串演示跨项目共存）→ 放行
        conn.execute(
            "INSERT INTO commits (commit_id, project_id, branch_id, chapter_id, "
            "previous_state_version, resulting_state_version, delta_id, "
            "validation_json, author_approval_json, timestamp, workflow_run_id, "
            "rollback_of) VALUES "
            "('cmt_rb_p2', 'prj_p2', 'br_p2', 'ch_p2', 1, 2, 'dlt_p2', '{}', '{}', "
            "?, 'wfr', 'cmt_target_p1')",
            (now,),
        )
        conn.commit()
        # 项目内第二次回滚同一 commit（同 project 同 rollback_of）→ 拦（约束力保持）
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO commits (commit_id, project_id, branch_id, chapter_id, "
                "previous_state_version, resulting_state_version, delta_id, "
                "validation_json, author_approval_json, timestamp, workflow_run_id, "
                "rollback_of) VALUES "
                "('cmt_rb_p1b', 'prj_p1', 'br_p1', 'ch_p1', 2, 3, 'dlt_p1', '{}', "
                "'{}', ?, 'wfr', 'cmt_target_p1')",
                (now,),
            )
    finally:
        conn.close()


# ⚠️ 2026-10-24 瘦身：原 ``test_0030_rollback_of_migration_is_idempotent`` 已并入参数化的
# ``test_single_migration_is_idempotent``（参数 id = ``0030``）
# ⇒ 八条「单迁移幂等」共用一条断言（迁移号进参数 id ⇒ 失败仍能点名）。


# ---------------------------------------------------------------------------
# 2026-10-14：0031_project_fast_mode.sql 专项回归
# ---------------------------------------------------------------------------


# ⚠️ 2026-10-24 瘦身：原 ``test_0031_fast_mode_column_exists_and_nullable``
# 已并入参数化的 ``test_project_nullable_column_added_by_migration``
# （参数 id = ``0031_fast_mode``）⇒ 与 0023 / 0029 同款可空列范式共用一条断言。


# ⚠️ 2026-10-24 瘦身：原 ``test_0031_fast_mode_migration_is_idempotent`` 已并入参数化的
# ``test_single_migration_is_idempotent``（参数 id = ``0031``）
# ⇒ 八条「单迁移幂等」共用一条断言（迁移号进参数 id ⇒ 失败仍能点名）。


def test_0031_fast_mode_does_not_touch_existing_rows(tmp_path: Path):
    """add-only + 无回填：升级前建好的项目行回读 fast_mode 为 NULL ⇒ 老项目
    行为逐字不变（闸门照常，快通道默认关）。"""
    db_path = _fresh_db(tmp_path)
    # 先只跑 0030 及之前的部分（模拟存量库），再补跑 0031。
    migrations_dir = tmp_path / "mig_pre"
    migrations_dir.mkdir()
    for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if sql_file.name.startswith("0031"):
            continue
        (migrations_dir / sql_file.name).write_text(
            sql_file.read_text(encoding="utf-8"), encoding="utf-8",
        )
    apply_migrations(db_path, migrations_dir)

    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO projects (project_id, name, premise, genre, target_words, "
            "status, created_at, updated_at) VALUES "
            "('prj_pre0031', '存量项目', NULL, NULL, NULL, 'ACTIVE', 't', 't')"
        )
        conn.commit()
    finally:
        conn.close()

    # 补跑 0031
    apply_migrations(db_path, MIGRATIONS_DIR)

    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT fast_mode FROM projects WHERE project_id = ?",
            ("prj_pre0031",),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None, "存量项目行被 0031 破坏"
    assert row["fast_mode"] is None, "0031 不得回填：存量行 fast_mode 必须仍为 NULL"


def test_0031_fast_mode_roundtrips_1_and_0(tmp_path: Path):
    """列能存 1/0（作者显式开/关），且 NULL 与 0 语义可区分。"""
    db_path = _fresh_db(tmp_path)
    apply_migrations(db_path, MIGRATIONS_DIR)
    conn = get_connection(db_path)
    try:
        for pid in ("prj_fm_on", "prj_fm_off"):
            conn.execute(
                "INSERT INTO projects (project_id, name, premise, genre, target_words, "
                "status, created_at, updated_at) VALUES (?, 'p', NULL, NULL, NULL, "
                "'ACTIVE', 't', 't')",
                (pid,),
            )
        conn.execute("UPDATE projects SET fast_mode = 1 WHERE project_id = 'prj_fm_on'")
        conn.execute("UPDATE projects SET fast_mode = 0 WHERE project_id = 'prj_fm_off'")
        conn.commit()
        rows = {
            r["project_id"]: r["fast_mode"]
            for r in conn.execute("SELECT project_id, fast_mode FROM projects").fetchall()
        }
    finally:
        conn.close()
    assert rows["prj_fm_on"] == 1
    assert rows["prj_fm_off"] == 0, "显式关闭必须落 0 而不是 NULL（否则与「未设置」同形）"
    assert rows["prj_fm_on"] is not None


# ---------------------------------------------------------------------------
# 2c. 0038：chapters(project_id, number) 唯一约束 + 存量重号防御
# ---------------------------------------------------------------------------


def test_0038_chapters_project_number_unique_renumbers_legacy_duplicates(
    tmp_path: Path,
):
    """C-28：存量重号必须先被**确定序重编号**，否则 UNIQUE INDEX 建不出来。

    构造（0038 之前的库）：
    - 同项目 A：number=1 两行（created_at 分别 t1 / t2）+ 既有 number=5 一行；
    - 项目 B：number=1 一行（不同项目同号**合法**）。

    期望（跑完整迁移链后）：
    - 迁移成功（若直接建唯一索引会 UNIQUE constraint failed ⇒ 本用例红在迁移抛错）；
    - 首行（created_at 更早的 ch_a_keep）保留 number=1；
    - 重号行被改到 ``max(5)+1 = 6``（新号不撞既有号）；
    - 项目 B 的 number=1 不受影响（分组键含 project_id）；
    - 重编号**不碰内容列**（title 逐字保留）；
    - 唯一索引真的生效：同 project 同 number 再插一行 ⇒ IntegrityError。
    """
    db_path = _fresh_db(tmp_path)
    # 模拟 0038 之前的库：拷全部迁移但排除 0038
    migrations_dir = tmp_path / "mig_pre_0038"
    migrations_dir.mkdir()
    for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if sql_file.name.startswith("0038"):
            continue
        (migrations_dir / sql_file.name).write_text(
            sql_file.read_text(encoding="utf-8"), encoding="utf-8",
        )
    apply_migrations(db_path, migrations_dir)

    conn = get_connection(db_path)
    try:
        for pid in ("prj_dup_a", "prj_dup_b"):
            conn.execute(
                "INSERT INTO projects (project_id, name, status, created_at, updated_at) "
                "VALUES (?, 'p', 'ACTIVE', 't', 't')",
                (pid,),
            )
        conn.executemany(
            "INSERT INTO chapters (chapter_id, project_id, number, title, status, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, 'PLANNED', ?, ?)",
            [
                # A：同号两行（首行是 created_at 更早的 ch_a_keep）
                ("ch_a_keep", "prj_dup_a", 1, "保留原名", "t1", "t1"),
                ("ch_a_dup", "prj_dup_a", 1, "重号标题不得改", "t2", "t2"),
                # A：既有最大号 5（重号行必须排到它后面）
                ("ch_a_five", "prj_dup_a", 5, "第五章", "t3", "t3"),
                # B：不同项目同号 1，合法
                ("ch_b_one", "prj_dup_b", 1, "B 第一章", "t1", "t1"),
            ],
        )
        conn.commit()
    finally:
        conn.close()

    # 跑完整迁移链（含 0038）
    apply_migrations(db_path, MIGRATIONS_DIR)

    conn = get_connection(db_path)
    try:
        rows = {
            r["chapter_id"]: dict(r)
            for r in conn.execute(
                "SELECT chapter_id, project_id, number, title FROM chapters"
            ).fetchall()
        }
        indexes = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'chapters'"
            ).fetchall()
        }
    finally:
        conn.close()

    assert "idx_chapters_project_number_unique" in indexes, indexes
    assert rows["ch_a_keep"]["number"] == 1, "组内首行（created_at 更早）必须保留原号"
    assert rows["ch_a_dup"]["number"] == 6, "重号行应改到该项目 max(number)+1"
    assert rows["ch_a_dup"]["title"] == "重号标题不得改", "只改 number，内容列逐字保留"
    assert rows["ch_a_five"]["number"] == 5, "既有号不得被重编号波及"
    assert rows["ch_b_one"]["number"] == 1, "不同项目同号合法，分组键必须含 project_id"

    # 唯一索引生效：同 project 同 number 再插一行 ⇒ IntegrityError
    conn = get_connection(db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO chapters (chapter_id, project_id, number, title, status, "
                "created_at, updated_at) "
                "VALUES ('ch_a_new', 'prj_dup_a', 1, '撞号', 'PLANNED', 't9', 't9')"
            )
        conn.rollback()
    finally:
        conn.close()
