"""Writer 输入装配——build_writer_input / _build_writer_input_paged
（拆分自 builders.py，2026-09-06 审查批次三）。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from packages.core.agent_runtime.prompts import active_prompt_label
from packages.core.db import get_connection, is_missing_schema_error
from packages.core.quality.wordcount import resolve_band_config, word_band

from .assembly_time_point import resolve_time_point_state, time_point_payload_meta
from .builders_common import (
    _AUTHOR_STYLE_SAMPLES_INSTRUCTION,
    _DEFAULT_STYLE_CONSTRAINTS,
    _DEFAULT_TARGET_WORD_COUNT,
    _GENRE_PACK_CONSUMER_WRITER,
    _HOOK_OPEN_STATUSES,
    _SKILL_CONSUMER_WRITER,
    _attach_assembly_meta,
    _author_style_samples,
    _build_trigger_corpus,
    _character_state_excerpts,
    _collect_touched_entity_ids,
    _fingerprint_word_band_json,
    _genre_pack_excerpt,
    _inject_scene_word_budget,
    _peek_chapter_context,
    _peek_project_id_from_chapter,
    _recent_prose_tail,
    _row_to_chapter,
    _safe_copy,
    _skill_excerpt,
    _world_state_excerpts,
    resolve_author_intent,
)
from .cache import (
    _FINGERPRINT_UNCACHED,
    _cache_get,
    _cache_namespace_tag,
    _cache_put,
    _fingerprint_author_intent,
    _fingerprint_plan_json,
    _fingerprint_scene_plan,
    _fingerprint_skills,
    _fingerprint_writing_bible,
    author_style_samples_fingerprint,
    chapter_title_fingerprint,
    characters_fingerprint,
    previous_draft_fingerprint,
    reveal_policies_fingerprint,
    with_fingerprint_conn,
    world_fingerprint,
)
from .canon import (
    _REFERENCE_CANON_CONSUMER_WRITER,
    _reference_canon_excerpt,
)
from .director_input import (
    _recall_passages,
)
from .forbidden_words import merge_forbidden_words
from .relevance import (
    _apply_relevance_trim,
    _resolve_relevance_trim,
)


def _merge_genre_style(
    style_constraints: Any,
    genre_inject: dict[str, Any] | None,
    *,
    has_author_style_samples: bool,
) -> dict[str, Any] | None:
    """题材包 ``style_constraints`` 段 → writer 的 ``style_constraints.genre_style``。

    规则（roadmap P1b §2「writer 文风消费」）：
    - 未绑定 / 题材包未声明文风段（``genre_inject`` 为 None）→ 返回 None（零注入）；
    - 既有 ``style_constraints`` 已含 ``genre_style`` → 返回 None（不覆盖既有键，
      保留调用方 / 项目级配置的显式优先权）；
    - 产出的子键自带溯源（``pack_id`` / ``version`` / ``source="<pack_id>@<version>"``）；
    - 既有 ``author_style_samples`` 非空时附 ``priority="below_author_style_samples"``
      ——作者本人样例优先于题材体例（题材体例只约束句式 / 用词风格的**下限**）。
    """
    if not isinstance(genre_inject, dict):
        return None
    style = genre_inject.get("style_constraints")
    if not isinstance(style, dict) or not style:
        return None
    if isinstance(style_constraints, dict) and "genre_style" in style_constraints:
        return None
    pack_id = genre_inject.get("pack_id")
    version = genre_inject.get("version")
    merged: dict[str, Any] = dict(style)
    merged.setdefault(
        "source",
        f"{pack_id}@{version}" if pack_id else "genre_pack",
    )
    if isinstance(pack_id, str) and pack_id:
        merged.setdefault("pack_id", pack_id)
    if isinstance(version, int) and not isinstance(version, bool):
        merged.setdefault("version", version)
    if genre_inject.get("__style_constraints_truncated__"):
        merged["__truncated__"] = True
    if has_author_style_samples:
        merged["priority"] = "below_author_style_samples"
    return merged


def _build_writer_input_uncached(
    db_path: str | Path,
    chapter_id: str,
    scene_plan: dict[str, Any],
    target_word_count: int,
    *,
    relevance_trim: bool = True,
    author_intent: str | None = None,
    prompt_label: str = "writer:v1",
    peek: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """无缓存版 writer 装配。

    ``prompt_label``（2026-09-16 版本口径统一）：payload ``prompt_version`` 字段的值。
    由 :func:`build_writer_input` 解析一次后透传——payload 与缓存键必须**同源同值**，
    否则又会出现「装配声明 v1、运行实为 v2」的漂移（见
    :func:`packages.core.agent_runtime.prompts.active_prompt_label`）。缺省值是历史
    默认（未 sync 的测试库 / 直接调用 uncached 的场景）。

    ``peek``（V3.9 批次 2.3）：调用方 :func:`_peek_chapter_context` 的单连接预读结果。
    传了就直接复用其 ``word_band_json`` 原文（省掉一次 projects 查询），不再二次读库。

    ``author_intent``（2026-09-16 F-10 修复）：作者对本章的硬性要求原文。非空时以
    ``{"raw": ...}`` 段进 payload 顶层（与 :func:`build_director_input` 的
    ``author_intent`` 段同形，便于下游统一消费）；空 / ``None`` → **不出现该键**
    （保持既有「缺省不出现键」纪律，避免下游误读为空覆盖）。

    2026-09-18（0029）：本函数收到的是**已解析**的作者意图——调用方
    :func:`build_writer_input` 已用 :func:`resolve_author_intent` 把「项目写作圣经
    基线 + 运行期增量」拼成单一原文。本函数只负责写进 payload，不做解析（缓存键与
    payload 的**同源同值**由调用方保证）。直接调用本函数的场景（测试 / 无缓存路径）
    传什么进什么，行为与改造前逐字一致。
    """
    conn = get_connection(db_path)
    try:
        chap_row = conn.execute("SELECT * FROM chapters WHERE chapter_id = ?", (chapter_id,)).fetchone()
        if chap_row is None:
            raise ValueError(f"chapter {chapter_id!r} not found")
        chapter = _row_to_chapter(chap_row)
        project_id = chapter["project_id"]
        # Sprint 15 / V1.3：取项目最近 ≤2 篇文风样例，每篇截断 ≤1000 字。
        style_samples = _author_style_samples(conn, project_id)
        # V3.7：项目级字数带覆盖（projects.word_band_json）。
        # 三条降级路径（逐条对应下面的分支，注释按分支改写以保持可复算）：
        #   ① 缺表 / 缺列（迁移未跑的极老库）→ 视为无覆盖；
        #   ② 值异常（JSON 合法但不是 dict）→ 视为无覆盖；
        #   ③ 解析失败（非法 JSON）→ 视为无覆盖。
        # ⚠️ ①②③ 之外的 DB 故障（锁 / I/O / 损坏 / 只读 / 磁盘满）**不再降级**
        # （2026-10-16 批次十收窄，原为裸 ``except sqlite3.OperationalError``）：
        # 静默丢掉项目字数带覆盖 ⇒ 本章按**模块默认字数带**写，而项目配置里作者亲手
        # 设的字数带没生效，且零告警（作者读到的字数与项目设置不一致，无从归因）。
        #   判别：tests/unit/test_db_error_scope_e3.py
        # ⚠️ **可达性如实登记**：生产唯一入口 :func:`build_writer_input` 恒传非 None 的
        # ``peek``（``_peek_chapter_context`` 返回的是字段齐全的 dict，见
        # ``builders_common/common.py::_empty_chapter_peek``）⇒ **本 except 在生产链路上
        # 不可达**，只有直接调 ``_build_writer_input_uncached`` / ``_build_writer_input_paged``
        # 而不传 peek 时才会命中（现有调用方：仓库内无，仅测试）。收窄照做（契约正确、
        # 防止将来新增无 peek 调用方时静默），但不要把它当成生产缺陷的修复。
        word_band_overrides: dict | None = None
        if peek is not None:
            # V3.9 批次 2.3：复用 peek 的单连接结果（同一行，口径与下面 SQL 一致）。
            wb_raw = peek.get("word_band_json")
        else:
            wb_raw = None
            try:
                prow = conn.execute(
                    "SELECT word_band_json FROM projects WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
            except sqlite3.OperationalError as exc:
                # ①②之外一律上抛（降级范围与上方注释逐条对齐）。
                if not is_missing_schema_error(exc):
                    raise
                prow = None
            if prow is not None:
                wb_raw = prow["word_band_json"]
        if wb_raw:
            try:
                parsed = json.loads(wb_raw)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, dict):
                word_band_overrides = parsed
        # Reference Canon：writer 消费 style_params（文风参数）。与 director 共用连接。
        reference_canon_inject, reference_canon_audit = _reference_canon_excerpt(
            conn, project_id, consumer=_REFERENCE_CANON_CONSUMER_WRITER,
        )
        # 题材库 P1b：writer 消费题材包 style_constraints（题材体例）。未绑定 /
        # 题材包未声明文风段 → (None, None)（零注入）。
        genre_pack_inject, genre_pack_audit = _genre_pack_excerpt(
            conn, project_id, consumer=_GENRE_PACK_CONSUMER_WRITER,
        )
        # 内部消费外部 skill：项目绑定的 skill 集合 → 独立新段 ``skills``
        #（与题材包双资源并存、互不覆盖；不塞进 style_constraints）。
        skill_inject, skill_audit = _skill_excerpt(
            conn, project_id, consumer=_SKILL_CONSUMER_WRITER,
        )
    finally:
        conn.close()

    director_plan = chapter.get("plan_json") or {}
    recent_prose_tail = _recent_prose_tail(db_path, chapter_id, 500)
    # V2.0 Wave B 任务二：Writer 触发扫描面 = chapter plan 关键文本 + scene_plan + 前一章尾段。
    # Writer 不读 previous_chapter_tail（由 director 装配），但 recent_prose_tail 是等价物；
    # scene_plan 是 director 没看过的额外信号（含本场参与角色 / 地点）。
    scene_text_parts: list[str] = []
    if isinstance(scene_plan, dict):
        for key in ("purpose", "location", "conflict", "turn"):
            v = scene_plan.get(key)
            if isinstance(v, str) and v.strip():
                scene_text_parts.append(v)
        chars = scene_plan.get("characters")
        if isinstance(chars, list):
            scene_text_parts.extend([str(x) for x in chars if isinstance(x, (str, int, float))])
    trigger_corpus = _build_trigger_corpus(chap_row, previous_tail_text=recent_prose_tail)
    if scene_text_parts:
        if trigger_corpus:
            trigger_corpus = trigger_corpus + "\n" + "\n".join(scene_text_parts)
        else:
            trigger_corpus = "\n".join(scene_text_parts)

    # 触发检测下放到 character/world excerpt（应用 aliases/inject_mode 策略）。
    # S3（2026-11-25）：补写/重产早期章时，角色状态侧切「该章之前」的时点快照
    # （定义侧仍取 DB 现值）。写最新章 ⇒ tp_result 为 None，逐字走原路径。
    tp_result = resolve_time_point_state(db_path, project_id, chapter.get("number"))
    conn2 = get_connection(db_path)
    try:
        character_excerpts = _character_state_excerpts(
            conn2, project_id, trigger_corpus=trigger_corpus,
            time_point_characters=(
                tp_result["state"].get("characters") if tp_result else None
            ),
            time_point_state_version=(
                tp_result["state_version"] if tp_result else None
            ),
        )
        world_excerpts = _world_state_excerpts(
            conn2, project_id, trigger_corpus=trigger_corpus,
        )
    finally:
        conn2.close()

    # V2.0 Wave C 任务一：writer 也注入 recalled_passages（与 director 共享同一关键词
    # 召回——scene_plan 不参与提取，避免 scene 局部信号污染跨章呼应）。
    # 位置过滤（2026-09-15）：只召回本章之前的正文——writer 与 director 同口径，
    # 否则重产早期章时后文片段会经召回混进正文（同 director 侧同款实证）。
    recalled_passages = _recall_passages(
        db_path, project_id, chapter_id, director_plan,
        current_chapter_no=int(chapter.get("number") or 0) or None,
    )

    # V3.7：writer payload 注入字数带——支持项目级覆盖（projects.word_band_json）。
    # 无覆盖（None / 列缺失 / JSON 非法）→ resolve_band_config(None) 返回模块默认，
    # word_band(...) 输出与原硬编码 word_band(target_word_count) 逐字段一致。
    _wb_low, _wb_high = word_band(target_word_count, **resolve_band_config(word_band_overrides))
    # S2 禁词单点（2026-11-28 F3）：writer 的 ``forbidden_words`` 必须是
    # 默认 ∪ 题材包，而不是只有硬编码默认——否则同一章在 writer / polisher /
    # review 三处收到三套禁词。题材包已在上面载入（零新增连接）。
    pack_style = (
        genre_pack_inject.get("style_constraints")
        if isinstance(genre_pack_inject, dict)
        else None
    )
    pack_forbidden = (
        pack_style.get("forbidden_words") if isinstance(pack_style, dict) else None
    )
    payload: dict[str, Any] = {
        "agent": "writer",
        "prompt_version": prompt_label,
        "knowledge_permissions": {
            "your_visibility": ["WRITER", "PUBLIC", "VISIBLE"],
            "forbidden_kinds": ["HIDDEN"],
        },
        "style_constraints": {
            **dict(_DEFAULT_STYLE_CONSTRAINTS),
            "forbidden_words": merge_forbidden_words(
                _DEFAULT_STYLE_CONSTRAINTS["forbidden_words"], pack_forbidden
            ),
        },
        "chapter": {
            "title": chapter.get("title"),
            "target_word_count": target_word_count,
            "expected_role": director_plan.get("expected_role") or "setup",
            "chapter_id": chapter_id,
            "word_band": {
                "low": _wb_low,
                "high": _wb_high,
            },
        },
        "director_plan": {
            "chapter_goal": director_plan.get("chapter_goal"),
            "core_conflict": director_plan.get("core_conflict"),
            "turning_point": director_plan.get("turning_point"),
            "key_beats": director_plan.get("key_beats", []),
            "notes_for_planner": director_plan.get("notes_for_planner"),
        },
        "scene_plan": _inject_scene_word_budget(scene_plan, target_word_count),
        "character_state_excerpts": character_excerpts,
        "world_state_excerpts": world_excerpts,
        # 2026-11 批次三十六 C-16：删掉两个**死字段**（硬规则 9 反向族：
        # 契约承诺存在 ≠ 数据源存在）。
        # - ``recent_prose.last_scene_excerpt``：恒为 ""，且**无正确数据源**——
        #   正文整章一份落 ``drafts.content``，v5 已明拍板不保留 SCENE 边界标记，
        #   无从切出「上一场戏结尾」；
        # - ``retrieved_memory``：恒为 []，数据其实在手（``recalled_passages``），
        #   但要伪造 ``memory_id/kind/relevance`` 并双份下发。
        # 提示词侧同步升版 ``writer-v6.md`` 删除这两条声明、补 ``recalled_passages``
        # 的如实声明（v5 未声明它 ⇒ 契约与实现此前已经错位）。
        # 缓存键**不加维度**：payload 少两个恒空键，不影响任何现有键维度的语义；
        # 而 ``prompt_label`` 升到 v6 本身会让缓存自然 miss。
        "recent_prose": {
            "last_chapter_excerpt": recent_prose_tail,
        },
        # Sprint 15 / V1.3：作者文风样例注入。空 list 时 writer 按空态处理。
        # 引导语作为顶层 instruction，与 sample 列表解耦，便于测试 / 未来 i18n。
        "author_style_samples": {
            "instruction": _AUTHOR_STYLE_SAMPLES_INSTRUCTION,
            "samples": style_samples,
        },
        # V2.0 Wave C 任务一：FTS 召回片段。无索引 / 无命中时为空 list。
        # 形状 ``[{chapter_id, chapter_no, snippet, rank}]``（retrieval.search）。
        # writer-v6 起已如实写进提示词 §5（v5 时提示词未声明它，契约与实现错位）。
        "recalled_passages": recalled_passages,
    }

    # 2026-09-16 F-10 修复：author_intent 槽位。此前 writer 装配无此参数——write
    # 端点收下的作者硬性要求（本书铁律 / 本章约束）全链无人读（新书01 ch1-6 实证）。
    # 非空时与 director 段同形写 ``{"raw": ...}``；空 / None → 不出现该键。
    if author_intent:
        payload["author_intent"] = {"raw": author_intent}

    # Reference Canon 注入：writer 消费 style_params（文风参数）。
    # 与 director 一致——无 canon 时不出现 reference_canon / _reference_canon_consumed。
    if reference_canon_inject is not None:
        payload["reference_canon"] = reference_canon_inject
    if reference_canon_audit is not None:
        payload["_reference_canon_consumed"] = reference_canon_audit

    # 题材库 P1b：题材体例合并进既有 style_constraints 的 ``genre_style`` 子键。
    # - **不覆盖**既有 style_constraints 键（默认语言 / 视角 / 禁用词等保持原值）；
    # - 既有 author_style_samples（作者本人样例）优先级更高 → 合并段带
    #   ``priority="below_author_style_samples"`` 标记（样例非空时）。
    genre_style = _merge_genre_style(
        payload["style_constraints"],
        genre_pack_inject,
        has_author_style_samples=bool(style_samples),
    )
    if genre_style is not None:
        payload["style_constraints"]["genre_style"] = genre_style
    if genre_pack_audit is not None:
        payload["_genre_pack_consumed"] = genre_pack_audit

    # 内部消费外部 skill：**独立新段** ``skills``（绝不塞进 style_constraints 等
    # 既有段）+ 溯源审计 ``_skills_consumed``。未绑定 / 无适用 skill → 两键皆不出现。
    if skill_inject is not None:
        payload["skills"] = skill_inject
    if skill_audit is not None:
        payload["_skills_consumed"] = skill_audit

    # P2 Context Engine：章节级相关性裁剪。默认开启，可在调用层 / 环境变量关闭。
    _apply_relevance_trim(
        payload,
        relevance_trim=relevance_trim,
        plan_json=director_plan,
        scene_plan=scene_plan,
    )
    # S3：时点读的可观测段（只在补写/重产早期章时出现；正常路径不加键 ⇒ 零行为变化）。
    tp_meta = time_point_payload_meta(tp_result)
    if tp_meta is not None:
        payload["story_state_time_point"] = tp_meta
    # V3.9 批次 2.1：附非注入侧元字段（只告警不阻断）。paged 路径会在二次裁剪后覆盖重算。
    return _attach_assembly_meta(payload)


@with_fingerprint_conn
def build_writer_input(
    db_path: str | Path,
    chapter_id: str,
    scene_plan: dict[str, Any],
    *,
    target_word_count: int = _DEFAULT_TARGET_WORD_COUNT,
    context_mode: str = "full",
    relevance_trim: bool | None = None,
    author_intent: str | None = None,
    namespace: str = "",
    _conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """组装 Writer 输入（agent-contracts §4.1 + Sprint 15/V1.3 author_style_samples
    + V2.0 Wave B 任务二 条件触发动态注入 + V2.0 Wave C 任务一 召回 + 任务二 缓存
    + V3.2 P2-1 分页模式 L0/L1/L2 裁剪 + P2 Context Engine 相关性裁剪）。

    参数新增（V3.2 P2-1）：
        context_mode：
            - ``"full"``（默认行为零变化）：返回与历史版本逐字段一致的完整 payload。
            - ``"paged"``：按 L0/L1/L2 分层裁剪——
                * L0 常驻：``world_rules`` 全量（硬设定）；
                * L1 近窗：``characters / locations / factions`` 按「最近
                  ``keep_recent_commits``（默认 3）个 commit 触达的全量 + 其余仅
                  id/name/status 摘要」裁剪；``hooks`` open 全量、resolved 仅留
                  最近 5 条摘要（与 observer trimmed 同口径）；``plot_events`` 保持
                  现有摘要链机制不变。
                * payload 顶层追加 ``context_mode="paged"`` 与 ``context_paging_stats``
                  裁剪统计。

    参数新增（P2 Context Engine）：
        relevance_trim：
            - ``True`` / ``False`` 显式开关本章相关性裁剪；
            - ``None``（默认）时读环境变量 ``NOVELOS_CONTEXT_RELEVANCE``：
              值为 ``off`` 时关闭，其他值开启。
            - 按本章 plan_json / scene_plan 中的 ``involved_characters`` /
              ``involved_locations`` 过滤角色与世界观条目；主角（protagonist）与
              ``inject_mode='always'`` 的实体始终完整保留；未命中实体降级为
              ``{id, name, relevance_summary: True}``。

    V2.0 Wave C P1-1 修复：缓存键追加 ``scene_fp``（scene_plan 序列化指纹）；
    不同 scene_plan 不再共享同一缓存条目——避免传不同 scene 时命中陈旧 writer 输入。
    不可序列化时 ``scene_fp == 'uncached'`` → 跳过缓存（直接走 uncached）。

    V3.2 P2-1：缓存键追加第 6 元 ``mode``（``"full"`` / ``"paged"``）——
    防止 paged/full 模式共享同一缓存条目而命中陈旧结构。

    P2 Context Engine：缓存键追加第 7 元 ``relevance``（``"on"`` / ``"off"``）——
    防止 relevance_trim 开关/环境变量变化导致脏命中。

    V3.9 批次 1.4 修复：缓存键追加 ``target_word_count`` 原文（int）——它决定
    ``chapter.target_word_count`` / ``chapter.word_band`` / 每 scene ``target_words``，
    旧键缺这一维度会让不同目标字数互相脏命中。

    题材库 P1b：键尾（命名空间前）追加 ``genre_pack_ref``（项目绑定题材包的
    ``<pack_id>@<version>`` 指纹；未绑定 → ``'__none__'``）。题材体的
    ``style_constraints`` 经 ``genre_style`` 子键进 payload，换包 / 换版本必须
    各自 miss，否则 writer 读到旧题材体例（与 director 键同形的 V3.9 批次 1B 教训）。

    内部消费外部 skill（0032）：键再追加 ``skills_fp``（项目绑定 skill 集合的指纹，
    **含 id 与 version**；未绑定 → ``'__none__'``）。skill 集合进 payload 的**独立
    新段** ``skills`` ⇒ 必须进键（硬规则 2）：换 skill / 改 skill payload
    （PUT ⇒ version 自增）/ 改绑定集合都必须 miss，否则 writer 拿着改之前的旧手艺
    写正文。口径与 director 键逐字同形。

    2026-10-22（批次十九）：键再追加 ``style_fp``（作者文风样例内容指纹，见
    :func:`...cache.author_style_samples_fingerprint`）。项目级「作者本人散文样例」
    进 payload 的 ``author_style_samples.samples`` 段，而新增 / 删除样例只写
    ``author_style_samples`` 表、**不推 state_version** ⇒ 缺该维度时改样例后同
    state_version 重跑该章会命中旧装配 ⇒ 正文不按作者文风写，**零告警**
    （硬规则 2 的同形状第 4 次：plan_json → prompt_label → chars_fp → style_fp）。

    ``namespace``（关键词参数，默认 ``""``）：键尾命名空间标记。``preview_context``
    传 ``"preview"`` 拆开 dry-run 与生产的键空间（预览默认 2200 字 / 空 scene），
    生产调用不传即保持原行为。命中返回**深拷贝**，调用方可安全就地改写。

    V3.9 批次 2.3：键预判从 4 个 ``_peek_*``（project_id / chapter_no+state_version /
    word_band / canon 各建一连接，其中 state_version 走 StoryStateService 解析整份
    snapshot_json）收敛为单连接单条 JOIN 的 :func:`_peek_chapter_context`；peek 结果
    透传给 uncached 装配复用（word_band_json 原文 / project_id），命中路径 DB 连接
    5 → 1。

    2026-09-16 F-10 修复（author_intent 死参数）：新增 ``author_intent`` 关键词
    参数（默认 ``None``）。write 端点收下的作者硬性要求此前全链无人读——writer
    payload 无该段、prompt 无该字段（新书01 ch1-6 实证：本书铁律一个模型都没看见）。
    现非空时以 ``author_intent.raw`` 进 payload 顶层（与 director 段同形）；空 /
    ``None`` → 不出现该键。键尾（命名空间前）追加 ``intent_fp`` 维度——否则改意图后
    同 state_version 会脏命中旧装配（硬规则 2「凡进 payload 的装配参数必须入键」，
    与 director 键的 V3.9 批次 1.4 教训同形）。

    2026-09-18（0029 项目写作圣经）：``author_intent`` 不再是 payload 的直接来源，
    而是与 ``projects.writing_bible`` 一起经 :func:`resolve_author_intent` 解析成
    **单一原文**（无圣经 → 逐字等于 ``author_intent``，存量行为零变化）后再进
    payload。解析在此处发生一次，结果同时喂 payload 与键维度：
    ``intent_fp`` = 运行期原文指纹、``bible_fp`` = 圣经原文指纹——两个来源各自
    独立入键，任一变化都 miss。**缺 ``bible_fp`` 会让「改圣经后同 state_version」
    脏命中旧装配**（正是本次要修的同类形状，硬规则 2）。

    2026-10-16（E1，外部报告「角色圣经写闺蜜、正文里却是业务员」）：键再追加
    ``chars_fp``（:func:`...cache.characters_fingerprint`）。``characters.core_json``
    整份进 payload 的 ``character_state_excerpts.core_json``，而角色页的新增 / 改设定
    不写 story_state、不推 ``state_version`` ⇒ 缺该维度时改角色后**重跑同一章**
    （同 chapter_no + 同 state_version）会命中旧装配，正文沿用改动前的角色设定。
    ⚠️ 边界：写**新章**时 ``chapter_no`` 维度本就不同 ⇒ 旧实现也不脏命中。
    判别：``tests/unit/test_e1_character_cache_key.py``（含「只 bump updated_at
    必须仍命中」的反向不变量，防拿时间戳当指纹的假修）。

    2026-10-24（R-2）：键再追加 **前章草稿内容指纹** ``prev_draft_fp``。
    ``recent_prose.last_chapter_excerpt``（上一章正文尾段 500 字）进 writer payload，
    而**草稿写路径不推** ``state_version``（``drafts`` 表由 ``ChapterService.create_draft``
    写，commit 才推）⇒ 前章**重出稿但未 commit**时旧键里没有任何维度会变 ⇒
    同 ``state_version`` + 同 ``chapter_no`` 重跑本章**命中旧装配** ⇒ 正文按改动前的
    上一章尾段衔接，**零告警**。
    与 director 侧 ``previous_chapter_tail``（同一份前章最新草稿）**同源同函数**
    （:func:`...cache.previous_draft_fingerprint`）⇒ 两侧指纹值逐字相同。
    ⚠️ **不走「写路径推 version」**：草稿写频次极高（每次改稿都写一行）⇒ 推 version
    会让整个项目所有章的装配缓存全部失效（命中率塌方）⇒ 本批拍板走**键维度**。
    判别：``tests/unit/test_ctx_d_prev_draft_key.py``。
    """
    if context_mode not in ("full", "paged"):
        raise ValueError(
            f"context_mode must be 'full' or 'paged', got {context_mode!r}"
        )
    relevance_trim_final = _resolve_relevance_trim(relevance_trim)
    # V3.9 批次 2.3：键预判从 4 个 ``_peek_*``（4 连接，其一解析整份快照）收敛为
    # 单连接单条 JOIN；peek 结果复用给 uncached 装配（word_band_json 原文）。
    peek = _peek_chapter_context(db_path, chapter_id, conn=_conn)
    project_id = peek["project_id"]
    chapter_no = peek["chapter_no"]
    state_version = peek["state_version"]
    scene_fp = _fingerprint_scene_plan(scene_plan)
    relevance_flag = "on" if relevance_trim_final else "off"
    # V3.7：缓存键追加 wb_fp（项目字数带覆盖指纹）——同一项目改 word_band_json 后
    # payload.chapter.word_band 会变；旧键命中会拿到陈旧 word_band。无覆盖项目指纹恒为
    # "none"，与现状行为完全一致。
    wb_fp = _fingerprint_word_band_json(peek["word_band_json"])
    # F5 修复：缓存键追加 active canon_id；拆书落新 canon 后旧 writer 装配缓存自然失效。
    active_canon_id = peek["active_canon_id"] or "__none__"
    # 题材库 P1b：缓存键追加题材包指纹（``<pack_id>@<version>``，未绑定 → ``__none__``）。
    # 题材包 style_constraints（genre_style）进 payload ⇒ 必须进键：换包 / 换版本
    # （PUT 改 payload → version 自增）/ 绑定 / 解绑都要 miss，否则旧装配脏命中
    # （与 director 键同形的单点口径，见 ``_peek_chapter_context``）。
    genre_pack_ref = peek["genre_pack_ref"] or "__none__"
    # 版本口径统一（2026-09-16）：payload 声明的 prompt_version 取 ACTIVE 提示词行
    # 的真值（本模块此前硬编码 "writer:v1"，writer 升 v2 后 payload 仍声明 v1 →
    # 模型照抄回声 → save_draft 采信回声 → drafts 落 v1，而 ai_call_logs 记 v2）。
    # 解析一次、同时喂 payload 与缓存键（进了 payload 就必须进键，硬规则 2）。
    prompt_label = active_prompt_label(db_path, "writer", fallback="writer:v1")
    # 2026-09-16 F-10 修复：缓存键追加 author_intent 指纹（``_fingerprint_author_intent``，
    # None → 'none' / 空串按原文）。作者硬性要求进 payload（author_intent 段）⇒ 必须
    # 进键：改意图必须 miss，否则新意图读到旧意图的装配（硬规则 2；与 director 键同形）。
    # 该指纹由函数形参直接算出（不依赖 peek）——主 JOIN 与降级路径的键形态逐字同形。
    intent_fp = _fingerprint_author_intent(author_intent)
    # 2026-09-18（0029）：项目写作圣经与运行期意图一起决定 payload 的 author_intent
    # 原文 ⇒ 圣经也要有自己的键维度（`bible_fp`，None → 'none'）。解析单点在此：
    # 解析结果既进 payload（经 uncached / paged 透传）又决定 intent_fp/bible_fp，
    # 「payload 与键同源同值」由同一处代码保证。
    writing_bible = peek.get("writing_bible")
    bible_fp = _fingerprint_writing_bible(writing_bible)
    effective_intent = resolve_author_intent(writing_bible, author_intent)
    # 2026-10-16（E1）：缓存键追加角色内容指纹 ``chars_fp``。``characters.core_json``
    # 整份进 payload 的 ``character_state_excerpts.core_json``，而角色页的新增 / 改设定
    # （``CharacterService.create / update``）**不写 story_state、不推 state_version**
    # ⇒ 旧键里没有任何维度会因角色改动而变 ⇒ 同 state_version + 同 chapter_no 重跑本章
    # 命中旧装配 ⇒ 正文沿用改动前的角色设定（外部报告实证：角色圣经写「闺蜜」，
    # 正文里该角色却以业务员出场）。与 0028 ``outline_json`` 同形的硬规则 2 违规。
    # 放在 prompt_label 之前，使键尾两元（prompt 标签 / 命名空间标记）语义不变。
    # 2026-10-22（批次二十三 · 热路径优化）：五个指纹**共用一条连接**（原先每个
    # 指纹函数各自 ``get_connection(...)`` ⇒ 一次装配开 5~6 条连接；AGENTS 坑区登记
    # ``chars_fp`` 单独一项 +4.05ms/+64%，85% 的增量是**多开一次连接**而非多查一次
    # 数据）。口径与逐个调用**逐字相同** ⇒ 指纹值不变（连接由装饰器持有并关闭）。
    chars_fp = characters_fingerprint(db_path, project_id, conn=_conn)
    # ⚠️ **2026-10-16 批次十一**：`plan_json` 进 payload（``director_plan`` 四字段 +
    # ``chapter.expected_role`` + **触发扫描语料** ``_build_trigger_corpus``）却**从未入键**
    # —— director 键有 ``plan_fp``、writer 键没有，是 ``chars_fp`` 的**逐字同形**
    # （硬规则 2「凡进 payload 的装配参数必须入键」）。后果：改大纲 / 重排计划后，
    # 同 state_version + 同 chapter_no 重跑 writer ⇒ 命中旧装配 ⇒ 连「本章该注入
    # 哪些角色」都停留在改计划之前（触发语料是 ``plan_json`` 拼出来的）。
    plan_fp = _fingerprint_plan_json(peek.get("plan_json_raw"))
    # 内部消费外部 skill：项目绑定 skill 集合的指纹（**含 id 与 version**；未绑定 ⇒
    # ``"__none__"``）。该集合进 payload 的**独立新段** ``skills`` ⇒ 必须进键
    # （硬规则 2，与 director 键逐字同形）：换 skill / 改 skill payload（version
    # 自增）/ 改绑定集合都必须 miss，否则 writer 拿着改之前的旧手艺写正文。
    skills_fp = _fingerprint_skills(peek.get("skills_ref"))
    # 2026-10-21（P1-3 / P1-4）：缓存键追加**世界观三表**与 **reveal_policies** 内容指纹。
    # 两者都是装配输入却原先无键维度：
    #   - ``_world_state_excerpts`` 整份读 locations / factions / world_rules 进 payload；
    #   - ``_filter_hidden_by_reveal_policies`` 按 reveal_policies 裁剪 HIDDEN 实体。
    # 而 ``packages/domain/**`` 内没有任何 story_states 写入（PATCH 设定 / 新增策略都不推
    # state_version），缓存失效又只在 commit 后按章兜底 ⇒ 改设定或加一条 planned+reader
    # 策略后重跑同一章会命中旧装配（前者正文沿用旧设定，后者 HIDDEN 角色**剧透**）。
    # 与 ``chars_fp`` 逐字同形，同样放在 prompt_label 之前保持键尾两元语义不变。
    world_fp = world_fingerprint(db_path, project_id, conn=_conn)
    reveal_fp = reveal_policies_fingerprint(db_path, project_id, conn=_conn)
    # 2026-10-22（批次十九）：缓存键追加**作者文风样例**内容指纹 ``style_fp``。
    # ``_author_style_samples`` 把项目最近 ≤2 篇「作者本人散文样例」注入 payload 的
    # ``author_style_samples.samples`` 段；而作者新增 / 删除样例走
    # ``api/routers/author_style_samples.py`` 的 INSERT / DELETE —— **只写该表、
    # 不推 story_states.state_version** ⇒ 缺该维度时改样例后重跑同一章
    # （同 state_version + 同 chapter_no）命中旧装配 ⇒ 正文不按作者文风写、
    # 且 ``style_constraints.genre_style`` 的 ``priority`` 标记不同步，**零告警**
    # （与 chars_fp / world_fp / reveal_fp 逐字同形的硬规则 2 违规）。
    # ⚠️ **位置刻意不紧邻 prompt_label**：writer 键的
    # ``target_word_count…chars_fp,`` 与 ``world_fp…prompt_label,`` 两行是既有
    # 突变规格 ``e1_character_cache_key.py::E1-1`` 与
    # ``l7_skill_cache_key.py::SKILL-KEY-2`` 的**锚点原文**（AGENTS 坑区
    # 「改一个模块会打断既有突变规格的锚点 ⇒ 执行器会 [ABORT]」）⇒ 本维度落在
    # 那两行之外的空位，避免打断既有规格；键尾两元（prompt 标签 / 命名空间标记）
    # 语义不变（仍在 prompt_label 之前）。
    style_fp = author_style_samples_fingerprint(db_path, project_id, conn=_conn)
    # 2026-10-22（批次二十一 P0-1-B）：缓存键追加**本章标题**内容指纹 ``title_fp``。
    # ``chapter.get("title")`` 进 writer payload 的 ``chapter`` 段，且章标题**被
    # prompt 契约显式承诺**给模型（``docs/agents/prompts/writer-v5.md`` §5 与示例
    # ``"title": "夜叩青石"``）；而改章标题走 ``PATCH /api/chapters/{id}`` ⇒
    # ``domain/chapter/service.py`` 的 ``UPDATE chapters`` **不推 state_version**
    # ⇒ 缺该维度时改标题后同 state_version 重跑该章命中旧装配 ⇒
    # 正文按改动前的标题写，**零告警**（与 chars_fp / style_fp 同形）。
    # ⚠️ **位置刻意单独成行**：writer 键的 ``scene_fp…style_fp,`` /
    # ``target_word_count…chars_fp,`` / ``world_fp…prompt_label,`` 三行是既有突变
    # 规格 ``STYLE-KEY-1`` / ``E1-1`` / ``SKILL-KEY-2`` 的**锚点原文**
    # （AGENTS 坑区「改一个模块会打断既有突变规格的锚点 ⇒ 执行器 [ABORT]」）
    # ⇒ 本维度落在身份行之后的**空行**上；键尾两元（prompt 标签 / 命名空间标记）
    # 语义不变。
    title_fp = chapter_title_fingerprint(db_path, chapter_id, conn=_conn)
    # 2026-10-23（P0-1 候选 C）：缓存键追加**所属卷**维度 ``volume_scope``。
    # writer 的三处取数（上一章正文尾段 ``_recent_prose_tail`` / 摘要链 / FTS 召回）都
    # 按 ``chapters.volume_id`` 做同卷过滤（快穿冷开场，见 ``builders_common/summaries.py``
    # 与 ``retrieval/service.py``），而 ``VolumeService.assign_chapter`` 只改该列 +
    # ``updated_at``、**不推** ``state_version`` ⇒ 缺该维度时「先装配、后挂卷」会在同键上
    # 命中旧卷窗口（正文把上一世尾段倒灌进新卷首章，硬规则 2 的同形又一次）。
    # 哨兵：未挂卷 / 旧库缺列 → ``"__none__"``（= 不过滤，旧行为逐字保留）。
    # ⚠️ 位置：单独成行、落在身份行之后——既有突变规格 ``E1-1`` / ``SKILL-KEY-2`` /
    # ``STYLE-KEY-1`` / ``TITLE-KEY-1`` 的锚点原文在那几行，不得改动。
    volume_scope = peek.get("volume_id") or "__none__"
    # 2026-10-24（R-2）：键追加**前章草稿内容指纹** ``prev_draft_fp``。
    # ``recent_prose.last_chapter_excerpt``（上一章正文尾段 500 字）进 writer payload，
    # 而**草稿写路径不推 state_version**（``drafts`` 表由 ``ChapterService.create_draft``
    # 写，commit 才推）⇒ 前章**重出稿但未 commit**时旧键里没有任何维度会变 ⇒
    # 同 state_version + 同 chapter_no 重跑本章**命中旧装配** ⇒ 正文按改动前的上一章
    # 尾段衔接，零告警。
    # ⚠️ **不走「写路径推 version」**：草稿写频次极高（每次改稿都写一行）⇒ 推 version
    # 会让整个项目所有章的装配缓存全部失效（命中率塌方）⇒ 本批拍板走**键维度**。
    # 与 director 侧 ``previous_chapter_tail``（同一份前章最新草稿）**同源同函数**
    # （``cache.previous_draft_fingerprint``）⇒ 两侧指纹值逐字相同。
    # ⚠️ 位置：单独成行、落在 ``title_fp,`` 之后——既有突变规格 ``VOL-2`` 的锚点原文是
    # ``volume_scope,`` + ``title_fp,`` 两行、``TITLE-KEY-1`` 的锚点原文是 ``title_fp,``
    # 单行 ⇒ **不得**打断（新增行落在其后，不改既有行）。
    prev_draft_fp = previous_draft_fingerprint(
        db_path, project_id, chapter_no, conn=_conn,
    )
    cache_key = (
        project_id or "", state_version, chapter_no, "writer",
        volume_scope,
        title_fp,
        prev_draft_fp,
        scene_fp, context_mode, relevance_flag, wb_fp, active_canon_id, style_fp,
        target_word_count, genre_pack_ref, intent_fp, bible_fp, chars_fp,
        world_fp, reveal_fp, plan_fp, skills_fp, prompt_label,
        _cache_namespace_tag(namespace),
    )
    # 不可序列化（scene_fp / intent_fp / bible_fp / chars_fp / world_fp / reveal_fp /
    # style_fp / title_fp / skills_fp / prev_draft_fp == 'uncached'）→ 跳过缓存，避免不同
    # 原文落在同一占位键上互相脏命中（与 director 的 cacheable 判定同款）。
    cacheable = (
        scene_fp != _FINGERPRINT_UNCACHED
        and intent_fp != _FINGERPRINT_UNCACHED
        and bible_fp != _FINGERPRINT_UNCACHED
        and chars_fp != _FINGERPRINT_UNCACHED
        and world_fp != _FINGERPRINT_UNCACHED
        and reveal_fp != _FINGERPRINT_UNCACHED
        and style_fp != _FINGERPRINT_UNCACHED
        and plan_fp != _FINGERPRINT_UNCACHED
        and skills_fp != _FINGERPRINT_UNCACHED
        and title_fp != _FINGERPRINT_UNCACHED
        and prev_draft_fp != _FINGERPRINT_UNCACHED
    )
    if cacheable:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached
    if context_mode == "paged":
        payload = _build_writer_input_paged(
            db_path, chapter_id, scene_plan, target_word_count,
            relevance_trim=relevance_trim_final,
            author_intent=effective_intent,
            prompt_label=prompt_label,
            peek=peek,
        )
    else:
        payload = _build_writer_input_uncached(
            db_path, chapter_id, scene_plan, target_word_count,
            relevance_trim=relevance_trim_final,
            author_intent=effective_intent,
            prompt_label=prompt_label,
            peek=peek,
        )
    if cacheable:
        _cache_put(cache_key, payload)
    return payload


# writer 分页模式常量
_WRITER_KEEP_RECENT_COMMITS = 3  # 默认扫描 commit 数；与 observer 对齐
_WRITER_RESOLVED_HOOKS_KEEP = 5  # resolved hooks 保留上限；与 observer 对齐
# writer 分页触达实体「未命中 touched」的极简摘要口径（与 observer 区分——observer
# 处理 snapshot 内嵌结构，writer 处理 excerpt dict 列表）。
_SUMMARY_KEYS_CHARACTER = ("character_id", "name", "role")
_SUMMARY_KEYS_LOCATION = ("location_id", "name")
_SUMMARY_KEYS_FACTION = ("faction_id", "name")
_SUMMARY_KEYS_HOOK = ("hook_id", "name", "status")


def _summarize_character_for_writer(char: dict[str, Any]) -> dict[str, Any]:
    """writer 分页模式：未触达 character 的极简摘要（仅 id/name/role）。"""
    return {
        "character_id": char.get("character_id"),
        "name": char.get("name"),
        "role": char.get("role"),
        "summary_marker": True,  # 标记摘要项，便于测试与未来 i18n
    }


def _summarize_location_for_writer(loc: dict[str, Any]) -> dict[str, Any]:
    return {
        "location_id": loc.get("location_id"),
        "name": loc.get("name"),
        "summary_marker": True,
    }


def _summarize_faction_for_writer(fac: dict[str, Any]) -> dict[str, Any]:
    return {
        "faction_id": fac.get("faction_id"),
        "name": fac.get("name"),
        "summary_marker": True,
    }


def _summarize_hook_for_writer(h: dict[str, Any]) -> dict[str, Any]:
    return {
        "hook_id": h.get("hook_id"),
        "name": h.get("name"),
        "status": h.get("status"),
    }


def _audience_blocks_writer(audience: str) -> bool:
    """V3.3 P0-2：判断 reveal_policy.audience 是否对 writer 视角构成「不可见」。

    设计决策（任务书口径）：
    - 任务书定义：对 ``visibility='HIDDEN'`` + ``status='planned'`` + ``audience``
      含 ``'reader'`` 的 reveal_policy → 实体从 writer 裁剪后集合移除（连摘要
      也不留，避免 prompt 注入时泄露）。
    - writer 视角 = 通用读者（无角色绑定），按 audience 中是否含 ``reader`` 判定
      「这条 policy 的受众是否覆盖 writer」：
        * audience 含 ``reader`` → writer 属于受众 → 触发过滤（HIDDEN 实体不
          应在 writer payload 中泄露）；
        * audience 仅含 ``character:<id>``（无 reader）→ writer 不属于该受众
          → 不触发过滤（writer 不需为此策略担忧；但若实体 visibility=HIDDEN
          且无任何 reader-audience policy，则仍按既有逻辑处理）；
        * 空 / 未知 → 保守按"不触发"处理。

    返回 True 表示该 policy 对 writer 构成可见性阻断。
    """
    if not isinstance(audience, str) or not audience.strip():
        return False
    parts = [p.strip() for p in audience.split(",") if p.strip()]
    if not parts:
        return False
    has_reader = any(p == "reader" for p in parts)
    return has_reader


def _filter_hidden_by_reveal_policies(
    db_path: str | Path,
    project_id: str | None,
    payload: dict[str, Any],
) -> int:
    """V3.3 P0-2 知识权限补全：HIDDEN 实体按 reveal_policies 二次过滤（writer 上下文）。

    规则：
    - ``reveal_policies`` 中存在 ``status='planned'`` 且 ``audience`` 含 ``'reader'``
      的策略，策略对应实体 ``visibility='HIDDEN'`` 时，该实体从裁剪后集合中**移除**（连
      摘要也不留——摘要仍会泄露名字/id，可能触发 writer 误用）。
    - 适用范围：writer paged 装配下的 ``character_state_excerpts`` 与
      ``world_state_excerpts.locations / .active_factions``（L0 world_rules 与 L2
      信号不动）。
    - **observer 路径不动**：observer 是作者视角，需要看到 HIDDEN 实体；详见
      ``build_observer_input`` docstring「设计决策」节。
    - **零破坏**：无任何 planned reader-policy 时，函数快速返回 0，payload 不变。

    返回：被移除的实体数（用于 stats.hidden_filtered）。
    """
    if not project_id:
        return 0
    try:
        conn = get_connection(db_path)
    except sqlite3.OperationalError as exc:
        # ⚠️ 收窄（2026-10-16 批次十）：建连失败只在「结构缺失」时降级为「不阻断装配」。
        # 原为裸 ``except Exception``——锁 / I/O / 损坏会被读成「没有 reveal policy
        # ⇒ 无需过滤」，而本函数的**降级方向是信息泄露**（不是「少注入点东西」，
        # 而是「本该拦住的 HIDDEN 实体被原样放进 writer 上下文」），比别处的降级更糟。
        if not is_missing_schema_error(exc):
            raise
        return 0
    except Exception:  # noqa: BLE001 —— 非 DB 异常维持既有降级（非本条债的处置面）
        return 0
    try:
        rows = conn.execute(
            """
            SELECT target_kind, target_id, audience FROM reveal_policies
            WHERE project_id = ? AND status = 'planned'
            """,
            (project_id,),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        # 极老库（0014 未跑 ⇒ 缺 reveal_policies 表）→ 不阻断装配。
        # ⚠️ 收窄（2026-10-16 批次十）：原为裸 ``except sqlite3.OperationalError``，
        # 而本注释只声称覆盖「表不存在」——捕获范围比注释主张宽。锁 / I/O / 损坏上抛：
        # 它们**不是**「没有 planned policy」，而是「有 policy 但读不到」，静默返回 0
        # 会把 HIDDEN 实体连摘要一起留在 writer 上下文（剧透进正文）。
        #   判别：tests/unit/test_db_error_scope_e3.py
        if not is_missing_schema_error(exc):
            raise
        return 0
    finally:
        conn.close()

    # 收集「planned reader-audience policy」对应的实体 ID；按 kind 分桶
    # audience 字段语义（0014 DDL DEFAULT 'reader'）：
    #   - 'reader' / 包含 'reader' 子串 → 全 reader 视角可见 → writer 不应注入
    #   - 'character:<id>' / 包含 'character:<id>' 子串 → 仅该角色视角可见
    #     → writer（无角色绑定）同样不应注入（视为对 writer 不可见，与 reader
    #     等价的"非 writer"读者视角；保守策略：含 reader 或 character:* 任一即过滤）
    #   - 复杂混合由 comma-split 后逐项判断
    planned_chars: set[str] = set()
    planned_locs: set[str] = set()
    planned_facs: set[str] = set()
    for r in rows:
        kind = r["target_kind"]
        tid = r["target_id"]
        aud = r["audience"] or ""
        if not isinstance(kind, str) or not isinstance(tid, str):
            continue
        if not _audience_blocks_writer(aud):
            continue
        if kind == "character":
            planned_chars.add(tid)
        elif kind == "location":
            planned_locs.add(tid)
        elif kind == "faction":
            planned_facs.add(tid)
        # world_rule/event/hook/debt/relationship 在 writer 装配无 excerpt 输出，不参与

    if not (planned_chars or planned_locs or planned_facs):
        return 0

    # 校验实体本身 visibility='HIDDEN'（planned policy 不一定作用于 HIDDEN 实体——
    # 这里只过滤「既被 policy 约束 planned+reader 又是 HIDDEN」的子集，避免误删）
    try:
        conn2 = get_connection(db_path)
    except sqlite3.OperationalError as exc:
        # 同上：建连失败只在「结构缺失」时降级；锁 / I/O / 损坏上抛
        # （降级方向是 HIDDEN 实体泄露，见本函数 docstring）。
        if not is_missing_schema_error(exc):
            raise
        return 0
    except Exception:  # noqa: BLE001 —— 非 DB 异常维持既有降级（非本条债的处置面）
        return 0
    try:
        hidden_chars: set[str] = set()
        if planned_chars:
            placeholders = ",".join("?" for _ in planned_chars)
            for r in conn2.execute(
                f"SELECT character_id FROM characters "
                f"WHERE visibility='HIDDEN' AND character_id IN ({placeholders})",
                list(planned_chars),
            ).fetchall():
                hidden_chars.add(r["character_id"])
        hidden_locs: set[str] = set()
        if planned_locs:
            placeholders = ",".join("?" for _ in planned_locs)
            for r in conn2.execute(
                f"SELECT location_id FROM locations "
                f"WHERE visibility='HIDDEN' AND location_id IN ({placeholders})",
                list(planned_locs),
            ).fetchall():
                hidden_locs.add(r["location_id"])
        hidden_facs: set[str] = set()
        if planned_facs:
            placeholders = ",".join("?" for _ in planned_facs)
            for r in conn2.execute(
                f"SELECT faction_id FROM factions "
                f"WHERE visibility='HIDDEN' AND faction_id IN ({placeholders})",
                list(planned_facs),
            ).fetchall():
                hidden_facs.add(r["faction_id"])
    except sqlite3.OperationalError as exc:
        # ⚠️ 收窄（2026-10-16 批次十）：原为裸 ``except sqlite3.OperationalError``
        # **且无任何注释**——无契约可依，按「注释只声称覆盖缺表/缺列」的缺省口径收窄。
        # 本处查 ``characters/locations/factions.visibility``，三表与三列均由
        # ``0001_init.sql`` 建出 ⇒ 实际能命中的只有「表本身不存在」这一种结构缺失。
        # 锁 / I/O / 损坏上抛：静默 ``return 0`` = 「HIDDEN 实体一个都没过滤」，
        # 与上面读 policies 那处同向，且是本仓最忌的静默方向（见函数 docstring）。
        #   判别：tests/unit/test_db_error_scope_e3.py
        if not is_missing_schema_error(exc):
            raise
        return 0
    finally:
        conn2.close()

    if not (hidden_chars or hidden_locs or hidden_facs):
        return 0

    removed = 0

    # character_state_excerpts：移除 hidden chars（含 touched/summary 两种形态）
    chars_in = payload.get("character_state_excerpts")
    if isinstance(chars_in, list) and hidden_chars:
        kept = []
        for c in chars_in:
            if isinstance(c, dict) and c.get("character_id") in hidden_chars:
                removed += 1
                continue
            kept.append(c)
        payload["character_state_excerpts"] = kept

    # world_state_excerpts.locations
    world_in = payload.get("world_state_excerpts")
    if isinstance(world_in, dict) and hidden_locs:
        locs_in = world_in.get("locations")
        if isinstance(locs_in, list):
            kept = []
            for loc in locs_in:
                if isinstance(loc, dict) and loc.get("location_id") in hidden_locs:
                    removed += 1
                    continue
                kept.append(loc)
            world_in["locations"] = kept

    # world_state_excerpts.active_factions
    if isinstance(world_in, dict) and hidden_facs:
        facs_in = world_in.get("active_factions")
        if isinstance(facs_in, list):
            kept = []
            for f in facs_in:
                if isinstance(f, dict) and f.get("faction_id") in hidden_facs:
                    removed += 1
                    continue
                kept.append(f)
            world_in["active_factions"] = kept

    return removed


def _build_writer_input_paged(
    db_path: str | Path,
    chapter_id: str,
    scene_plan: dict[str, Any],
    target_word_count: int,
    *,
    keep_recent_commits: int = _WRITER_KEEP_RECENT_COMMITS,
    resolved_history_keep: int = _WRITER_RESOLVED_HOOKS_KEEP,
    relevance_trim: bool = True,
    author_intent: str | None = None,
    prompt_label: str = "writer:v1",
    peek: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """writer 分页模式装配（L0/L1/L2 裁剪）。

    复用 :func:`_build_writer_input_uncached` 取得 full payload 后，按 touched 集合
    与 hook 状态机裁剪 character/world_state_excerpts 与 hook_ledger_excerpt，
    再注入 ``context_mode`` 与 ``context_paging_stats``。

    P2 Context Engine：通过 ``relevance_trim`` 参数让分页模式同样经过/跳过
    章节级相关性裁剪；裁剪顺序在分页裁剪之前（``_build_writer_input_uncached``
    内部已完成），因此分页 stats 统计的是 relevance_trim 之后的二次裁剪。

    V3.9 批次 2.3：``peek``（调用方已做的单连接预读）透传给 uncached 并供本函数取
    ``project_id``，省掉一次 ``_peek_project_id_from_chapter`` 连接。

    2026-09-16 F-10 修复：``author_intent`` 透传给 uncached 装配（生产 writer 默认
    走 ``paged``——不透传则作者硬性要求在默认模式下静默丢失）。2026-09-18（0029）
    起传入的是调用方已解析的**单一原文**（圣经基线 + 运行期增量），本函数同样只做
    透传、不解析。

    2026-09-16 版本口径统一：``prompt_label`` 同样透传（生产默认走本路径，
    不透传则 payload 又退回硬编码默认值，版本口径再度漂移）。
    """
    full_payload = _build_writer_input_uncached(
        db_path, chapter_id, scene_plan, target_word_count,
        relevance_trim=relevance_trim,
        author_intent=author_intent,
        prompt_label=prompt_label,
        peek=peek,
    )
    # 裁剪前快照：仅保留被裁剪的 3 个键，便于 stats 体积量化
    # （深拷贝防止后续 in-place 修改干扰）。
    _snapshot_pre_trim: dict[str, Any] = {
        "character_state_excerpts": _safe_copy(full_payload.get("character_state_excerpts")),
        "world_state_excerpts": _safe_copy(full_payload.get("world_state_excerpts")),
        "hook_ledger_excerpt": _safe_copy(full_payload.get("hook_ledger_excerpt")),
    }

    # 1. 收集 touched 实体（DB IO 失败 → 空集合 → 全部走摘要路径，保安全）
    project_id = (
        peek["project_id"] if peek is not None
        else _peek_project_id_from_chapter(db_path, chapter_id)
    )
    touched: dict[str, set[str]] | None = None
    if project_id:
        conn = get_connection(db_path)
        try:
            touched = _collect_touched_entity_ids(
                conn, project_id, keep_recent_commits=keep_recent_commits,
            )
        except sqlite3.Error:
            touched = None
        finally:
            conn.close()
    touched = touched or {
        "characters": set(),
        "locations": set(),
        "factions": set(),
        "world_rules": set(),
        "hooks": set(),
        "debts": set(),
        "events": set(),
        "relationships": set(),
        "relationship_keys": set(),
    }
    touched_chars = touched.get("characters", set())

    stats: dict[str, Any] = {
        "context_mode": "paged",
        "keep_recent_commits": keep_recent_commits,
        "resolved_history_keep": resolved_history_keep,
        "characters_full": 0,
        "characters_summary": 0,
        "locations_full": 0,
        "locations_summary": 0,
        "factions_full": 0,
        "factions_summary": 0,
        "world_rules_full": 0,
        "world_rules_summary": 0,
        "hooks_open": 0,
        "hooks_resolved_kept": 0,
        "hooks_resolved_trimmed": 0,
        "total_size_bytes_before": 0,
        "total_size_bytes_after": 0,
        # V3.3 P0-2：被 reveal_policies planned+reader-audience 规则移除的
        # HIDDEN 实体数（character / location / faction）。无任何匹配 policy 时
        # 保持 0，行为与既有实现完全一致（零破坏）。
        "hidden_filtered": 0,
    }

    # 2. character_state_excerpts：touched 全量 + 其余摘要
    #
    # ⚠️ **2026-10-16 批次十一**：原先只看 ``touched_chars``，于是本节会把**本场出场**
    # 的角色也削成 ``{character_id, name, role}``——``core_json`` 整个丢弃，
    # 模型只剩一个名字 ⇒ 外部报告的「角色圣经写闺蜜、正文里却是业务员」。
    # 三条放行依据，每条都有**既有的成文契约**，不是新策略：
    #   ① ``inject_mode='always'``：0010 迁移注释「always：无视命中，永远完整注入」，
    #      且 :mod:`relevance` 的 docstring 也承诺「始终完整保留」。⚠️ 该承诺此前
    #      在本节**从未兑现**——连主角都照样被削平（实测 ``characters_full == 0``）。
    #   ② ``role == 'protagonist'``：同上，:mod:`relevance` 明写主角始终完整保留。
    #   ③ **本场出场**（``scene_plan["characters"]`` 存的是 id）：本文件 :200 的注释
    #      「scene_plan 是 director 没看过的额外信号（含本场参与角色）」此前**为假**，
    #      因为 ``touched`` 来自历史 commit、不含本场。注释与代码不符按代码为准并改代码。
    # 纯增量：只可能把「摘要」变成「全量」，不会减少任何注入；``inject_mode='never'``
    # 的角色早在 L1 就被 suppress，这里看不到。
    scene_chars: set[str] = set()
    if isinstance(scene_plan, dict):
        raw_scene_chars = scene_plan.get("characters")
        if isinstance(raw_scene_chars, list):
            scene_chars = {str(x) for x in raw_scene_chars if isinstance(x, (str, int))}

    chars_in = full_payload.get("character_state_excerpts") or []
    chars_out: list[dict[str, Any]] = []
    if isinstance(chars_in, list):
        for c in chars_in:
            if not isinstance(c, dict):
                continue
            cid = c.get("character_id")
            keep_full = (
                isinstance(cid, str)
                and (
                    cid in touched_chars
                    or cid in scene_chars
                    or c.get("inject_mode") == "always"
                    or c.get("role") == "protagonist"
                )
            )
            if keep_full:
                chars_out.append(c)
                stats["characters_full"] += 1
            else:
                chars_out.append(_summarize_character_for_writer(c))
                stats["characters_summary"] += 1
    full_payload["character_state_excerpts"] = chars_out

    # 3. world_state_excerpts.locations / .active_factions / .world_rules_relevant
    world_in = full_payload.get("world_state_excerpts") or {}
    if isinstance(world_in, dict):
        touched_locs = touched.get("locations", set())
        locs_in = world_in.get("locations") or []
        locs_out: list[dict[str, Any]] = []
        if isinstance(locs_in, list):
            for loc_item in locs_in:
                if not isinstance(loc_item, dict):
                    continue
                lid = loc_item.get("location_id")
                if isinstance(lid, str) and lid in touched_locs:
                    locs_out.append(loc_item)
                    stats["locations_full"] += 1
                else:
                    locs_out.append(_summarize_location_for_writer(loc_item))
                    stats["locations_summary"] += 1
        world_in["locations"] = locs_out

        touched_facs = touched.get("factions", set())
        facs_in = world_in.get("active_factions") or []
        facs_out: list[dict[str, Any]] = []
        if isinstance(facs_in, list):
            for f in facs_in:
                if not isinstance(f, dict):
                    continue
                fid = f.get("faction_id")
                if isinstance(fid, str) and fid in touched_facs:
                    facs_out.append(f)
                    stats["factions_full"] += 1
                else:
                    facs_out.append(_summarize_faction_for_writer(f))
                    stats["factions_summary"] += 1
        world_in["active_factions"] = facs_out

        # world_rules_relevant 全量保留（L0 硬设定；统计 full=总数 summary=0）
        rules_in = world_in.get("world_rules_relevant") or []
        if isinstance(rules_in, list):
            stats["world_rules_full"] = len(rules_in)
        full_payload["world_state_excerpts"] = world_in

    # V3.3 P0-2 知识权限补全：HIDDEN 实体按 reveal_policies 二次过滤。
    # 仅当存在「status='planned' 且 audience 含 'reader'」的 policy 时，从
    # character_state_excerpts / world_state_excerpts.locations / .active_factions
    # 中**移除**该实体（连摘要也不留——摘要仍会泄露名字/id 触发 prompt 注入）。
    # 无任何 planned reader-policy 时行为与原实现完全一致（零破坏）。
    hidden_filtered = _filter_hidden_by_reveal_policies(
        db_path, project_id, full_payload,
    )
    stats["hidden_filtered"] = hidden_filtered

    # 4. hook_ledger_excerpt：writer 装配当前仅含 OPEN/ACTIVE/ESCALATED
    # 状态（``_hook_ledger_excerpt`` 函数本就只查 planted 状态），等价于
    # 任务书「open 全量」。resolved hooks 在 writer 不直接注入（伏笔管理归
    # director，writer 透过 director_plan.hook_handling 间接获取）——故本
    # 函数对 hook_ledger_excerpt 不做 resolved 截断（与 observer 的
    # ``previous_state.hooks`` 口径不同：observer 处理全量 Canonical State，
    # writer 处理 director 提炼后的摘要）。仅统计 open hooks 数量。
    hooks_in_raw = full_payload.get("hook_ledger_excerpt") or []
    if isinstance(hooks_in_raw, list):
        stats["hooks_open"] = sum(
            1 for h in hooks_in_raw
            if isinstance(h, dict) and isinstance(h.get("status"), str)
            and h.get("status") in _HOOK_OPEN_STATUSES
        )
    else:
        stats["hooks_open"] = 0
    stats["hooks_resolved_kept"] = 0
    stats["hooks_resolved_trimmed"] = 0

    # 5. 注入 context_mode + stats；体积量化（before/after）
    # 体积仅统计被裁剪的 3 个键（character_state_excerpts +
    # world_state_excerpts + hook_ledger_excerpt），与 observer 「previous_state」
    # 口径一致；其他键（director_plan / scene_plan / recent_prose /
    # author_style_samples / recalled_passages / style_constraints 等）属 L2
    # 章节专属信号，不在裁剪范围。
    try:
        before_bytes = sum(
            len(json.dumps(c, ensure_ascii=False))
            for c in (
                _snapshot_pre_trim.get("character_state_excerpts"),
                _snapshot_pre_trim.get("world_state_excerpts"),
                _snapshot_pre_trim.get("hook_ledger_excerpt"),
            )
        )
        after_bytes = sum(
            len(json.dumps(full_payload.get(k), ensure_ascii=False))
            for k in ("character_state_excerpts", "world_state_excerpts", "hook_ledger_excerpt")
        )
    except (TypeError, ValueError):
        before_bytes = 0
        after_bytes = 0
    stats["total_size_bytes_before"] = before_bytes
    stats["total_size_bytes_after"] = after_bytes

    full_payload["context_mode"] = "paged"
    full_payload["context_paging_stats"] = stats
    # V3.9 批次 2.1：分页裁剪后再算一次 _assembly_meta（uncached 里算的是裁剪前体积）。
    return _attach_assembly_meta(full_payload)
