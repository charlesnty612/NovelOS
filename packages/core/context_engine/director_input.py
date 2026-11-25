"""Director 输入装配——build_director_input 及其缓存内实现
（拆分自 builders.py，2026-09-06 审查批次三）。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from packages.core.agent_runtime.prompts import active_prompt_label
from packages.core.db import get_connection

from .assembly_time_point import resolve_time_point_state, time_point_payload_meta
from .builders_common import (
    _DEFAULT_TARGET_WORD_COUNT,
    _DIRECTOR_SUMMARY_TOKEN_BUDGET,
    _SKILL_CONSUMER_DIRECTOR,
    _attach_assembly_meta,
    _build_trigger_corpus,
    _character_state_excerpts,
    _genre_pack_excerpt,
    _hook_ledger_excerpt,
    _narrative_debt_excerpt,
    _open_foreshadow_list,
    _peek_chapter_context,
    _plot_graph_excerpt,
    _previous_chapter_tail,
    _project_max_state_version,
    _project_overdue_chapters,
    _recent_chapter_summaries,
    _row_to_chapter,
    _row_to_project,
    _skill_excerpt,
    _truncate_summaries_to_token_budget,
    _world_state_excerpts,
    resolve_author_intent,
    resolve_chapter_outline,
)
from .cache import (
    _FINGERPRINT_UNCACHED,
    _cache_get,
    _cache_namespace_tag,
    _cache_put,
    _fingerprint_author_intent,
    _fingerprint_outline_json,
    _fingerprint_plan_json,
    _fingerprint_skills,
    _fingerprint_writing_bible,
    chapter_title_fingerprint,
    characters_fingerprint,
    debts_fingerprint,
    foreshadow_threshold_fingerprint,
    hooks_fingerprint,
    plot_fingerprint,
    previous_draft_fingerprint,
    project_meta_fingerprint,
    with_fingerprint_conn,
    world_fingerprint,
)
from .canon import (
    _reference_canon_excerpt,
)


def _build_plan_corpus(plan_json: dict[str, Any]) -> str:
    """把 chapters.plan_json 拼成触发召回的纯文本（不含前章尾段）。

    用于 :func:`_recall_passages` 关键词提取；与 ``_build_trigger_corpus`` 的
    区别是后者混入前章尾段用于实体触发键；本函数是 FTS 召回专用，避免
    ``previous_chapter_tail`` 自身变成召回关键词（会让所有片段命中）。
    """
    if not isinstance(plan_json, dict):
        return ""
    parts: list[str] = []
    for key in ("chapter_goal", "core_conflict", "turning_point", "notes_for_planner"):
        v = plan_json.get(key)
        if isinstance(v, str) and v.strip():
            parts.append(v)
    beats = plan_json.get("key_beats")
    if isinstance(beats, list):
        for b in beats:
            if isinstance(b, str) and b.strip():
                parts.append(b)
            elif isinstance(b, dict):
                # key_beats 也可能是结构化对象（含 purpose / involved_characters 等）
                for k in ("purpose", "conflict", "turn"):
                    v = b.get(k)
                    if isinstance(v, str) and v.strip():
                        parts.append(v)
    changes = plan_json.get("character_changes_planned")
    if isinstance(changes, list):
        for c in changes:
            if isinstance(c, str) and c.strip():
                parts.append(c)
            elif isinstance(c, dict):
                for k in ("name", "from", "to", "purpose"):
                    v = c.get(k)
                    if isinstance(v, str) and v.strip():
                        parts.append(v)
    return "\n".join(parts)


def _extract_plan_entity_names(plan_json: dict[str, Any]) -> list[str]:
    """从 chapters.plan_json 抽取可能涉及的实体名（角色 / 地点 / 势力）。

    仅作为关键词补充信号；不替代 character/location/faction 表的权威。
    """
    if not isinstance(plan_json, dict):
        return []
    out: list[str] = []
    for c in plan_json.get("character_changes_planned") or []:
        if isinstance(c, dict):
            n = c.get("name")
            if isinstance(n, str) and n.strip():
                out.append(n.strip())
        elif isinstance(c, str) and c.strip():
            out.append(c.strip())
    return out


def _recall_passages(
    db_path: str | Path,
    project_id: str,
    chapter_id: str,
    plan_json: dict[str, Any],
    *,
    current_chapter_no: int | None = None,
) -> list[dict[str, Any]]:
    """按章节计划文本从 chapter_fts 召回 top-3 相关历史片段。

    失败（FTS 虚表不存在 / 表达式非法 / 无索引）→ 空 list，不抛错。
    装配口径：FTS 召回是 best-effort，召回不到时由 ``recent_chapter_summaries``
    + ``previous_chapter_tail`` 兜底。
    """
    corpus = _build_plan_corpus(plan_json)
    entity_names = _extract_plan_entity_names(plan_json)
    if not corpus and not entity_names:
        return []
    try:
        # 懒导入：FTS5 在迁移未落地时 import 失败不应阻断其它装配
        from packages.core.retrieval import extract_keywords, search
    except Exception:  # noqa: BLE001 —— 降级
        return []
    try:
        kws = extract_keywords(corpus, entity_names)
    except Exception:  # noqa: BLE001 —— 降级
        kws = []
    if not kws:
        return []
    query = " ".join(kws)
    try:
        return search(
            db_path,
            project_id,
            query,
            current_chapter_id=chapter_id,
            current_chapter_no=current_chapter_no,
        )
    except Exception:  # noqa: BLE001 —— FTS 虚表不存在等降级
        return []


def _build_director_input_uncached(
    db_path: str | Path,
    project_id: str,
    chapter_id: str,
    author_intent: str,
    target_word_count: int,
    *,
    plan_json_override: dict[str, Any] | None = None,
    peek: dict[str, Any] | None = None,
    prompt_label: str = "director:v1",
) -> dict[str, Any]:
    """无缓存版 director 装配；build_director_input 用本函数 + 缓存包装。

    ``peek``（V3.9 批次 2.3）：调用方已用 :func:`_peek_chapter_context` 预读的上下文
    （单连接 JOIN 结果）。传了就直接复用其 ``state_version``（省掉一次取快照连接），
    不传则退回同连接轻查询 :func:`_project_max_state_version`。

    ``author_intent``（2026-09-18，0029）：调用方 :func:`build_director_input` 已用
    :func:`resolve_author_intent` 把「项目写作圣经基线 + 运行期增量」解析成**单一
    原文**后传入；本函数只把它写进 payload 的 ``author_intent.raw``（``structured``
    恒 None——结构化意图解析尚未实现），不重复解析、不读 projects。
    """
    conn = get_connection(db_path)
    try:
        proj_row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        chap_row = conn.execute("SELECT * FROM chapters WHERE chapter_id = ?", (chapter_id,)).fetchone()
        if proj_row is None:
            raise ValueError(f"project {project_id!r} not found")
        if chap_row is None:
            raise ValueError(f"chapter {chapter_id!r} not found")
        project = _row_to_project(proj_row)
        chapter = _row_to_chapter(chap_row)

        # story_state_snapshot：只要 state_version。
        # V3.9 批次 2.3：旧实现调 StoryStateService.get_current_state 读 + JSON 解析整份
        # snapshot_json，仅为取这个整数；改为 MAX(state_version) 轻查询（口径见
        # _project_max_state_version），并在 peek 已带入时直接复用。
        if peek is not None:
            state_version = int(peek.get("state_version") or 0)
        else:
            state_version = _project_max_state_version(conn, project_id)

        # Sprint 14：摘要链 + 前章尾段 + 开放伏笔清单（任务书 §A / §B）。
        # recent_chapter_summaries 按 chapter_no 倒序，最多 _RECENT_SUMMARY_CAP；
        # open_foreshadow_list 按 overdue 优先 + importance DESC；含 overdue 计算属性。
        # previous_chapter_tail 是 L1 「前章尾段原文」补充（与 writer.recent_prose 互补，
        # director 用以规划下章衔接）。三源均按 token 预算截断：摘要链按"先砍最旧"。
        current_chapter_no = int(chapter.get("number") or 0)
        # Sprint 15 / V1.3：项目级 overdue 阈值（projects.foreshadow_overdue_chapters）。
        overdue_threshold = _project_overdue_chapters(conn, project_id)
        recent_summaries_raw = _recent_chapter_summaries(
            conn, project_id, current_chapter_no=current_chapter_no or None,
        )
        # V3.9 批次 2.1：预算从写死 800 改为具名常量（2000，见 _DIRECTOR_SUMMARY_TOKEN_BUDGET
        # 的最坏情况演算）；截断结果（truncated）随 _assembly_meta.summary_truncated 上报。
        recent_summaries, summaries_truncated = _truncate_summaries_to_token_budget(
            recent_summaries_raw, available_tokens=_DIRECTOR_SUMMARY_TOKEN_BUDGET,
        )
        open_foreshadow = _open_foreshadow_list(
            conn, project_id,
            current_chapter_no=current_chapter_no or None,
            overdue_chapters=overdue_threshold,
        )
        # V2.0 Wave B 任务二：触发检测需 previous_chapter_tail 文本，须先取。
        previous_chapter_tail = _previous_chapter_tail(
            conn, project_id=project_id, current_chapter_no=current_chapter_no,
            length=300,
        )
        # V2.0 Wave B 任务二：触发扫描面 = 当前章节 plan_json + 前一章尾段。
        # 章节行已加载，直接复用 chap_row（节省一次 query）。
        trigger_corpus = _build_trigger_corpus(
            chap_row,
            previous_tail_text=str(previous_chapter_tail.get("tail_text") or ""),
        )
        # 触发检测下放到 character/world excerpt（应用 aliases/inject_mode 策略）。
        # S3（2026-11-25）：补写/重产早期章时切「该章之前」的时点状态（同上 writer 口径）。
        tp_result = resolve_time_point_state(db_path, project_id, chapter.get("number"))
        character_excerpts = _character_state_excerpts(
            conn, project_id, trigger_corpus=trigger_corpus,
            time_point_characters=(
                tp_result["state"].get("characters") if tp_result else None
            ),
            time_point_state_version=(
                tp_result["state_version"] if tp_result else None
            ),
        )
        world_excerpts = _world_state_excerpts(
            conn, project_id, trigger_corpus=trigger_corpus,
        )
        plot_excerpt = _plot_graph_excerpt(conn, project_id)
        hook_excerpt = _hook_ledger_excerpt(
            conn, project_id, current_chapter_no=current_chapter_no or None)
        debt_excerpt = _narrative_debt_excerpt(
            conn, project_id, current_chapter_no=current_chapter_no or None)
        reference_canon_inject, reference_canon_audit = _reference_canon_excerpt(conn, project_id)
        # 题材库 P1a：项目绑定题材包时的 director 注入段（结构模板摘要 / 爽点类型
        # 清单 + 密度约束文本化 / pacing 摘要）；未绑定 → (None, None) 零注入。
        genre_pack_inject, genre_pack_audit = _genre_pack_excerpt(conn, project_id)
        # 内部消费外部 skill：项目绑定的 skill 集合 → 独立新段 ``skills``
        #（与题材包双资源并存、互不覆盖）。未绑定 / 无适用 skill → (None, None)。
        skill_inject, skill_audit = _skill_excerpt(
            conn, project_id, consumer=_SKILL_CONSUMER_DIRECTOR,
        )
    finally:
        conn.close()

    # V2.0 Wave C 任务一：召回混合层（FTS5）
    # 按当前章节 plan_json 关键词从 chapter_fts 召回 top-3 相关历史片段。
    plan_for_recall = plan_json_override if plan_json_override is not None else (chapter.get("plan_json") or {})
    recalled_passages = _recall_passages(
        db_path, project_id, chapter_id, plan_for_recall,
        current_chapter_no=current_chapter_no or None,
    )

    payload: dict[str, Any] = {
        "agent": "director",
        "prompt_version": prompt_label,
        "project": {
            "project_id": project["project_id"],
            "name": project["name"],
            "genre": project.get("genre"),
            "premise": project.get("premise"),
        },
        "knowledge_permissions": {
            "your_visibility": ["AUTHOR", "DIRECTOR"],
            "forbidden_kinds": ["HIDDEN"],
        },
        "constraints": {
            "forbidden_topics": [],
            "must_include": [],
            "style_constraints_id": None,
        },
        "chapter": {
            "title": chapter.get("title"),
            "target_word_count": target_word_count,
            "expected_role": "setup",
            "chapter_id": chapter_id,
            # 0028 大纲槽：策展大纲（chapter_goal / core_conflict / turning_point /
            # key_beats / hook_handling / notes_for_planner）。改造前这段信息**从未
            # 进入 planner 输入**，plan_json 只被当 FTS 召回语料 + 缓存指纹用——
            # 于是 planner 只能顺着 story state 惯性自推计划，项目级大纲形同虚设。
            # 两级取值见 resolve_chapter_outline（outline_json 非空 → 用它；否则回落
            # plan_json 同名字段，存量项目零行为突变）。planner **必须以此为准**，
            # 不得把 story state 里的旧线索引到与 outline 相悖的方向。
            "outline": resolve_chapter_outline(chapter),
        },
        "author_intent": {
            "raw": author_intent,
            "structured": None,
        },
        "story_state_snapshot": {
            "current_chapter": chapter.get("number"),
            "current_state_version": state_version,
            # V2.0 Wave B 任务二：只把真实注入的实体 ID 计入 active_characters；
            # suppressed 项（never 模式）不进 active_characters。
            "active_characters": [
                c["character_id"]
                for c in character_excerpts
                if "character_id" in c
            ],
            "primary_location": world_excerpts.get("current_location"),
            "recent_chapter_summaries": [],
        },
        "character_state_excerpts": character_excerpts,
        "world_state_excerpts": world_excerpts,
        "plot_graph_excerpt": plot_excerpt,
        "hook_ledger_excerpt": hook_excerpt,
        "narrative_debt_excerpt": debt_excerpt,
    }

    if reference_canon_inject is not None:
        payload["reference_canon"] = reference_canon_inject
    if reference_canon_audit is not None:
        payload["_reference_canon_consumed"] = reference_canon_audit
    # 题材库 P1a：题材包注入段 + 溯源审计（双 slot 与 reference_canon 并存互不覆盖）。
    if genre_pack_inject is not None:
        payload["genre_pack"] = genre_pack_inject
    if genre_pack_audit is not None:
        payload["_genre_pack_consumed"] = genre_pack_audit
    # 内部消费外部 skill：**独立新段** ``skills``（绝不塞进 genre_pack /
    # style_constraints 等既有段）+ 溯源审计 ``_skills_consumed``。
    if skill_inject is not None:
        payload["skills"] = skill_inject
    if skill_audit is not None:
        payload["_skills_consumed"] = skill_audit
    # Sprint 14：摘要链 + 前章尾段 + 开放伏笔清单。
    # 沿用 agent-contracts §3.1「不在权威契约内」的扩展键惯例；无 chapter_summaries 行 /
    # 无 planted 状态伏笔 / 无前章 → 给空列表 / 空 dict，调用方按空态处理。
    payload["recent_chapter_summaries"] = recent_summaries
    payload["previous_chapter_tail"] = previous_chapter_tail
    payload["open_foreshadow_list"] = open_foreshadow
    # V2.0 Wave C 任务一：FTS 召回片段。无索引 / 无命中时为空 list。
    payload["recalled_passages"] = recalled_passages

    # S3：时点读的可观测段（只在补写/重产早期章时出现；正常路径不加键 ⇒ 零行为变化）。
    tp_meta = time_point_payload_meta(tp_result)
    if tp_meta is not None:
        payload["story_state_time_point"] = tp_meta

    # V3.9 批次 2.1：附非注入侧元字段（_assembly_meta，含 token 预算兜底告警 +
    # 摘要链是否被截断）；缓存存的是含 meta 的完整 payload，命中与未命中结果一致。
    return _attach_assembly_meta(payload, summary_truncated=summaries_truncated)


@with_fingerprint_conn
def build_director_input(
    db_path: str | Path,
    project_id: str,
    chapter_id: str,
    author_intent: str,
    *,
    target_word_count: int = _DEFAULT_TARGET_WORD_COUNT,
    namespace: str = "",
    _conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """组装 Director 输入（agent-contracts §3.1 + V2.0 Wave C 任务一 召回 + 任务二 缓存）。

    缓存（V2.0 Wave C 任务二）：L0/L1 装配结果按
    ``(project_id, state_version, chapter_no, "director", plan_fp, outline_fp,
    prev_draft_fp, volume_scope, project_meta_fp, hooks_fp, debts_fp, plot_fp,
    foreshadow_fp, title_fp, active_canon_id, intent_fp, bible_fp,
    target_word_count, genre_pack_ref, chars_fp, world_fp, skills_fp,
    prompt_label, ns)``
    ——**共 24 元**——键做进程内缓存；同一 (project, state_version, chapter,
    plan_json 内容, 大纲内容, 前章草稿内容, 挂卷范围, 项目元信息, 伏笔台账,
    叙事债务, 情节图, 伏笔阈值, 章节标题, canon, 作者意图, 项目写作圣经,
    目标字数, 题材包, 角色内容, 世界观内容, 绑定 skill 集合, 提示词版本, 命名空间)
    第二次调用直接返回缓存条目。

    ⚠️ **本段键清单此前是 15 元的旧版**（漏 ``volume_scope`` / ``project_meta_fp`` /
    ``hooks_fp`` / ``debts_fp`` / ``plot_fp`` / ``foreshadow_fp`` / ``title_fp`` /
    ``world_fp`` 共 8 元）⇒ **文档漂移掩盖了 D-7「5 处漏维度」的内容**
    （漏掉的正是其中 5 个内容指纹）。**键的权威构成 = 本函数下方的 ``cache_key = (...)``**，
    长度由 ``tests/unit/test_prompt_label_key.py`` 的 ``DIRECTOR_KEY_LEN = 24`` 钉住；
    每个内容指纹维度的 load-bearing 性由 ``tests/mutation_specs/l22_director_ledger_key.py``
    （LEDGER-KEY-1..5，撤维度必红）钉住。
    ⚠️ **别在这里手抄键清单**：改文档时先读代码，且断言只引用上面的权威源。

    V2.0 Wave C P1-1 修复：键追加 ``plan_fp``（chapters.plan_json 原文 sha256[:16]），
    解决 plan_json UPDATE 后 state_version 不变时的脏命中。``plan_fp == 'uncached'``
    时跳过缓存（不可序列化场景），避免脏命中。

    V3.9 批次 1.4 修复：``author_intent`` 与 ``target_word_count`` 都进 payload
    （``author_intent.raw`` / ``chapter.target_word_count``），旧键缺这两个维度会
    互相脏命中。现键含 ``intent_fp``（sha256(author_intent)[:16]，None → 'none'）
    与 ``target_word_count`` 原文（int，与 state_version/chapter_no 同款直接入键）。

    题材库 P1a：键再追加 ``genre_pack_ref``（项目绑定题材包的 ``<pack_id>@<version>``
    指纹；未绑定 → ``'__none__'``）。题材包内容进 payload（``genre_pack`` 段），
    换包 / 换版本（PUT 改 payload 时 version 自增）必须各自 miss，否则旧装配脏命中。

    2026-09-18（0029 项目写作圣经）：``author_intent`` 不再是 payload 的直接来源，
    而是与 ``projects.writing_bible`` 一起经 :func:`resolve_author_intent` 解析成
    **单一原文**（无圣经 → 逐字等于 ``author_intent``，存量行为零变化）后再进
    payload。解析在此处发生一次，结果同时喂 payload 与键维度：``intent_fp`` =
    运行期原文指纹、``bible_fp`` = 圣经原文指纹——两个来源各自独立入键，任一变化都
    miss。**缺 ``bible_fp`` 会让「改圣经后同 state_version」脏命中旧装配**
    （与 0028 大纲槽同形的硬规则 2 教训）。

    2026-10-16（E1，外部报告「角色圣经写闺蜜、正文里却是业务员」）：键再追加
    ``chars_fp``（:func:`...cache.characters_fingerprint`，与 writer 键同源同值）。
    ``characters.core_json`` 整份进 payload 的 ``character_state_excerpts.core_json``，
    而角色页的新增 / 改设定不写 story_state、不推 ``state_version`` ⇒ 缺该维度时改角色
    后**重跑同一章**命中旧装配。⚠️ 边界：写新章时 ``chapter_no`` 不同 ⇒ 旧实现也不脏命中。
    判别：``tests/unit/test_e1_character_cache_key.py``。

    内部消费外部 skill（0032）：键再追加 ``skills_fp``（项目绑定 skill 集合的指纹，
    **含 id 与 version**；未绑定 ⇒ ``"__none__"``）。skill 集合进 payload 的**独立
    新段** ``skills`` ⇒ 必须进键（硬规则 2「凡进 payload 的装配参数必须入键」）：
    换 skill / 改 skill payload（PUT ⇒ version 自增）/ 改绑定集合都必须 miss，
    否则 director 拿着改之前的旧手艺规划本章。口径与 ``genre_pack_ref`` /
    ``chars_fp`` 逐字同形。判别：突变规格 ``tests/mutation_specs/l7_skill_cache_key.py``
    （``SKILL-KEY-1/2`` 撤掉 ``skills_fp`` 维度 ⇒ 绑定 skill 前后键不变 ⇒ 必红）。

    2026-10-24（R-2）：键再补 **前章草稿内容指纹** ``prev_draft_fp``。
    ``previous_chapter_tail``（前章尾段 + 前章身份）进本 payload，而**草稿写路径不推
    ``state_version``**（``drafts`` 表由 ``ChapterService.create_draft`` 写，commit 才推）
    ⇒ 前章**重出稿但未 commit**时旧键里没有任何维度会变 ⇒ 同 ``state_version`` +
    同 ``chapter_no`` 重跑该章**命中旧装配** ⇒ planner 拿着改动前的尾段排计划，零告警。
    与 writer 侧 ``recent_prose.last_chapter_excerpt``（同一份前章最新草稿）
    **同源同函数**（``cache.previous_draft_fingerprint``）⇒ 两侧指纹值逐字相同。
    ⚠️ 位置：单独成行、落在身份行之后——既有突变规格 ``VOL-1`` 的锚点原文是
    ``volume_scope,`` + ``project_meta_fp,`` 两行，**不得**打断。

    ``namespace``（关键词参数，默认 ``""``）：键尾命名空间标记。``preview_context``
    传 ``"preview"`` 拆开 dry-run 与生产的键空间，避免预览的空意图 / 默认 2200 字
    条目被生产命中。生产调用不传即保持原行为。

    命中返回**深拷贝**，调用方可安全就地改写（见 :mod:`...cache`）。

    V3.9 批次 2.3：键预判从「2 个 ``_peek_*``（其一带 StoryStateService 整份快照解析）」
    收敛为单连接单条 JOIN 的 :func:`_peek_chapter_context`，结果复用给 uncached 装配
    （``state_version`` 直接带入，不再二次取快照）。

    详细说明见 :func:`_build_director_input_uncached`（无缓存装配实现）与模块顶部注释。
    """
    # 单连接 peek：chapter_no / state_version / plan_json 原文 / word_band / active canon
    # / 绑定题材包指纹（不命中再全量装配；peek 结果一并传给 uncached 复用）
    peek = _peek_chapter_context(db_path, chapter_id, project_id=project_id, conn=_conn)
    chapter_no = peek["chapter_no"]
    state_version = peek["state_version"]
    plan_fp = _fingerprint_plan_json(peek["plan_json_raw"])
    # 0028 大纲槽：``chapter.outline`` 段进 payload → 单列键维度（硬规则 2）。
    # 缺该维度会让「改大纲后同一 state_version」脏命中旧装配（正是本次缺陷的同类形状）。
    outline_fp = _fingerprint_outline_json(peek.get("outline_json_raw"))
    # F5 修复：缓存键追加 active canon_id；拆书落新 canon 后旧 director 装配缓存自然失效。
    active_canon_id = peek["active_canon_id"] or "__none__"
    # 题材库 P1a：缓存键追加题材包指纹（``<pack_id>@<version>``，未绑定 → ``__none__``）。
    # 未加该维度 → 换题材包 / 升 payload 版本后旧装配脏命中（V3.9 批次 1B 教训：
    # 进 payload 的装配输入必须有对应键维度）。
    genre_pack_ref = peek["genre_pack_ref"] or "__none__"
    intent_fp = _fingerprint_author_intent(author_intent)
    # 2026-09-18（0029）：项目写作圣经与运行期意图一起决定 payload 的 author_intent
    # 原文 ⇒ 圣经单列一个键维度（``bible_fp``，None → 'none'）。解析单点在此：
    # 解析结果既进 payload（透传给 uncached）又决定两个键维度，
    # 「payload 与键同源同值」由同一处代码保证（硬规则 2）。
    writing_bible = peek.get("writing_bible")
    bible_fp = _fingerprint_writing_bible(writing_bible)
    effective_intent = resolve_author_intent(writing_bible, author_intent)
    # 版本口径统一（2026-09-27，与 writer 同款单点化）：payload 声明的 prompt_version 取
    # ACTIVE 提示词行的真值——此前硬编码 "director:v1"，director 升版后 payload 仍声明 v1
    # → 模型照抄回声 → chapter_plan/pipeline.py:179 采信回声写 plan_json，而
    # ai_call_logs 记真值，同一条链两个值且无任何报错。
    # 解析一次、同时喂 payload 与缓存键：进了 payload 就必须进键（硬规则 2）。**两者必须
    # 同批改**——只改 payload 不改键会让 v1/v2 两次装配落到同一键，制造真正的脏命中。
    prompt_label = active_prompt_label(db_path, "director", fallback="director:v1")
    # 2026-10-16（E1，外部报告「角色圣经写闺蜜、正文里却是业务员」）：键追加角色内容
    # 指纹 ``chars_fp``。director 与 writer 读的是**同一个** ``_character_state_excerpts``
    # （同 SELECT 同 JOIN，只 ``trigger_corpus`` 不同）⇒ 共用这一个指纹维度。
    # 角色页的新增 / 改设定不写 story_state、不推 ``state_version`` ⇒ 缺该维度时改角色
    # 后重跑同一章命中旧装配：planner 拿着改动前的角色设定排计划，写出来的正文与角色
    # 圣经不符（与 0028 ``outline_json`` 同形的硬规则 2 违规）。
    # 落在 prompt_label 之前 ⇒ 键尾两元（prompt 标签 / 命名空间标记）语义不变
    # （``tests/unit/test_prompt_label_key.py`` 的 ``DIRECTOR_KEY_LEN`` 13 → 14）。
    chars_fp = characters_fingerprint(db_path, project_id, conn=_conn)
    # 内部消费外部 skill：项目绑定 skill 集合的指纹（**含 id 与 version**）。
    # 该维度进 payload 的 ``skills`` 段 ⇒ 必须进键（硬规则 2）：换 skill /
    # 改 skill payload（version 自增）/ 改绑定都必须 miss，否则 director 拿着
    # 改之前的旧手艺规划本章。口径与降级路径 / 空态**逐字同形**（未绑定 ⇒
    # ``"__none__"``，与 ``genre_pack_ref`` 同形）。
    skills_fp = _fingerprint_skills(peek.get("skills_ref"))
    # 2026-10-21（P1-3）：键追加**世界观三表**内容指纹。``_world_state_excerpts`` 整份读
    # locations / factions / world_rules 进 payload，而 ``packages/domain/**`` 里没有任何
    # story_states 写入（PATCH 设定不推 ``state_version``）⇒ 缺该维度时改设定后重跑同一章
    # 命中旧装配：planner 与 writer 都拿着改动前的世界设定（与 ``chars_fp`` 同形的硬规则 2
    # 违规；E1 只补了角色，未补世界观三表）。同放在 prompt_label 之前。
    world_fp = world_fingerprint(db_path, project_id, conn=_conn)
    # 2026-10-22（批次二十一 P0-1-A）：键追加**项目元信息**（name/genre/premise）
    # 内容指纹 ``project_meta_fp``。``project["name"]`` / ``project.get("genre")`` /
    # ``project.get("premise")`` 进 payload 的 ``project`` 段，且这三个字段**被
    # prompt 契约显式承诺**给模型（``docs/agents/prompts/director_planner-v4.md``
    # §5：``"project": { "project_id", "name", "genre", "premise" }``）；
    # 而改项目前提走 ``PATCH /api/projects/{id}`` ⇒
    # ``domain/project/service.py`` 的 ``UPDATE projects`` **不推 state_version**
    # ⇒ 缺该维度时改 premise 后同 state_version 重跑该章命中旧装配 ⇒
    # **planner 拿着改动前的 premise 排计划，零告警**（与 chars_fp / style_fp 同形）。
    # ⚠️ **位置刻意单独成行**：director 键的 ``chars_fp, world_fp, skills_fp,
    # prompt_label,`` 那一行是既有突变规格 ``E1-2`` 与 ``SKILL-KEY-1`` 的
    # **锚点原文**（AGENTS 坑区「改一个模块会打断既有突变规格的锚点 ⇒ 执行器
    # [ABORT]」）⇒ 本维度落在身份行之后的**空行**上；键尾两元语义不变。
    project_meta_fp = project_meta_fingerprint(db_path, project_id, conn=_conn)
    # 2026-10-23（P0-1 候选 C）：缓存键追加**所属卷**维度 ``volume_scope``。
    # ``chapters.volume_id`` 决定三处同卷过滤（近窗 3 / 上一章尾段 / 召回，见
    # ``builders_common/summaries.py`` 与 ``retrieval/service.py``），而
    # ``VolumeService.assign_chapter`` 只改该列 + ``updated_at``、**不推**
    # ``state_version`` ⇒ 缺该维度时「先装配、后挂卷」会在同键上命中旧卷窗口
    # （硬规则 2「凡进 payload 的装配输入必须入键」的同形又一次）。
    # 哨兵：未挂卷 / 旧库缺列 → ``"__none__"``（与 genre_pack_ref / skills_fp 同款，
    # 语义=不过滤，= 旧行为逐字保留）。
    # ⚠️ 位置：单独成行、落在身份行之后——既有突变规格 ``E1-2`` / ``SKILL-KEY-1``
    # 的锚点原文就在 ``chars_fp, world_fp, skills_fp, prompt_label,`` 那一行。
    volume_scope = peek.get("volume_id") or "__none__"
    # 2026-10-23（第二轮审查 M-1 / D-7）：键再补 **5 个维度**——伏笔台账（hooks）/
    # 叙事债务（narrative_debts）/ 情节图（plot_events + branches）/ 项目级逾期阈值
    # （projects.foreshadow_overdue_chapters）/ **director 侧**章标题（chapters.title）。
    # 这 5 个输入各自进 director payload（hook_ledger_excerpt / narrative_debt_excerpt /
    # plot_graph_excerpt / open_foreshadow_list / chapter.title），而它们的写路径
    # （LedgerService / PlotService / ProjectService / ChapterService）**只 commit()、
    # 不推 state_version** ⇒ 缺维度时改数据后重跑同一章**命中旧装配**，planner 拿着
    # 改动前的数据排计划，**零告警**（硬规则 2「凡进 payload 的装配参数必须入键」的
    # 同形状第 6/7 次；Lead 探针实测：改伏笔台账 / 改章标题 ⇒ payload 不变）。
    # ⚠️ 章标题维度与 writer 侧 ``title_fp`` **同一套指纹算法**
    # （:func:`...cache.chapter_title_fingerprint`）——同一张表同一列，两侧必须同源同值。
    # ⚠️ 位置：5 个维度**各自单独成行**、落在 ``project_meta_fp,`` 之后——既有突变规格
    # ``E1-1`` / ``E1-2`` / ``SKILL-KEY-1`` / ``SKILL-KEY-2`` / ``STYLE-KEY-1`` /
    # ``META-KEY-1`` / ``VOL-1`` 的锚点原文都在别的行上，不得改动。
    hooks_fp = hooks_fingerprint(db_path, project_id, conn=_conn)
    debts_fp = debts_fingerprint(db_path, project_id, conn=_conn)
    plot_fp = plot_fingerprint(db_path, project_id, conn=_conn)
    foreshadow_fp = foreshadow_threshold_fingerprint(db_path, project_id, conn=_conn)
    title_fp = chapter_title_fingerprint(db_path, chapter_id, conn=_conn)
    # 2026-10-24（R-2）：键再补 **前章草稿内容指纹** ``prev_draft_fp``。
    # ``previous_chapter_tail``（前章尾段 + 前章身份）进 director payload，而**草稿写
    # 路径不推 state_version**（drafts 表由 ChapterService.create_draft 写，commit 才推）
    # ⇒ 前章**重出稿但未 commit**时，旧键里没有任何维度会变 ⇒ 同 state_version +
    # 同 chapter_no 重跑该章**命中旧装配** ⇒ planner 拿着改动前的前章尾段排计划，零告警。
    # ⚠️ **不走「写路径推 version」**：草稿写频次极高（每次改稿都写一行）⇒ 推 version
    # 会让整个项目所有章的装配缓存全部失效（命中率塌方）⇒ 本批拍板走**键维度**。
    # 与 writer 侧 ``recent_prose.last_chapter_excerpt``（同一份前章最新草稿）
    # **同源同函数**（``cache.previous_draft_fingerprint``）⇒ 两侧指纹值逐字相同。
    prev_draft_fp = previous_draft_fingerprint(
        db_path, project_id, chapter_no, conn=_conn,
    )
    cache_key = (
        project_id, state_version, chapter_no, "director", plan_fp, outline_fp,
        prev_draft_fp,
        volume_scope,
        project_meta_fp,
        hooks_fp,
        debts_fp,
        plot_fp,
        foreshadow_fp,
        title_fp,
        active_canon_id, intent_fp, bible_fp, target_word_count, genre_pack_ref,
        chars_fp, world_fp, skills_fp, prompt_label,
        _cache_namespace_tag(namespace),
    )
    cacheable = (
        plan_fp != _FINGERPRINT_UNCACHED
        and intent_fp != _FINGERPRINT_UNCACHED
        and bible_fp != _FINGERPRINT_UNCACHED
        and chars_fp != _FINGERPRINT_UNCACHED
        and world_fp != _FINGERPRINT_UNCACHED
        and skills_fp != _FINGERPRINT_UNCACHED
        and project_meta_fp != _FINGERPRINT_UNCACHED
        and hooks_fp != _FINGERPRINT_UNCACHED
        and debts_fp != _FINGERPRINT_UNCACHED
        and plot_fp != _FINGERPRINT_UNCACHED
        and foreshadow_fp != _FINGERPRINT_UNCACHED
        and title_fp != _FINGERPRINT_UNCACHED
        and prev_draft_fp != _FINGERPRINT_UNCACHED
    )
    if cacheable:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

    payload = _build_director_input_uncached(
        db_path, project_id, chapter_id, effective_intent, target_word_count,
        peek=peek,
        prompt_label=prompt_label,
    )
    if cacheable:
        _cache_put(cache_key, payload)
    return payload
