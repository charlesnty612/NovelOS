"""共享工具 / 题材包注入 / peek 预读（拆分自 builders_common.py，2026-09-13 V4.0）。

- 基础常量与工具：``_parse_json`` / ``_estimate_tokens`` / ``_attach_assembly_meta`` /
  ``_row_to_project`` / ``_row_to_chapter`` / ``_latest_draft`` / ``_chapter_project_id`` /
  ``_safe_copy``；
- 题材库 P1a/P1b：``_genre_pack_excerpt`` 注入段（director / scene_planner / writer 三 consumer）；
- 内部消费外部 skill（0032）：``_skill_excerpt`` 注入段（5 个 consumer：
  director / scene_planner / writer / critic / deep_reviewer）；
- peek 预读（V3.9 批次 2.3）：缓存键预判 + uncached 装配共用的「1 连接 1 条 JOIN」轻查询，
  含 ``state_version`` / 题材包指纹 / **绑定 skill 指纹** / active canon / word_band 原文各维度。

本模块是包内最底层（不 import 兄弟子模块）；既有引用仍经包门面
``packages.core.context_engine.builders_common``（全量再导出）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

from packages.core.db import is_missing_schema_error
from packages.core.skill.consumers import (
    build_skills_segment,
    skill_applies_to,
    skill_block,
)

from ..budget import (
    allocate_entries,
    allocation_meta,
    build_payload_entries,
    enforcement_enabled,
)
from ..forbidden_words import DEFAULT_FORBIDDEN_WORDS

_log = logging.getLogger(__name__)


def get_connection(db_path: str | Path) -> sqlite3.Connection:
    """连接工厂：按名向包门面解析 ``get_connection``（保留既有 monkeypatch 补丁点）。

    拆分前 ``builders_common`` 模块直接绑定 ``packages.core.db.get_connection``；
    ``tests/unit/test_context_peek_convergence.py`` 依此在**模块属性**上做连接计数 /
    SQL trace 探针（``_COUNTER_MODULES`` + ``monkeypatch.setattr(bc_mod,
    "get_connection", ...)``）。拆分后本模块成了子模块，若在此静态绑定，探针会打到
    门面属性而实际调用绕过它（连接计数恒 0、trace 为空）。故此处每次调用现取门面
    属性：未打补丁时得到的仍是 ``packages.core.db.get_connection``（行为零变化），
    打补丁时与拆分前逐字同效。

    注：门面 ``builders_common.get_connection`` 再导出的**是 ``packages.core.db``
    原函数**（非本函数）；本函数只在包内被 peek / 尾段取数调用。
    """
    from . import get_connection as _facade_get_connection

    return _facade_get_connection(db_path)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


# V3.9 批次 5.1 收尾：与 wordcount.DEFAULT_TARGET_WORD_COUNT 收敛同值（3000）。
# 旧值 2200（PRD §124 番茄 2000-2500 中点）与管线层 docstring 承诺的 3000 长期
# 矛盾（三处口径缺陷）；番茄带差异由 projects.word_band_json 项目级配置承载，
# 装配层默认值只管「未配置时的兜底」，统一为 3000。
_DEFAULT_TARGET_WORD_COUNT = 3000

_DEFAULT_STYLE_CONSTRAINTS = {
    "language": "zh-Hans",
    "pov": "third_limited",
    "dialogue_ratio": 0.4,
    # 2026-11-25 S2：禁词来源单点（`core/context_engine/forbidden_words.py`）。
    # 此前本处与 planner_input / polisher 三份字面值互不相同，模型在不同阶段
    # 收到不同硬约束——统一为并集，改一处即改全链。
    "forbidden_words": list(DEFAULT_FORBIDDEN_WORDS),
}


def _parse_json(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------------------------
# V3.9 批次 2.1：全局 token 预算兜底（只告警不阻断）
# ---------------------------------------------------------------------------

# 装配结果全局预算上限（token）；与 preview.py 的展示口径同源
# （``preview._TOKEN_BUDGET`` 直接引用本常量，避免两处各写 8000 后漂移）。
_ASSEMBLY_TOKEN_BUDGET = 8000
# 粗略 token 估算除数：4 字节 ≈ 1 token（中文场景保守近似，与 preview 同款）。
_TOKEN_DIVISOR = 4

# 超预算告警的**稳定标识**（2026-10-15 批次六 G9 接线）。
#
# 为什么需要一个常量：这条 warning 是 ``token_budget_exceeded`` 全仓**唯一的生产消费方**
# （此前该标记只被自己的单测读到——「数据源存在 ≠ 已进装配」的典型）。判别它的测试与
# 突变验证都按这串字面量 grep／匹配；写成常量后，标识只有一个改处，且 ruff 的
# F401 类「定义未用」不会误伤（日志消息里以 %s 引用）。
_ASSEMBLY_BUDGET_WARN_TAG = "context_engine.assembly_token_budget exceeded"


def _estimate_tokens(value: Any) -> int:
    """粗略 token 估算：``len(json.dumps(value, ensure_ascii=False)) // 4``，至少 1。

    V3.9 批次 2.1：由本函数单点提供口径，``preview._token_estimate`` 与
    ``_assembly_meta.estimate_tokens`` 都引用它（展示 / 装配告警不再各算一套）。
    不可序列化 → 退回 ``str(value)``，不抛错。
    """
    try:
        serialized = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        serialized = str(value)
    return max(1, len(serialized) // _TOKEN_DIVISOR)


def _attach_assembly_meta(
    payload: dict[str, Any], *, summary_truncated: bool | None = None,
) -> dict[str, Any]:
    """就地写入 ``_assembly_meta`` 后返回 payload（各装配路径末尾单点调用）。

    字段（下划线前缀 = 非注入侧契约：调用方 / 前端不得当作 prompt 内容消费）：
    - ``estimate_tokens``：对 payload 本体（不含 ``_assembly_meta`` 自身）估算；
    - ``token_budget``：``_ASSEMBLY_TOKEN_BUDGET``；
    - ``token_budget_exceeded``：超预算标记——**只告警，不阻断也不改写已装配内容**
      （真裁剪仍靠各字段 cap 与摘要链 token 预算截断；一刀切割会破坏 JSON 契约）；
    - ``summary_truncated``：可选，摘要链是否被预算截断（仅 director 装配传入）；
    - ``budget``：A2（2026-11-25）条目化预算留痕——``activated``（按 ``render_order``
      排序的条目 id/hash/tokens/priority）与 ``dropped``（装不下的条目，
      ``reason='budget_exceeded'``）。默认**不改写 payload 本体**（只回答「钱花在哪、
      哪些没花上」）；置 ``NOVELOS_CONTEXT_BUDGET_ENFORCE=1`` 时真裁：删除 dropped 的
      顶层键并追加 ``enforced=true`` / ``estimate_tokens_enforced``。

    **告警接线（2026-10-15 批次六 G9）**——超预算时发一条 ``WARNING`` 日志。
    为什么需要它：``token_budget_exceeded`` 在接线前的全仓唯一读者是
    ``tests/unit/test_context_token_budget.py`` 自己，即「数据源存在 ≠ 已进装配」——
    算出来了、落进 payload 了，但**没有任何生产消费方**，于是「装配超预算」这件事
    在运行时对作者与运维完全不可见（而真正超预算那一档，恰恰是 ``writer_input`` 体积
    最大的时候）。日志是本仓既有的「非阻断告警」通道，与
    :func:`~packages.core.context_engine.builders_common.summaries._inject_scene_word_budget`
    的 rebalanced / thin_plan 告警同款（同一包、同一「只发信号不阻断」语义、
    同一 stderr sink，见 ``packages/core/logging_config.py``）。

    口径纪律：**只在真超预算时发**（不是每次装配都发）——否则正常的 3000 字章节
    装配也会刷屏，把真信号淹掉（坑区「把正常写法与真信号混在一张『命中即报』表里
    = 噪声淹没信号」）。``agent`` 取 payload 顶层 ``agent`` 键（director / writer /
    observer 三个装配入口都带；纯单元调用缺该键时回落 ``"?"``，不猜）。

    仍然**只告警**：不抛错、不截断、不改写任何已装配字段。缓存命中路径不重跑本函数
    （缓存存的就是含 meta 的完整 payload），故同一份装配只告警一次。
    """
    body = {k: v for k, v in payload.items() if k != "_assembly_meta"}
    tokens = _estimate_tokens(body)
    meta: dict[str, Any] = {
        "estimate_tokens": tokens,
        "token_budget": _ASSEMBLY_TOKEN_BUDGET,
        "token_budget_exceeded": tokens > _ASSEMBLY_TOKEN_BUDGET,
    }
    # A2：条目化分配。默认**只留痕、不改写 body**；`NOVELOS_CONTEXT_BUDGET_ENFORCE=1`
    # 时按分配结果删除 dropped 的顶层键（方案 §5.1 验收 2 的「不在 payload 中」）。
    # 默认关的理由：8000 预算下常规章普遍超 ⇒ 默认真裁会改变每一章的输入（行为突变）。
    allocation = allocate_entries(
        build_payload_entries(body, tokens_fn=_estimate_tokens),
        _ASSEMBLY_TOKEN_BUDGET,
    )
    meta["budget"] = allocation_meta(allocation)
    if allocation.dropped and enforcement_enabled():
        for item in allocation.dropped:
            payload.pop(str(item.get("entry_id") or ""), None)
        meta["budget"]["enforced"] = True
        enforced_tokens = _estimate_tokens(
            {k: v for k, v in payload.items() if k != "_assembly_meta"}
        )
        meta["estimate_tokens_enforced"] = enforced_tokens
        # F10（2026-11-28）：真裁后 meta 必须按**实际**体积重算——否则 payload 已
        # 在预算内，``token_budget_exceeded`` / ``within_budget`` 仍保留裁剪前的结论。
        meta["token_budget_exceeded"] = enforced_tokens > _ASSEMBLY_TOKEN_BUDGET
        meta["budget"]["within_budget"] = not meta["token_budget_exceeded"]
    if summary_truncated is not None:
        meta["summary_truncated"] = bool(summary_truncated)
    payload["_assembly_meta"] = meta
    if meta["token_budget_exceeded"]:
        _log.warning(
            "%s: agent=%s estimate_tokens=%d budget=%d "
            "（只告警不阻断；真裁剪靠各字段 cap 与摘要链预算）",
            _ASSEMBLY_BUDGET_WARN_TAG,
            payload.get("agent") or "?",
            tokens,
            _ASSEMBLY_TOKEN_BUDGET,
        )
    return payload


def _row_to_project(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def _row_to_chapter(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["plan_json"] = _parse_json(d.get("plan_json")) or {}
    d["outline_json"] = _parse_json(d.get("outline_json")) or {}
    return d


# 大纲槽（0028）回落到 plan_json 时取的同名字段——两列结构同源，故回落是逐字段直取。
_OUTLINE_KEYS: tuple[str, ...] = (
    "chapter_goal",
    "core_conflict",
    "turning_point",
    "expected_role",
    "key_beats",
    "hook_handling",
    "notes_for_planner",
)


def resolve_chapter_outline(chapter: dict[str, Any] | None) -> dict[str, Any]:
    """取本章「策展大纲」（director_planner 输入 ``chapter.outline`` 段的唯一来源）。

    两级口径（0028 迁移的兼容契约）：

    1. ``chapters.outline_json`` 非空 dict → 原样返回（策展面，chapter-plan 不写）；
    2. 为空（存量项目 / 未策展）→ 从 ``plan_json`` 抽 :data:`_OUTLINE_KEYS` 同名字段。

    回落路径保证存量库零行为突变：迁移前 plan_json 本来就是「大纲槽被 planner
    覆盖后的产物」，回落取到的正是改造前 planner 唯一能看到的那份信息量，
    不新增也不减少。
    """
    if not isinstance(chapter, dict):
        return {}
    outline = chapter.get("outline_json")
    if isinstance(outline, dict) and outline:
        return outline
    plan = chapter.get("plan_json")
    if not isinstance(plan, dict):
        return {}
    return {k: plan[k] for k in _OUTLINE_KEYS if plan.get(k) not in (None, "", [], {})}


# ---------------------------------------------------------------------------
# 作者意图（0029 项目写作圣经 + 运行期 author_intent）——装配的唯一解析点
# ---------------------------------------------------------------------------
# 拼接格式：圣经在前（长期基线），运行期要求在后（本次增量），并在增量段前显式声明
# 冲突裁决方向。为什么声明方向而不只做拼接：两者语义层级不同（全书铁律 vs 本章小
# 要求），LLM 对「后置且更具体」的指令天然给更高优先级，但那是**隐含**约定；把它写成
# 一行明文可被 prompt 之外的消费方（人工预览 / 审计）直接读到，也让「改写顺序」不再是
# 唯一生效机制。
_AUTHOR_INTENT_BIBLE_HEADER = "【项目写作圣经】（全书长期硬性约束）"
_AUTHOR_INTENT_DELTA_HEADER = (
    "【本次运行补充要求】以下要求与上文冲突时，以本节为准"
)


def _split_author_intent(text: object) -> str:
    """把一侧来源（圣经 / 运行期意图）归一为待拼接文本；非 str 或空白 → 空串。"""
    if isinstance(text, str):
        return text.strip()
    return ""


def resolve_author_intent(writing_bible: object, author_intent: object) -> str:
    """把「项目写作圣经」与「运行期 author_intent」解析成进 payload 的**单一原文**。

    优先级契约（迁移 0029 的列语义，两端必须逐字一致）：

    1. 两者都非空 → **基线 + 增量**拼接：

       .. code-block:: text

          【项目写作圣经】（全书长期硬性约束）
          <writing_bible>

          【本次运行补充要求】以下要求与上文冲突时，以本节为准
          <author_intent>

    2. 只有一方非空 → **逐字**返回该方（无包装、无 header、无改写）——保证
       「存量项目（无圣经）」与「仅传运行期意图」的 payload 与改造前**逐字同值**
       （零行为突变的回归契约）；
    3. 两者都空 → 空串（调用方据此**不写** payload 的 ``author_intent`` 键，
       沿既有「缺省不出现该键」纪律）。

    为什么是拼接而不是「运行期值整体覆盖圣经」：作者为某一章写一行小要求
    （如「本章价签只给价格数字」）时，整体替换会把全书铁律静默丢掉——正是本条要修的
    缺陷形状（静默丢失长期约束）。增量叠加让两条来源都保持效力，冲突方向由增量段
    header 明文指定。

    拼接结果**确定性**（同一 ``(writing_bible, author_intent)`` 恒得同一文本）——
    这是缓存键稳定性的前提：调用方对同一原文算指纹（``intent_fp`` / ``bible_fp``），
    文本若随调用变化就会让「同输入不同键」变成脏命中温床。
    """
    bible_text = _split_author_intent(writing_bible)
    intent_text = _split_author_intent(author_intent)
    if bible_text and intent_text:
        return (
            f"{_AUTHOR_INTENT_BIBLE_HEADER}\n{bible_text}\n\n"
            f"{_AUTHOR_INTENT_DELTA_HEADER}\n{intent_text}"
        )
    return bible_text or intent_text


def _latest_draft(conn: sqlite3.Connection, chapter_id: str) -> dict[str, Any] | None:
    """取该章最新 draft 行（按 created_at DESC）。

    有意取最新（P1-1）：本模块为**下一次写作**装配上下文（上一章正文 /
    场景衔接），要的就是「该章现在的正文」；没有「被审版本」可言。需要指定版本
    见 ``packages.domain.chapter.draft_resolver.resolve_draft``。
    """
    row = conn.execute(
        """
        SELECT * FROM drafts
        WHERE chapter_id = ?
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (chapter_id,),
    ).fetchone()
    return dict(row) if row else None


def _chapter_project_id(conn: sqlite3.Connection, chapter_id: str) -> str | None:
    row = conn.execute(
        "SELECT project_id FROM chapters WHERE chapter_id = ?", (chapter_id,)
    ).fetchone()
    return row["project_id"] if row else None


# ---------------------------------------------------------------------------
# 题材库 P1a：genre_pack 注入段（director 消费；项目绑定题材包时）
# ---------------------------------------------------------------------------
#
# 架构裁决（docs/roadmap/题材库-评估与落地计划-2026-09-13.md §三/§四）：
# - 题材包是**独立资源**（自有表 / 自有 schema 版本线），与 reference_canon 的双 slot
#   并存：本段与 ``_reference_canon_excerpt`` 互不覆盖、各自独立缺席；
# - 复用既有注入管道（consumer 模式），P1a 只落 director 消费的结构模板摘要 +
#   爽点类型清单（含密度约束文本化）+ pacing 摘要；writer / scene_planner 消费留 P1b；
# - **缺席时零注入**：未绑定 / pack 行缺失 / payload 解析失败 → 不写 payload 键
#   （既有装配行为逐字段不变）。
#
# 缓存键：director 装配键含 pack 指纹（``pack_id@version``，见
# :func:`_peek_chapter_context` 的 ``genre_pack_ref``）——换 pack / 换 version 必 miss
# （照 V3.9 批次 1B「漏键=脏命中」教训）。
_GENRE_PACK_CONSUMER_DIRECTOR = "director"
_GENRE_PACK_CONSUMER_PLANNER = "scene_planner"
_GENRE_PACK_CONSUMER_WRITER = "writer"
# 爽点类型清单条数上限（题材包通常 20~40 型；超出截断并标记）。
_GENRE_PACK_PAYOFF_CAP = 40
# 结构模板节拍条数上限。
_GENRE_PACK_BEAT_CAP = 12
# 单字段字符上限（description / fatigue_risk / verify_hint 等长文本）；
# 与 schema 的 maxLength 同量级，注入层再兜一刀。
_GENRE_PACK_FIELD_CHARS = 200
# pacing 段 JSON 序列化后的字符预算（超出按优先级逐项保留）。
_GENRE_PACK_PACING_MAX_CHARS = 1200
# scene_planner 爽点摘要（payoff_types）JSON 序列化字符预算（P1b 口径 ≤1500 字符）；
# 超预算按条目顺序保留到吃满并打 ``__genre_pack_truncated__``。
_GENRE_PACK_PLANNER_PAYOFF_MAX_CHARS = 1500
# writer 题材体例（style_constraints）JSON 序列化字符预算。
_GENRE_PACK_STYLE_MAX_CHARS = 1500


def _truncate_text(value: Any, cap: int = _GENRE_PACK_FIELD_CHARS) -> str | None:
    """非空字符串 → 去空白 + 截断；其余 → None（缺字段语义）。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text[:cap]


def _compose_density_text(payoff: dict[str, Any]) -> str | None:
    """把爽点类型的密度约束文本化（注入用的人话口径）。

    口径：``density_cap``（原文文本，如「每卷 2~3 次」）+ ``min_interval_chapters``
    （同型最小间隔章数）；两者都缺 → None（不注入该字段）。
    """
    parts: list[str] = []
    cap = _truncate_text(payoff.get("density_cap"), 120)
    if cap:
        parts.append(f"密度上限 {cap}")
    interval = payoff.get("min_interval_chapters")
    if isinstance(interval, int) and not isinstance(interval, bool):
        if interval > 0:
            parts.append(f"同型最小间隔 {interval} 章")
        else:
            parts.append("同型无最小间隔约束")
    return "；".join(parts) if parts else None


def _textualize_genre_payoff_types(
    payoff_types: list[Any], *, cap: int = _GENRE_PACK_PAYOFF_CAP,
) -> tuple[list[dict[str, Any]], bool]:
    """爽点类型清单 → 注入形态（含密度约束文本化）；返回 ``(items, truncated)``。

    逐条字段：``type_id`` / ``name`` / ``strength``（可选）/ ``density_constraint``
    （文本化密度约束）/ ``applicable`` / ``fatigue_risk`` / ``verify_hint``。
    ``type_id`` 非字符串或空 → 跳过该条（schema 已要求必填，此为装配层兜底）。
    """
    items: list[dict[str, Any]] = []
    for raw in payoff_types:
        if not isinstance(raw, dict):
            continue
        type_id = _truncate_text(raw.get("type_id"), 64)
        if not type_id:
            continue
        entry: dict[str, Any] = {
            "type_id": type_id,
            "name": _truncate_text(raw.get("name"), 80) or type_id,
        }
        strength = _truncate_text(raw.get("strength"), 8)
        if strength:
            entry["strength"] = strength
        density = _compose_density_text(raw)
        if density:
            entry["density_constraint"] = density
        applicable = _truncate_text(raw.get("applicable"), 120)
        if applicable:
            entry["applicable"] = applicable
        fatigue = _truncate_text(raw.get("fatigue_risk"))
        if fatigue:
            entry["fatigue_risk"] = fatigue
        verify = _truncate_text(raw.get("verify_hint"))
        if verify:
            entry["verify_hint"] = verify
        items.append(entry)
    return items[:cap], len(items) > cap


def _summarize_genre_structure_templates(
    raw: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    """结构模板 → 注入摘要（阶段骨架 + 节拍模板 + 卷数期望 + 主线悬念）。

    返回 ``(summary, truncated)``；``truncated`` 表示节拍模板条数超上限被截断
    （``_GENRE_PACK_BEAT_CAP``）。
    """
    out: dict[str, Any] = {}
    truncated = False

    model = _truncate_text(raw.get("structure_model"), 400)
    if model:
        out["structure_model"] = model

    skeleton = raw.get("full_book_skeleton")
    if isinstance(skeleton, dict):
        picked: dict[str, str] = {}
        for key, value in skeleton.items():
            if not isinstance(key, str):
                continue
            text = _truncate_text(value, 400)
            if text:
                picked[key] = text
        if picked:
            out["full_book_skeleton"] = picked

    beats = raw.get("arc_beat_template")
    if isinstance(beats, list):
        items: list[dict[str, Any]] = []
        for beat in beats:
            if not isinstance(beat, dict):
                continue
            entry: dict[str, Any] = {}
            for key, cap in (("beat", 80), ("chapters", 40), ("content", 400), ("must", 300)):
                text = _truncate_text(beat.get(key), cap)
                if text:
                    entry[key] = text
            if entry:
                items.append(entry)
        if items:
            if len(items) > _GENRE_PACK_BEAT_CAP:
                truncated = True
            out["arc_beat_template"] = items[:_GENRE_PACK_BEAT_CAP]

    volume = raw.get("volume_count_expectation")
    if isinstance(volume, dict):
        picked_v: dict[str, Any] = {}
        for vkey, vvalue in volume.items():
            if not isinstance(vkey, str):
                continue
            if isinstance(vvalue, int) and not isinstance(vvalue, bool):
                picked_v[vkey] = vvalue
                continue
            vtext = _truncate_text(vvalue, 200)
            if vtext:
                picked_v[vkey] = vtext
        if picked_v:
            out["volume_count_expectation"] = picked_v

    mainline = raw.get("mainline_suspense")
    if isinstance(mainline, dict):
        picked_m: dict[str, Any] = {}
        role = _truncate_text(mainline.get("role"))
        if role:
            picked_m["role"] = role
        designs = mainline.get("common_designs")
        if isinstance(designs, list):
            texts = [t for t in (_truncate_text(d) for d in designs) if t]
            if texts:
                picked_m["common_designs"] = texts
        cadence = _truncate_text(mainline.get("cadence"))
        if cadence:
            picked_m["cadence"] = cadence
        if picked_m:
            out["mainline_suspense"] = picked_m

    return out, truncated


def _normalize_genre_pacing(pacing: dict[str, Any]) -> dict[str, Any]:
    """pacing 值归一：字符串列表逐条截断（``density_rules`` / ``redlines``）。"""
    out = dict(pacing)
    for key, item_cap, list_cap in (
        ("density_rules", 200, 20),
        ("redlines", 200, 20),
    ):
        value = out.get(key)
        if isinstance(value, list):
            out[key] = [t for t in (_truncate_text(v, item_cap) for v in value) if t][:list_cap]
    return out


def _trim_genre_pacing(
    pacing: dict[str, Any], max_chars: int = _GENRE_PACK_PACING_MAX_CHARS,
) -> tuple[dict[str, Any], bool]:
    """pacing 段字符预算：按优先级逐项保留到 JSON ≤ ``max_chars``。

    优先级（高→低）：章字数带 / 章字数 / 密度规则 / 节奏红线 / 单元预算 / 全书预算 /
    其余键。单键自身超预算 → 跳过该键（不硬截断 JSON 结构）。
    返回 ``(picked, truncated)``。
    """
    priority = (
        "chapter_words", "chapter_word_band", "density_rules", "redlines",
        "arc_words", "book_words",
    )
    ordered = [k for k in priority if k in pacing] + [
        k for k in pacing if k not in priority
    ]
    picked: dict[str, Any] = {}
    for key in ordered:
        candidate = dict(picked)
        candidate[key] = pacing[key]
        try:
            encoded = json.dumps(candidate, ensure_ascii=False)
        except (TypeError, ValueError):
            continue
        if len(encoded) <= max_chars:
            picked = candidate
    return picked, len(picked) < len(pacing)


def _trim_genre_style(
    style: dict[str, Any], max_chars: int = _GENRE_PACK_STYLE_MAX_CHARS,
) -> tuple[dict[str, Any], bool]:
    """writer 用题材体例（``style_constraints``）归一 + 字符预算。

    优先级（高→低）：``forbidden_words`` / ``pov`` / ``sentence_style`` / ``language``
    / ``notes`` / 其余键；列表值逐条截断 120 字、上限 50 条，字符串值截断 300 字；
    整体 JSON 超 :data:`_GENRE_PACK_STYLE_MAX_CHARS` 时从低优先级键开始删减。
    返回 ``(picked, truncated)``。
    """
    priority = ("forbidden_words", "pov", "sentence_style", "language", "notes")
    ordered = [k for k in priority if k in style] + [k for k in style if k not in priority]
    picked: dict[str, Any] = {}
    for key in ordered:
        value = style[key]
        if isinstance(value, list):
            texts = [t for t in (_truncate_text(v, 120) for v in value) if t]
            if texts:
                picked[key] = texts[:50]
        elif isinstance(value, str):
            text = _truncate_text(value, 300)
            if text:
                picked[key] = text
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            picked[key] = value
        elif isinstance(value, dict):
            picked[key] = value
    try:
        encoded = json.dumps(picked, ensure_ascii=False)
    except (TypeError, ValueError):
        return {}, bool(style)
    if len(encoded) <= max_chars:
        return picked, len(picked) < len(style)
    truncated = True
    for key in reversed(ordered):
        if key in picked:
            picked.pop(key)
            try:
                encoded = json.dumps(picked, ensure_ascii=False)
            except (TypeError, ValueError):
                continue
            if len(encoded) <= max_chars:
                return picked, truncated
    return {}, truncated


def _textualize_genre_planner_payoffs(
    payoff_types: list[Any],
    *,
    max_chars: int = _GENRE_PACK_PLANNER_PAYOFF_MAX_CHARS,
    cap: int = _GENRE_PACK_PAYOFF_CAP,
) -> tuple[list[dict[str, Any]], bool]:
    """scene_planner 用爽点摘要 → ``(items, truncated)``。

    与 director 的口径差别：这里服务「规划期硬约束」——逐条给出
    ``type_id`` / ``name`` / ``strength`` / ``density_cap``（原文）/
    ``min_interval_chapters``（整数）与文本化的 ``density_constraint``
    （「密度上限 X；同型最小间隔 N 章」，与 director 复用
    :func:`_compose_density_text`），条数上限 :data:`_GENRE_PACK_PAYOFF_CAP`。

    字符预算 :data:`_GENRE_PACK_PLANNER_PAYOFF_MAX_CHARS`（1500）：按条目顺序
    逐条保留到吃满预算；被预算或条数砍掉任何一条 → ``truncated=True``
    （调用方打 ``__genre_pack_truncated__``）。
    """
    items: list[dict[str, Any]] = []
    for raw in payoff_types:
        if len(items) >= cap:
            return items, True
        if not isinstance(raw, dict):
            continue
        type_id = _truncate_text(raw.get("type_id"), 64)
        if not type_id:
            continue
        entry: dict[str, Any] = {
            "type_id": type_id,
            "name": _truncate_text(raw.get("name"), 80) or type_id,
        }
        strength = _truncate_text(raw.get("strength"), 8)
        if strength:
            entry["strength"] = strength
        density_cap = _truncate_text(raw.get("density_cap"), 120)
        if density_cap:
            entry["density_cap"] = density_cap
        interval = raw.get("min_interval_chapters")
        if isinstance(interval, int) and not isinstance(interval, bool):
            entry["min_interval_chapters"] = interval
        density = _compose_density_text(raw)
        if density:
            entry["density_constraint"] = density
        try:
            encoded = json.dumps([*items, entry], ensure_ascii=False)
        except (TypeError, ValueError):
            continue
        if len(encoded) > max_chars:
            return items, True
        items.append(entry)
    # 只按「预算 / 条数砍条」判截断；非法条目（非 dict / 缺 type_id）跳过不算截断
    # （它们本就不会进注入，标 truncated 会误导消费方以为内容被削）。
    return items, False


def _ratio_instruction(
    ratio_declarations: dict[str, Any] | None,
) -> str | None:
    """配比声明 → scene_planner 的配比指令文本；未声明 / 非法 → None。

    文本口径（写死给 prompt，不随实现漂移）：「题材配比声明：<键>=<份额%>…。」+
    「逐 scene 标注 scene_type（取值与配比维度一致），并为每个 scene 给出
    target_words（整数，总和≈本章目标字数；各 scene 字数占比遵守上述配比）。」
    占比按声明原值渲染（schema 保证 ∈ [0,1]）；份额之和 ≠ 1 时附
    「按份额相对比例理解」注记。
    """
    if not isinstance(ratio_declarations, dict) or not ratio_declarations:
        return None
    parts: list[str] = []
    total = 0.0
    for key, value in ratio_declarations.items():
        if not isinstance(key, str) or not key.strip():
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        parts.append(f"{key.strip()}={float(value):.0%}")
        total += float(value)
    if not parts:
        return None
    text = (
        "题材配比声明："
        + "、".join(parts)
        + "。逐 scene 标注 scene_type（取值与配比维度一致），并为每个 scene 给出 "
        "target_words（整数，总和≈本章目标字数；各 scene 字数占比遵守上述配比）。"
    )
    if abs(total - 1.0) > 0.01:
        text += f"（声明份额之和 {total:.2f}，按份额相对比例理解）"
    return text


def _is_missing_schema_error(exc: sqlite3.OperationalError) -> bool:
    """``OperationalError`` 是否属「缺表/缺列」。

    ⚠️ **实现已提到共享单点** ``packages.core.db.is_missing_schema_error``（2026-10-16
    批次十）——本函数保留为**薄转发**，只为不打断本模块内的既有引用；新代码一律
    直接 ``from packages.core.db import is_missing_schema_error``。

    提单点的理由：批次九只清了 ``_genre_pack_excerpt`` 一处，而同形状在本仓有 ~13 处。
    判别式**留一份**才谈得上「逐处收窄」——留 N 份就等于留 N 个可以各自漂移的真相源，
    而「判据在哪」本身就是本仓反复登记的失效来源（坑区：判别面/口径必须唯一）。
    """
    return is_missing_schema_error(exc)


def _genre_pack_excerpt(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    consumer: str = _GENRE_PACK_CONSUMER_DIRECTOR,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """读项目绑定的题材包（``projects.genre_pack_id`` → ``genre_packs``）。

    返回 ``(inject, audit)``：
    - inject：写入 payload 的 ``genre_pack`` 键（None = 未绑定 / 无行 / 非法 payload）；
      **writer** consumer 例外——它把题材体例合并进既有 ``style_constraints`` 的
      ``genre_style`` 子键（见 :func:`packages.core.context_engine.writer_input`），
      inject 返回的是待合并的 ``style_constraints`` 段而非顶层 ``genre_pack`` 段；
    - audit：``{"pack_id", "version", "consumed_fields"}``，落到 ctx 顶层
      ``_genre_pack_consumed``（与 ``_reference_canon_consumed`` 同款溯源口径）。

    consumer 口径（P1a director / P1b scene_planner + writer）：
    - ``"director"``：``structure_templates``（结构模板摘要）/ ``payoff_types``
      （爽点类型 + 密度约束文本化）/ ``pacing``（节奏摘要）；
    - ``"scene_planner"``：``payoff_types``（规划期爽点摘要，≤1500 字符预算，
      超限打 ``__genre_pack_truncated__``）/ ``ratio_declarations`` + 由其派生的
      ``ratio_instruction``（配比分摊指令）；
    - ``"writer"``：``style_constraints``（题材体例，供 writer 合并为
      ``style_constraints.genre_style``）；
    - 其它 consumer：不注入（返回 ``(None, None)``）。

    容错：表 / 列缺失（迁移未跑的极老库）或 payload_json 非法 → ``(None, None)``，
    不抛错（既有装配行为不变）。
    """
    if consumer not in (
        _GENRE_PACK_CONSUMER_DIRECTOR,
        _GENRE_PACK_CONSUMER_PLANNER,
        _GENRE_PACK_CONSUMER_WRITER,
    ):
        return None, None
    try:
        row = conn.execute(
            """
            SELECT gp.pack_id, gp.name, gp.genre_tag, gp.version, gp.payload_json
            FROM projects pj
            JOIN genre_packs gp ON gp.pack_id = pj.genre_pack_id
            WHERE pj.project_id = ?
            """,
            (project_id,),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        # ⚠️ 收窄（2026-10-16 批次九）：只有「迁移未跑 ⇒ 缺表/缺列」才降级为「未绑定」。
        # 原为裸 ``except sqlite3.OperationalError``，而注释只声称覆盖「0025 未跑的
        # 极老库」——**捕获范围与注释主张不符**（本仓反复登记的「注释必须可复算」）。
        # ``database is locked`` / ``disk I/O error`` / ``malformed`` 一律上抛：静默丢题材包
        # 等于「作者以为体裁约束生效、产出的正文却没带体裁且零告警」，正是本项目最忌的
        # 静默降级形状（同 ``routers/workflows/fast_mode.py`` 的收窄理由）。
        #   判别：把某处调用改成裸 except，``tests/unit/test_genre_pack_schema_error_scope.py``
        #   必红（判据：非缺表/缺列的 OperationalError 必须冒出来，不被吞）。
        if not _is_missing_schema_error(exc):
            raise
        return None, None
    if row is None:
        return None, None

    payload = _parse_json(row["payload_json"])
    if not isinstance(payload, dict):
        return None, None

    pack_id = row["pack_id"]
    version = _as_int_or(row["version"])
    inject: dict[str, Any] = {
        "pack_id": pack_id,
        "name": row["name"],
        "genre_tag": row["genre_tag"],
        "version": version,
    }
    consumed: list[str] = []

    if consumer == _GENRE_PACK_CONSUMER_DIRECTOR:
        structure = payload.get("structure_templates")
        if isinstance(structure, dict) and structure:
            summary, structure_truncated = _summarize_genre_structure_templates(structure)
            if summary:
                inject["structure_templates"] = summary
                if structure_truncated:
                    inject["__structure_templates_truncated__"] = True
                consumed.append("structure_templates")

        payoff_types = payload.get("payoff_types")
        if isinstance(payoff_types, list) and payoff_types:
            items, payoffs_truncated = _textualize_genre_payoff_types(payoff_types)
            if items:
                inject["payoff_types"] = items
                if payoffs_truncated:
                    inject["__payoff_types_truncated__"] = True
                consumed.append("payoff_types")

        pacing = payload.get("pacing")
        if isinstance(pacing, dict) and pacing:
            picked, pacing_truncated = _trim_genre_pacing(_normalize_genre_pacing(pacing))
            if picked:
                inject["pacing"] = picked
                if pacing_truncated:
                    inject["__pacing_truncated__"] = True
                consumed.append("pacing")
    elif consumer == _GENRE_PACK_CONSUMER_PLANNER:
        payoff_types = payload.get("payoff_types")
        if isinstance(payoff_types, list) and payoff_types:
            items, payoffs_truncated = _textualize_genre_planner_payoffs(payoff_types)
            if items:
                inject["payoff_types"] = items
                if payoffs_truncated:
                    # P1b 口径标记名（与 director 的 __payoff_types_truncated__ 并存，
                    # 供 scene_planner 侧单点判断「爽点摘要被预算/条数截断」）。
                    inject["__genre_pack_truncated__"] = True
                consumed.append("payoff_types")
        ratio = payload.get("ratio_declarations")
        if isinstance(ratio, dict) and ratio:
            inject["ratio_declarations"] = ratio
            consumed.append("ratio_declarations")
            instruction = _ratio_instruction(ratio)
            if instruction:
                inject["ratio_instruction"] = instruction
    elif consumer == _GENRE_PACK_CONSUMER_WRITER:
        style = payload.get("style_constraints")
        if isinstance(style, dict) and style:
            picked, style_truncated = _trim_genre_style(style)
            if picked:
                inject["style_constraints"] = picked
                if style_truncated:
                    inject["__style_constraints_truncated__"] = True
                consumed.append("style_constraints")
        if not consumed:
            # writer 的注入面是「合并进 style_constraints.genre_style」——题材包未声明
            # 文风段时整段不注入（避免往 style_constraints 塞无文风含义的空壳）。
            return None, None

    audit = {"pack_id": pack_id, "version": version, "consumed_fields": consumed}
    return inject, audit


# ---------------------------------------------------------------------------
# 内部消费外部 skill：``skills`` 注入段（5 个 consumer）
# ---------------------------------------------------------------------------
#
# 架构裁决（与题材包**完全独立**的双资源）：
# - skill 是**外部可移植的通用手艺**（怎么写对白潜台词 / 怎么埋悬念 …），题材包是
#   **题材公约**（爽点分类法 / 配比 / 节奏红线）。两者不共用表、不共用 schema 版本线。
# - 注入形态 = **独立新段** ``payload["skills"]``：绝不塞进 ``genre_pack`` /
#   ``style_constraints`` / 任何既有段（否则无法单独关闭 / 单独溯源）。
# - **缺席时零注入**：未绑定 / 行缺失 / payload 非法 → 不写 payload 键（既有装配
#   行为逐字段不变）。
#
# 缓存键：``skills_fp``（项目绑定 skill 集合的指纹，含 id **与** version）——
# 换 skill / 升 version / 改绑定都必须 miss（硬规则 2「凡进 payload 的装配参数
# 必须入键」；与 ``genre_pack_ref`` / ``chars_fp`` 同形）。
#
# 降级范围：表 / 列缺失（0032 未跑的极老库）→ 视为未绑定；锁 / I/O / 损坏**上抛**
# （静默丢 skill ＝「作者以为手艺生效、正文却没带，且零告警」——与题材包同款理由）。
_SKILL_CONSUMER_DIRECTOR = "director"
_SKILL_CONSUMER_PLANNER = "scene_planner"
_SKILL_CONSUMER_WRITER = "writer"
_SKILL_CONSUMER_CRITIC = "critic"
_SKILL_CONSUMER_DEEP_REVIEWER = "deep_reviewer"
_SKILL_CONSUMERS = (
    _SKILL_CONSUMER_DIRECTOR,
    _SKILL_CONSUMER_PLANNER,
    _SKILL_CONSUMER_WRITER,
    _SKILL_CONSUMER_CRITIC,
    _SKILL_CONSUMER_DEEP_REVIEWER,
)

# 项目绑定的 skill 行（**多 slot 有序**：``ord`` 小者在前；同 ord 按 skill_id 稳定
# 排序）。``payload_json`` 原文在装配层解析（解析失败整条跳过）。
_SKILL_ROWS_SQL = """
    SELECT ps.ord AS ord, sk.skill_id AS skill_id, sk.name AS name,
           sk.version AS version, sk.payload_json AS payload_json
    FROM project_skills ps
    JOIN skills sk ON sk.skill_id = ps.skill_id
    WHERE ps.project_id = ?
    ORDER BY ps.ord ASC, sk.skill_id ASC
"""


def _skill_excerpt(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    consumer: str | tuple[str, ...] = _SKILL_CONSUMER_DIRECTOR,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]] | None]:
    """读项目绑定的 skill（``project_skills`` ⋈ ``skills``）。

    返回 ``(inject, audit)``：
    - inject：写入 payload 的 **``skills`` 段**（``{"items": [...], "__skills_truncated__"?}``）；
      None = 未绑定 / 无适用 skill（调用方**不写该键**，零行为变化）；
    - audit：``[{"skill_id", "version", "consumed_fields"}]``（每个被注入的 skill 一条），
      落到 ctx 顶层 ``_skills_consumed``（与 ``_genre_pack_consumed`` 同款溯源口径）。

    consumer 口径（5 个）：``director`` / ``scene_planner`` / ``writer`` / ``critic`` /
    ``deep_reviewer``；其它 consumer → ``(None, None)``（不注入）。
    ``consumer`` 亦可传**元组**（合并角色，如 ``("director", "scene_planner")``
    给「导演 + 场景规划」合并体）——命中任一即适用。

    过滤：``applies_to`` 不含本 consumer 的 skill **整条不注入**（缺席 = 不限定范围
    = 全部适用，见 :func:`packages.core.skill.consumers.skill_applies_to`）。

    容错：表缺失（0032 未跑）→ ``(None, None)``；payload 非法 → 该条跳过。
    """
    consumers = (consumer,) if isinstance(consumer, str) else tuple(consumer)
    if not consumers or any(c not in _SKILL_CONSUMERS for c in consumers):
        return None, None
    try:
        rows = conn.execute(_SKILL_ROWS_SQL, (project_id,)).fetchall()
    except sqlite3.OperationalError as exc:
        # ⚠️ 收窄（同 _genre_pack_excerpt）：只有「缺表 / 缺列」才降级为「未绑定」；
        # ``database is locked`` / ``disk I/O error`` 一律上抛——静默丢 skill 等于
        # 「作者以为手艺生效、正文却没带，且零告警」。
        if not _is_missing_schema_error(exc):
            raise
        return None, None
    if not rows:
        return None, None

    prepared: list[dict[str, Any]] = []
    audit: list[dict[str, Any]] = []
    for row in rows:
        payload = _parse_json(row["payload_json"])
        if not isinstance(payload, dict):
            continue
        entry = {
            "skill_id": row["skill_id"],
            "name": row["name"],
            "version": row["version"],
            "payload": payload,
        }
        prepared.append(entry)
        # 审计只记**本 consumer 真正消费到**的 skill（被 applies_to 过滤掉的
        # 不算消费——否则溯源面会比实际注入面大，排查时会被误导）。
        if not skill_applies_to(payload, consumers):
            continue
        block = skill_block(entry, payload)
        if block is None:
            continue
        consumed = ["instructions"]
        if "references" in block:
            consumed.append("references")
        if "checks" in block:
            consumed.append("checks")
        audit.append({
            "skill_id": block["skill_id"],
            "version": block["version"],
            "consumed_fields": consumed,
        })

    inject = build_skills_segment(prepared, consumers)
    if inject is None:
        return None, None
    return inject, audit or None



# ---------------------------------------------------------------------------
# 缓存键预判 / uncached 装配共用的轻量预读（V3.9 批次 2.3）
# ---------------------------------------------------------------------------
#
# 旧实现：四个 ``_peek_*`` 各自 ``get_connection``（每连接 3 条 PRAGMA 固定成本），
# 其中两个为拿 state_version 走 ``StoryStateService.get_current_state``（读 + 解析
# 整份 snapshot_json）；writer 缓存命中路径合计 5 连接。现收敛为「1 连接 1 条 JOIN」，
# 结果同时喂给 uncached 装配复用（``peek=`` 参数，见 director/writer 调用点）。
_PEEK_CHAPTER_SQL = """
    SELECT ch.number                           AS chapter_no,
           ch.project_id                       AS project_id,
           ch.plan_json                        AS plan_json,
           ch.outline_json                     AS outline_json,
           ch.volume_id                        AS volume_id,
           (SELECT MAX(sv.state_version) FROM story_states sv
             WHERE sv.project_id = COALESCE(?, ch.project_id))       AS state_version,
           (SELECT rc.canon_id FROM reference_canons rc
             WHERE rc.project_id = COALESCE(?, ch.project_id)
               AND rc.status = 'active'
             ORDER BY rc.created_at DESC, rc.canon_id DESC LIMIT 1)  AS active_canon_id,
           (SELECT pj2.genre_pack_id || '@' || gp.version
              FROM projects pj2
              LEFT JOIN genre_packs gp ON gp.pack_id = pj2.genre_pack_id
             WHERE pj2.project_id = COALESCE(?, ch.project_id))      AS genre_pack_ref,
           (SELECT group_concat(sk.skill_id || ':' || sk.version || ':' || hex(sk.name), '|')
              FROM project_skills ps
              JOIN skills sk ON sk.skill_id = ps.skill_id
             WHERE ps.project_id = COALESCE(?, ch.project_id))       AS skills_ref,
           pj.word_band_json                   AS word_band_json,
           pj.writing_bible                    AS writing_bible
    FROM chapters ch
    LEFT JOIN projects pj ON pj.project_id = COALESCE(?, ch.project_id)
    WHERE ch.chapter_id = ?
"""

# 降级 SQL：极老库缺 reference_canons 表 / projects.word_band_json 列时上面的 JOIN 抛
# OperationalError → 退回只读章节列，项目维度各项独立 try（逐项与旧 _peek_* 同语义）。
#
# ⚠️ **必须与主 JOIN 同形带出 `outline_json`**（2026-10-21 修，硬规则 2）：
# 装配缓存键的 `outline_fp` 由 `outline_json_raw` 算（`_fingerprint_outline_json`）；
# 本降级路径原先只读三列 ⇒ `outline_fp` 恒为「指纹 None」的 `"none"` ⇒ **改
# `chapters.outline_json` 后同 state_version 重跑仍命中旧装配**，而 payload 里的
# `chapter.outline` 是新值（uncached 路径独立读章节行）—— 大纲改动对 director 装配
# 完全无效且零告警。这正是硬规则 2「主 JOIN 与降级路径的键形态必须逐字同形」。
#
# **触发面不是「极老库才走」**（2026-10-21 实测）：dev 库当时停在迁移 0031（缺
# `skills` / `project_skills` 表）⇒ 主 JOIN 每次抛错 ⇒ 降级是常态。
#
# 0028 之前的老库连 `chapters.outline_json` 这一列都没有 ⇒ 列级再降一档
# （`_LEGACY`）：那时「大纲」这个输入本身不存在，读不到不算丢维度。
_PEEK_CHAPTER_FALLBACK_SQL = """
    SELECT number AS chapter_no, project_id AS project_id, plan_json AS plan_json,
           outline_json AS outline_json,
           volume_id AS volume_id
    FROM chapters WHERE chapter_id = ?
"""

# ⚠️ **本档覆盖的是 <0028（缺 ``outline_json`` 列）的库，不是「0015 之前」**
# （2026-10-23 P0-1 候选 C 复核时订正了注释口径）。因此它同时覆盖
# **0015–0027 窗口**——那个窗口的库**有** ``chapters.volume_id``（0015 引入），
# 但本档刻意不读（LEAD 裁决 2026-10-23：不新增第三档 SQL）。残留后果：
# 该窗口下 peek 的 ``volume_id`` 恒为 ``None`` ⇒ 装配缓存键的 ``volume_scope``
# 写成哨兵 ``"__none__"``，而 payload 侧 ``summaries._volume_id_of_chapter``
# **能**读到真实卷并真的做同卷过滤 ⇒ 键缺维度、装配却按卷变 = 同一「脏命中」形状的
# **窄口径残留**（先装配后挂卷时仍可能命中旧卷窗口）。影响面仅限「从未跑过迁移、
# 停在 0015–0027」的极旧库（单用户本地工具下实际为零）；临时库一律跑全量迁移，
# 故该窗口无可写出的判别测试。登记而非修复，勿把它当成新引入的缺陷。
_PEEK_CHAPTER_FALLBACK_SQL_LEGACY = """
    SELECT number AS chapter_no, project_id AS project_id, plan_json AS plan_json
    FROM chapters WHERE chapter_id = ?
"""


def _as_int_or(value: Any, default: int = 0) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return default


def _empty_chapter_peek(chapter_id: str, project_id: str | None = None) -> dict[str, Any]:
    """无章节行 / 连接打不开时的空态 peek（字段齐全，调用方免判 None）。"""
    return {
        "found": False,
        "chapter_id": chapter_id,
        "project_id": project_id,
        "chapter_no": 0,
        "state_version": 0,
        "plan_json_raw": None,
        "outline_json_raw": None,
        # 2026-10-23（P0-1 候选 C）：所属卷维度。未挂卷 / 旧库缺列 ⇒ None，
        # 装配缓存键按哨兵 "__none__" 处理（不过滤，= 旧行为逐字保留）。
        "volume_id": None,
        "word_band_json": None,
        "writing_bible": None,
        "active_canon_id": None,
        "genre_pack_ref": None,
        "skills_ref": None,
    }


def _project_max_state_version(conn: sqlite3.Connection, project_id: str) -> int:
    """``SELECT MAX(state_version) FROM story_states`` 轻查询；无快照 / 表缺失 → 0。

    与 ``StoryStateService.get_current_state`` 的 state_version 口径一致：main 路径取
    ``story_states`` 最新快照版本（``snapshots.latest_snapshot_version`` 即
    ``ORDER BY state_version DESC LIMIT 1``），无快照行时 ``build_initial_state`` 填 0。
    差别只在成本：旧实现为拿这个整数读 + 解析整份 snapshot_json。
    """
    try:
        row = conn.execute(
            "SELECT MAX(state_version) AS max_sv FROM story_states WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        # ⚠️ 收窄（2026-10-16 批次十）：docstring 只声称「无快照 / 表缺失 → 0」，
        # 原裸 except 却把 `database is locked` / `disk I/O error` 一并吞成 0——
        # **捕获范围宽于注释主张**（本仓反复登记的「注释必须可复算」）。state_version
        # 是缓存键主维度，静默归 0 ⇒ 同 key 命中另一个项目的装配 = 脏命中。
        if not _is_missing_schema_error(exc):
            raise
        return 0
    if row is None:
        return 0
    return _as_int_or(row["max_sv"])


def _try_project_word_band_json(conn: sqlite3.Connection, project_id: str) -> str | None:
    """单连接读 ``projects.word_band_json`` 原文；列缺失 / 无项目 → None。"""
    try:
        row = conn.execute(
            "SELECT word_band_json FROM projects WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        # 0023 未跑过的极老库 → 列不存在 → 视为无覆盖（与无覆盖行为零差异）。
        # ⚠️ 收窄（2026-10-16 批次十）：只让「缺表/缺列」降级；锁 / I/O / 损坏上抛。
        # 静默吞 `database is locked` ⇒ 作者的字数带退回服务端默认，且零告警。
        if not _is_missing_schema_error(exc):
            raise
        return None
    if row is None:
        return None
    val = row["word_band_json"]
    return val if val else None


def _try_project_writing_bible(conn: sqlite3.Connection, project_id: str) -> str | None:
    """单连接读 ``projects.writing_bible`` 原文；列缺失 / 无项目 / 空白 → None。

    口径与主 SQL（``_PEEK_CHAPTER_SQL`` 的 ``pj.writing_bible``）逐字同形：圣经是
    **原文**（不进解析、不裁剪），因为它要同时喂给「装配 payload」与「缓存键指纹」
    两个消费点——两处必须同源同值（硬规则 2）。降级路径与主路径同形，
    否则极老库会算出另一种键形态导致脏命中。
    """
    try:
        row = conn.execute(
            "SELECT writing_bible FROM projects WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        # 0029 未跑过的极老库 → 列不存在 → 视为无圣经（与无圣经行为零差异）。
        # ⚠️ 收窄（2026-10-16 批次十）：只让「缺表/缺列」降级；锁 / I/O / 损坏上抛。
        # 圣经同时喂 payload 与缓存键指纹，静默吞故障 ⇒ 铁律整段消失且键维度失真。
        if not _is_missing_schema_error(exc):
            raise
        return None
    if row is None:
        return None
    val = row["writing_bible"]
    return val if val else None


def _try_active_canon_id(conn: sqlite3.Connection, project_id: str) -> str | None:
    """单连接读最新 active canon_id；表缺失 / 无 canon → None。"""
    try:
        row = conn.execute(
            """
            SELECT canon_id FROM reference_canons
            WHERE project_id = ? AND status = 'active'
            ORDER BY created_at DESC, canon_id DESC
            LIMIT 1
            """,
            (project_id,),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        # ⚠️ 收窄（2026-10-16 批次十）：docstring 只声称「表缺失 / 无 canon → None」；
        # 原裸 except 把锁 / I/O / 损坏一并吞成「无 canon」⇒ canon_id 是缓存键维度，
        # 静默归 None = 用「无 canon」的键形状去命中另一项目的装配。
        if not _is_missing_schema_error(exc):
            raise
        return None
    return row["canon_id"] if row else None


def _try_project_genre_pack_ref(conn: sqlite3.Connection, project_id: str) -> str | None:
    """单连接读项目题材包指纹 ``<pack_id>@<version>``；表/列缺失 / 未绑定 → None。

    指纹形态与 :data:`_PEEK_CHAPTER_SQL` 内联子查询逐字一致（``|| '@' ||``）——
    director 缓存键的题材包维度在两个路径（主 SQL / 降级逐项读）必须同形，
    否则降级路径会把键维度写成另一种形状导致脏命中。
    """
    try:
        row = conn.execute(
            """
            SELECT pj.genre_pack_id || '@' || gp.version AS genre_pack_ref
            FROM projects pj
            LEFT JOIN genre_packs gp ON gp.pack_id = pj.genre_pack_id
            WHERE pj.project_id = ?
            """,
            (project_id,),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        # 0025 未跑过的极老库（无 genre_packs 表 / 无 genre_pack_id 列）→ 未绑定。
        # ⚠️ 收窄（2026-10-16 批次十）：只让「缺表/缺列」降级。静默吞锁 / I/O ⇒
        # genre_pack_ref 归 None = **director 缓存键的题材包维度被写成 '__none__'**
        # ⇒ 换包后同 state_version 仍脏命中（硬规则 2「漏键 = 脏命中」）。
        if not _is_missing_schema_error(exc):
            raise
        return None
    if row is None:
        return None
    ref = row["genre_pack_ref"]
    return ref if ref else None


def _try_project_skills_ref(conn: sqlite3.Connection, project_id: str) -> str | None:
    """单连接读项目绑定 skill 指纹串；表缺失 / 未绑定 → None。

    串形态与 :data:`_PEEK_CHAPTER_SQL` 内联子查询**逐字一致**
    （``group_concat(skill_id || ':' || version || ':' || hex(name), '|')``）——缓存键
    的 skill 维度在两个路径（主 SQL / 降级逐项读）必须同形，否则降级路径会把键维度
    写成另一种形状导致脏命中（硬规则 2）。

    ⚠️ ``name`` 必须经 ``hex()`` 编码（2026-11-05 批次三十六 C-14）：``skills.name`` 是自由文本、
    可含 ``:`` / ``|``，直接拼会让分隔符切分歧义；``skill_id`` 的字符集被限死（不含
    分隔符），故 ``id:version:hex(name)`` 三段式无歧义。

    ⚠️ 顺序**不重要**：指纹函数内部按 ``skill_id`` 排序（见
    :func:`packages.core.context_engine.cache._fingerprint_skills`）⇒ 两条路径的
    ``group_concat`` 聚合顺序即便不同，也算出**同一个**指纹。
    """
    try:
        row = conn.execute(
            """
            SELECT group_concat(sk.skill_id || ':' || sk.version || ':' || hex(sk.name), '|') AS skills_ref
            FROM project_skills ps
            JOIN skills sk ON sk.skill_id = ps.skill_id
            WHERE ps.project_id = ?
            """,
            (project_id,),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        # 0032 未跑过的极老库（无 project_skills / skills 表）→ 未绑定。
        # ⚠️ 收窄：只让「缺表/缺列」降级。静默吞锁 / I/O ⇒ skills_fp 归 None =
        # **缓存键的 skill 维度被写成 '__none__'** ⇒ 换 skill 后同 state_version
        # 仍脏命中（硬规则 2「漏键 = 脏命中」）。
        if not _is_missing_schema_error(exc):
            raise
        return None
    if row is None:
        return None
    ref = row["skills_ref"]
    return ref if ref else None


def _peek_chapter_context_conn(
    conn: sqlite3.Connection, chapter_id: str, *, project_id: str | None = None,
) -> dict[str, Any]:
    """已持有连接时的 peek 实现（不关闭连接；供同连接复用）。"""
    try:
        row = conn.execute(
            _PEEK_CHAPTER_SQL,
            (project_id, project_id, project_id, project_id, project_id, chapter_id),
        ).fetchone()
    except sqlite3.Error:
        return _peek_chapter_context_degraded(conn, chapter_id, project_id)
    if row is None:
        return _empty_chapter_peek(chapter_id, project_id)
    return {
        "found": True,
        "chapter_id": chapter_id,
        "project_id": row["project_id"],
        "chapter_no": _as_int_or(row["chapter_no"]),
        "state_version": _as_int_or(row["state_version"]),
        "plan_json_raw": row["plan_json"],
        "outline_json_raw": (row["outline_json"] if "outline_json" in row.keys() else None),
        # 所属卷（迁移 0015 引入的列）——装配缓存键 `volume_scope` 的唯一来源。
        # 主 JOIN 一定带出该列；守卫只是为假行 / 极老库兜底（缺键 ⇒ None）。
        "volume_id": (row["volume_id"] if "volume_id" in row.keys() else None) or None,
        "word_band_json": row["word_band_json"] or None,
        "writing_bible": (row["writing_bible"] if "writing_bible" in row.keys() else None) or None,
        "active_canon_id": row["active_canon_id"] or None,
        "genre_pack_ref": row["genre_pack_ref"] or None,
        "skills_ref": (row["skills_ref"] if "skills_ref" in row.keys() else None) or None,
    }


def _read_fallback_chapter_row(
    conn: sqlite3.Connection, chapter_id: str,
) -> sqlite3.Row | None:
    """降级读章节行：先按**与主 JOIN 同形**的列集读（含 ``outline_json``），缺列再退三列版。

    ⚠️ 不能只留一条 SQL 靠外层 ``except`` 兜：``chapters`` 表在、而
    ``outline_json`` 列不在（0028 之前的库）时，缺列错误与缺表错误同属
    ``OperationalError`` —— 必须**逐档重试**，才能既保住大纲维度、又不把极老库
    读成空态。非「缺表/缺列」的故障（锁 / I/O / 损坏）照旧上抛，不在此静默降级
    （吞掉它们会让缓存键维度失真，见同文件其余 ``_try_*`` 的收窄注释）。
    """
    try:
        return conn.execute(_PEEK_CHAPTER_FALLBACK_SQL, (chapter_id,)).fetchone()
    except sqlite3.OperationalError as exc:
        if not _is_missing_schema_error(exc):
            raise
    return conn.execute(_PEEK_CHAPTER_FALLBACK_SQL_LEGACY, (chapter_id,)).fetchone()


def _peek_chapter_context_degraded(
    conn: sqlite3.Connection, chapter_id: str, project_id: str | None,
) -> dict[str, Any]:
    """JOIN 失败时的逐项降级读（语义与收敛前各 ``_peek_*`` 单函数一致）。

    ⚠️ 本路径是**缓存键维度**的来源之一，必须与主 JOIN 逐字同形（硬规则 2）：
    ``outline_json_raw`` 少一个 ⇒ ``outline_fp`` 恒 ``"none"`` ⇒ 改大纲脏命中。
    """
    try:
        row = _read_fallback_chapter_row(conn, chapter_id)
    except sqlite3.OperationalError as exc:
        # 只把「缺表/缺列」读成空态（连 chapters 表都没有的库）；锁 / I/O / 损坏
        # **一律上抛**——静默降级会让缓存键维度失真且零告警（与同文件其余 _try_*
        # 的收窄口径一致；2026-10-21 顺带收窄原 `except sqlite3.Error`）。
        if not _is_missing_schema_error(exc):
            raise
        return _empty_chapter_peek(chapter_id, project_id)
    if row is None:
        return _empty_chapter_peek(chapter_id, project_id)
    pid = project_id or row["project_id"]
    info = _empty_chapter_peek(chapter_id, pid)
    info.update({
        "found": True,
        "chapter_no": _as_int_or(row["chapter_no"]),
        "plan_json_raw": row["plan_json"],
        # 与主 JOIN 同形（0028+ 的库必有该列；更老的库由 _LEGACY 档读不到 → None）。
        "outline_json_raw": (
            row["outline_json"] if "outline_json" in row.keys() else None
        ),
        # 所属卷：FALLBACK 档（0028+，必然含 0015 引入的 volume_id）读得到；
        # 落到 _LEGACY 档（<0028）时缺键 ⇒ None ⇒ 键维写哨兵 "__none__"（见常量旁注释）。
        "volume_id": (
            row["volume_id"] if "volume_id" in row.keys() else None
        ) or None,
    })
    if pid:
        info["state_version"] = _project_max_state_version(conn, pid)
        info["word_band_json"] = _try_project_word_band_json(conn, pid)
        info["writing_bible"] = _try_project_writing_bible(conn, pid)
        info["active_canon_id"] = _try_active_canon_id(conn, pid)
        info["genre_pack_ref"] = _try_project_genre_pack_ref(conn, pid)
        info["skills_ref"] = _try_project_skills_ref(conn, pid)
    return info


def _peek_chapter_context(
    db_path: str | Path, chapter_id: str, *, project_id: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """单连接轻量预读（缓存键预判 + uncached 装配复用；V3.9 批次 2.3）。

    返回 ``{found, chapter_id, project_id, chapter_no, state_version, plan_json_raw,
    outline_json_raw, volume_id, word_band_json, writing_bible, active_canon_id,
    genre_pack_ref, skills_ref}``：

    - ``state_version`` = ``MAX(story_states.state_version)``（无快照 → 0），口径见
      :func:`_project_max_state_version`；
    - ``plan_json_raw`` / ``word_band_json`` / ``writing_bible`` 为 DB 原文（不做解析，
      避免破坏键稳定性）；``writing_bible`` 同时喂「装配 payload」与「缓存键指纹」
      （0029，见 :func:`resolve_author_intent`），两处同源同值；
    - ``volume_id`` = 当前章所属卷（``chapters.volume_id``，迁移 0015）；未挂卷 /
      旧库缺列 → ``None``。同卷过滤（近窗 3 + 上一章尾段 + 召回）**按它**决定是否
      加谓词，故它同时是装配输入与缓存键维度（2026-10-23 P0-1 候选 C：
      ``VolumeService.assign_chapter`` 只改该列 + ``updated_at``，**不推**
      ``state_version`` ⇒ 缺该维度时「先装配、后挂卷」会在同键上脏命中旧卷窗口）；
    - ``genre_pack_ref`` = 绑定题材包指纹 ``<pack_id>@<version>``（未绑定 / 极老库 → None），
      供 director 缓存键的题材包维度使用（题材库 P1a）；
    - ``skills_ref`` = 绑定 skill 集合指纹串 ``"<skill_id>:<version>|..."``
      （未绑定 / 极老库 → None），供 director / writer 缓存键的 skill 维度使用
      （0032；指纹计算见 :func:`packages.core.context_engine.cache._fingerprint_skills`）；
    - **降级范围**（批次十收窄后，与下列 helper 的 docstring 逐条同形）：仅「结构缺失」
      （缺表 / 缺列，即迁移未跑的极老库）才逐字段安全 fallback；``database is locked`` /
      ``disk I/O error`` / ``malformed`` / ``readonly`` 等**运行时故障一律上抛**——
      静默降级会让缓存键维度失真（脏命中）且零告警。连接打不开 → 全空态。
    - ``project_id`` 显式传入时以其为准（保留 ``_peek_chapter_no_state_version`` 旧语义）；
      传 None 则用章节行自带的 ``project_id``（唯一正确来源）。

    ``conn``（2026-10-22 批次二十三 · 热路径优化）：**可选的已持有连接**——传入时
    复用该连接（**不关闭**，关闭责任在调用方）；``None`` ⇒ 保持旧行为（自建连、
    用完即关）。

    ⚠️ **主 JOIN 与降级路径逐字同形**（硬规则 2）：两条路径都经
    :func:`_peek_chapter_context_conn` ⇒ 降级读（``_peek_chapter_context_degraded``）
    与主 JOIN **用同一条连接、同一套列** ⇒ 键维度形态一致。
    """
    if conn is not None:
        return _peek_chapter_context_conn(conn, chapter_id, project_id=project_id)
    try:
        own = get_connection(db_path)
    except Exception:  # noqa: BLE001 —— 打不开库 → 全空态（旧 _peek_project_id_* 同款）
        return _empty_chapter_peek(chapter_id, project_id)
    try:
        return _peek_chapter_context_conn(own, chapter_id, project_id=project_id)
    finally:
        own.close()


def _peek_project_context(db_path: str | Path, project_id: str | None) -> dict[str, Any]:
    """单连接读项目维度三标量（word_band_json / active_canon_id / state_version）。"""
    empty = {"word_band_json": None, "active_canon_id": None, "state_version": 0}
    if not project_id:
        return empty
    try:
        conn = get_connection(db_path)
    except Exception:  # noqa: BLE001
        return empty
    try:
        return {
            "word_band_json": _try_project_word_band_json(conn, project_id),
            "active_canon_id": _try_active_canon_id(conn, project_id),
            "state_version": _project_max_state_version(conn, project_id),
        }
    finally:
        conn.close()


def _peek_chapter_no_state_version(
    db_path: str | Path,
    project_id: str,
    chapter_id: str,
) -> tuple[int, int]:
    """轻量读 chapters.number + state_version；用于缓存键预判。

    返回 ``(chapter_no, state_version)``；任一缺失 → (0, 0)。
    V3.9 批次 2.3：薄封装 :func:`_peek_chapter_context`（单连接 JOIN）。
    """
    info = _peek_chapter_context(db_path, chapter_id, project_id=project_id)
    return info["chapter_no"], info["state_version"]


def _peek_chapter_no_state_version_plan(
    db_path: str | Path,
    project_id: str,
    chapter_id: str,
) -> tuple[int, int, Any]:
    """V2.0 Wave C P1-1：director 缓存键的轻量预读。

    返回 ``(chapter_no, state_version, plan_json_raw)``。
    ``plan_json_raw`` 是 DB 原文 str（不做解析，避免破坏键稳定性）；
    缺失 → ``None``。降级范围同 :func:`_peek_chapter_context`：**仅缺表 / 缺列**才逐字段
    fallback，锁 / I/O 等运行时故障上抛（批次十收窄）。
    V3.9 批次 2.3：薄封装 :func:`_peek_chapter_context`（单连接 JOIN）。
    """
    info = _peek_chapter_context(db_path, chapter_id, project_id=project_id)
    return info["chapter_no"], info["state_version"], info["plan_json_raw"]


def _peek_project_id_from_chapter(db_path: str | Path, chapter_id: str) -> str | None:
    """轻量读 chapters.project_id；用于缓存键预判（V3.9 批次 2.3：单连接 JOIN）。"""
    return _peek_chapter_context(db_path, chapter_id)["project_id"]


def _peek_project_word_band_json(
    db_path: str | Path, project_id: str | None,
) -> str | None:
    """轻量读 ``projects.word_band_json``；列缺失 / 异常 / 无项目 → None。

    供 build_writer_input 缓存键预判用——返回原文（JSON 字符串）以构造稳定指纹；
    解析失败不在此处处理（uncached 路径由 ``resolve_band_config`` 兜底）。
    """
    if not project_id:
        return None
    return _peek_project_context(db_path, project_id)["word_band_json"]


def _fingerprint_word_band_json(raw: str | None) -> str:
    """``projects.word_band_json`` 轻量指纹（用于 writer 缓存键）。

    None / 空串 → ``"none"``（稳定指纹）；非空 → sha256[:16]（与 plan_fp 同款风格）。
    """
    if not raw:
        return "none"
    h = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return h[:16]


def _peek_active_canon_id(
    db_path: str | Path, project_id: str | None,
) -> str | None:
    """轻量读该项目最新 active reference_canon 的 ``canon_id``；无 → None。

    表缺失（老库 / 迁移未跑）→ 返回 ``None``；与无 canon 行为一致。
    V3.9 批次 2.3：薄封装 :func:`_peek_project_context`（单连接）。
    """
    if not project_id:
        return None
    return _peek_project_context(db_path, project_id)["active_canon_id"]


def _safe_copy(value: Any) -> Any:
    """对 writer payload 的 list 字段做浅拷贝（dict 元素逐个 dict() 拷贝）。

    payload 中的字符字段（如 ``chapter`` / ``project``）不会被裁剪，不需要深拷贝；
    这里只需在裁剪前快照出被裁剪的 3 个键，防止后续 in-place 修改后无法量化
    before 体积。``copy.deepcopy`` 在 SQLite Row 等不可序列化对象上会失败，故
    采用「list 包浅拷贝 + dict 元素逐个 dict()」的折中：list 顶层新建避免共享
    引用；dict 元素新建避免子项共享。
    """
    import copy as _copy

    try:
        return _copy.copy(value)
    except Exception:  # noqa: BLE001
        if isinstance(value, list):
            return [dict(x) if isinstance(x, dict) else x for x in value]
        if isinstance(value, dict):
            return dict(value)
        return value
