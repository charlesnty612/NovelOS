"""chapter_review 的纯取数与投影 helper（2026-11-25 R1 拆包）。

**边界**：本模块只承载无状态 helper，不承载任何 ``WorkflowNode`` 节点函数。
所有节点（``_basic_checks_node`` / ``_critic_review_node`` / ``_deep_review_node`` /
``_author_review_node`` / ``_mark_reviewed_node``）与 ``WORKFLOW`` 定义留在
:mod:`packages.workflows.chapter_review.pipeline` 门面——因为测试对门面做
``monkeypatch.setattr(pipeline, "run_agent" / "get_connection" / "verify_chapter" / ...)``，
节点必须经门面全局名解析才能让补丁生效（AGENTS 硬规则 1「拆前先 grep」）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from typing import Any

from packages.core.db import is_missing_schema_error
from packages.core.genre.consumers import critic_rubric, forbidden_words
from packages.core.genre.service import GenrePackService
from packages.core.skill.consumers import build_skills_segment, collect_skill_checks
from packages.core.skill.service import SkillService

_log = logging.getLogger(__name__)

# V3.9 批次 4.2：critic 建议去重——归一化（去首尾空白 + 内部空白折叠为单空格）后
# sha1 前 12 位。已采纳进 revision_note 的建议 hash 记在 plan_json.suggested_hashes，
# 下一轮 critic 报告里同 hash 的 issue 直接过滤，避免「每轮重写后再生再推荐」的放大。
_SUGGESTED_HASH_LIMIT = 50
# V3.9 批次 5 / F-3：settings_digest 的 world_rules 注入上限——改造前为「全量无上限」
# （规则多的项目会把 prompt 撑大且无边界）；条数 cap + 单条 statement 字符 cap，
# 与批次 2A 给 builders 加的 *_CAP / *_PER_CHARS 同风格（见 builders_common）。
# 取数排序仍为 world_rule_id ASC（确定性稳定序，cap 前后同一批规则）。
_WORLD_RULES_CAP = 20
_WORLD_RULE_STATEMENT_MAX_CHARS = 500
_WORLD_RULE_TRUNCATED_SUFFIX = "…（已截断）"

#: 角色 core_json 的**现行五键**契约（``project_init/_normalize_characters`` 与
#: ``apps/web/src/pages/bible/CharacterTab.tsx`` 的 ``CORE_FIELDS`` 一致）。
#: 顺序 = 摘要里的呈现顺序（从「是什么人」到「要什么」到「挡在哪」）。
_CORE_ONE_LINE_KEYS = ("distinctive_trait", "goal", "motivation", "conflict")

#: 角色 core_json 单条摘要的字符 cap（与 world_rule 同一量级，防 digest 膨胀）
_CORE_ONE_LINE_MAX_CHARS = 200


def _collect_genre_review_data(db_path: str, project_id: str) -> dict[str, Any]:
    """题材库 P2 读侧投影：**一次**读项目绑定题材包，供本节点两处消费。

    - ``forbidden_words``：``style_constraints.forbidden_words`` → basic_checks 的
      题材禁词确定性扫描（``[GENRE-FORBIDDEN-WORD] <词> ×N``，warning 级）；
    - ``rubric``：``critic_rubric`` → ``genre_rubric`` 段（critic / deep_review 共享，
      经 ``review_inputs`` 下传）；未声明 / 无法投影 → ``None``。

    全部容错：未绑定 / payload 非法 / 读库异常（含迁移未跑的极老库）→ 空投影
    （``{"forbidden_words": [], "rubric": None}``），评审路径零行为变化。
    """

    empty: dict[str, Any] = {"forbidden_words": [], "rubric": None}
    if not project_id:
        return empty
    try:
        binding = GenrePackService(db_path).get_project_binding(project_id)
    except Exception as exc:  # noqa: BLE001 —— 题材包读失败不阻断评审
        _log.warning(
            "chapter_review.genre_pack read failed: project_id=%s err=%s", project_id, exc,
        )
        return empty
    if not binding or not binding.get("bound"):
        return empty
    payload = ((binding.get("pack") or {}).get("payload")) or {}
    return {
        "forbidden_words": forbidden_words(payload),
        "rubric": critic_rubric(payload),
    }


def _collect_skill_review_data(db_path: str, project_id: str) -> dict[str, Any]:
    """内部消费外部 skill：**一次**读项目绑定 skill，供评审侧两处消费。

    - ``skills``：注入 critic / deep_review payload 的**独立新段**（按
      ``applies_to`` 过滤——不含 ``critic`` / ``deep_reviewer`` 的 skill 不注入；
      未绑定 / 无适用 → ``None`` ⇒ 调用方不写该键）；
    - ``checks``：适用于评审环节的**检查项**（确定性字面扫描用）——命中恒
      warning，只进 ``review_report.warnings[]``（**旁路通道**）。

    ⚠️ **降级范围（收窄）**：只有「缺表 / 缺列」（0032 未跑的极老库）才降级为「未绑定」；
    ``database is locked`` / ``disk I/O error`` / ``malformed`` 等**运行时故障一律上抛**
    ——静默丢 skill 等于「作者以为手艺生效、评审却没带，且零告警」（与题材包读取
    收窄同款理由）。非 DB 失败（路径类型错等）才降级，并**必带 warning 日志**
    （降级不静默）。

    ⚠️ **检查项绝不走 ``scan_ai_patterns``**：那条通道会自动进 ``quality_reports``
    与提交门禁（AGENTS.md 硬规则 4 的 severity 矩阵），而 skill 检查是**作者声明的
    检查项**、不是软件层的质量判定 ⇒ 只走 warnings 旁路，rule_id 恒 ``SKILL-*``
    （该命名空间不在任何后果表内 ⇒ 即使将来误入 errors 也只会「表外 rule_id ⇒
    硬停交人工」）。
    """
    empty: dict[str, Any] = {"skills": None, "checks": []}
    if not project_id:
        return empty
    try:
        bound = SkillService(db_path).list_project_skills(project_id)
    except sqlite3.OperationalError as exc:
        # 缺表 / 缺列 ⇒ 视为未绑定（不阻断评审）；锁 / I/O / 损坏 ⇒ 上抛。
        if not is_missing_schema_error(exc):
            raise
        return empty
    except sqlite3.Error:
        # 其它 sqlite 故障（malformed / 只读 / 磁盘满）**上抛**——降级会掩盖真故障。
        raise
    except Exception as exc:  # noqa: BLE001 —— 非 DB 失败（路径类型错等）→ 降级 + 留痕
        _log.warning(
            "chapter_review.skill read failed: project_id=%s err=%s", project_id, exc,
        )
        return empty
    if not bound:
        return empty
    rows = [
        {
            "skill_id": s.get("skill_id"),
            "name": s.get("name"),
            "version": s.get("version"),
            "payload": s.get("payload") or {},
        }
        for s in bound
    ]
    segment = build_skills_segment(rows, ("critic", "deep_reviewer"))
    checks = collect_skill_checks(rows, ("critic", "deep_reviewer"))
    return {"skills": segment, "checks": checks}


def _parse_plan_json(raw: Any) -> dict[str, Any]:
    """chapters.plan_json（JSON 字符串 / 已是 dict）→ dict；非法 / 非 dict → ``{}``。

    与 :func:`_safe_load_json`（chapter_plan）同口径，不抛错（fail-soft）。
    """
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _normalize_suggestion(text: Any) -> str:
    """建议文本归一化：去首尾空白 + 内部连续空白折叠为单空格。"""
    return re.sub(r"\s+", " ", str(text or "").strip())


def _suggestion_hash(text: Any) -> str:
    """建议文本的归一化 hash（sha1 前 12 位十六进制）。

    写入（``_mark_reviewed_node`` 落 ``plan_json.suggested_hashes``）与过滤
    （``_critic_review_node`` 丢弃重复 issue）必须走同一函数，保证口径一致。
    """
    normalized = _normalize_suggestion(text)
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:12]


def _merge_suggested_hashes(existing: Any, note: str) -> list[str]:
    """把 note 的逐行 hash 并入已有列表（去重、保持出现顺序、尾部截断到上限）。

    逐行口径与前端「按建议修改」的组装方式对齐：ApprovalCard 把勾选的 critic
    suggestion 以 ``\\n`` 连接后作为 note 下发，故每行即一条被采纳的建议。
    自由文本行也会被 hash——同文本再次被 critic 提出时同样视为「已建议过」。
    """
    hashes: list[str] = [
        h for h in (existing if isinstance(existing, list) else []) if isinstance(h, str) and h
    ]
    for line in str(note or "").splitlines():
        if not _normalize_suggestion(line):
            continue
        h = _suggestion_hash(line)
        if h not in hashes:
            hashes.append(h)
    return hashes[-_SUGGESTED_HASH_LIMIT:]


def _read_suggested_hashes(plan: dict[str, Any]) -> list[str]:
    raw = plan.get("suggested_hashes")
    return [h for h in (raw if isinstance(raw, list) else []) if isinstance(h, str) and h]


def _clip_world_rule_statement(statement: Any) -> str:
    """world_rule.statement 的单条字符 cap（V3.9 批次 5 / F-3）。

    非字符串 → ``""``；超 ``_WORLD_RULE_STATEMENT_MAX_CHARS`` → 截断并追加标记，
    保证单条规则注入 prompt 的长度有界。
    """
    if not isinstance(statement, str):
        return ""
    if len(statement) <= _WORLD_RULE_STATEMENT_MAX_CHARS:
        return statement
    return statement[:_WORLD_RULE_STATEMENT_MAX_CHARS] + _WORLD_RULE_TRUNCATED_SUFFIX


def _core_one_line(core: dict[str, Any]) -> str:
    """把角色 ``core_json`` 压成一句话摘要 —— **OOC 审查的判据**。

    ⚠️ **2026-10-16 批次十一修复的正是「判据恒空」**。此前这里读的是**顶层**
    ``core_json.one_line`` / ``.statement``，而全仓 ``"one_line"`` 只有 4 处、
    **全部是读取或构造**——三个 ``core_json`` 写入方（``project_init`` /
    ``domain.character.service`` / ``story_state.write_through``）都只产现行五键，
    没有任何生产方写顶层键。⇒ ``critic-v1.md`` 规则 6「设定一致性（OOC）审查」
    对所有经 UI / project_init 创建的角色**结构性失明**，作者看到的是「审过了」
    而题材/人物约束其实一条都没进去。

    为什么一直没被发现：``tests/workflow/test_chapter_review_settings_digest.py``
    的夹具**用的就是** ``{"one_line": ...}`` 这个没有任何生产方会产出的形状 ⇒
    绿灯靠虚构成立（同 AGENTS 坑区「夹具抄形状」的**反向姊妹形状**：
    此处是夹具**凭空发明**了形状）。

    改法：按现行五键拼摘要；``relationships`` 渲染成「与 X：<描述>」；
    **保留旧顶层形状兜底**（导入 / 历史数据可能有）。
    """
    parts: list[str] = []
    for key in _CORE_ONE_LINE_KEYS:
        v = core.get(key)
        if isinstance(v, str) and v.strip():
            parts.append(v.strip())
    rels = core.get("relationships")
    if isinstance(rels, list):
        for rel in rels[:3]:  # 只取前 3 条关系，摘要有界
            if not isinstance(rel, dict):
                continue
            to_name = rel.get("to_name")
            desc = rel.get("one_line") or rel.get("relation_type")
            if isinstance(to_name, str) and to_name.strip() and isinstance(desc, str) and desc.strip():
                parts.append(f"与{to_name.strip()}：{desc.strip()}")
    if parts:
        line = "；".join(parts)
        if len(line) > _CORE_ONE_LINE_MAX_CHARS:
            return line[:_CORE_ONE_LINE_MAX_CHARS]
        return line

    # 兜底：旧形状（顶层 one_line / statement）
    for legacy_key in ("one_line", "statement"):
        v = core.get(legacy_key)
        if isinstance(v, str) and v.strip():
            return v.strip()[:_CORE_ONE_LINE_MAX_CHARS]
    return ""


__all__ = [
    "_CORE_ONE_LINE_KEYS",
    "_CORE_ONE_LINE_MAX_CHARS",
    "_SUGGESTED_HASH_LIMIT",
    "_WORLD_RULE_STATEMENT_MAX_CHARS",
    "_WORLD_RULES_CAP",
    "_WORLD_RULE_TRUNCATED_SUFFIX",
    "_clip_world_rule_statement",
    "_collect_genre_review_data",
    "_collect_skill_review_data",
    "_core_one_line",
    "_merge_suggested_hashes",
    "_normalize_suggestion",
    "_parse_plan_json",
    "_read_suggested_hashes",
    "_suggestion_hash",
]
