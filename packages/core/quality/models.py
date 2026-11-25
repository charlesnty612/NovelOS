"""Pydantic 模型：Quality Engine 上下文与报告（packages.core.quality）。

对齐 ``docs/evaluation/quality-scoring-v0.md`` §1.1 八字段 + §1.3 issues + §2.2 _meta。

设计要点：

- 使用 pydantic BaseModel 与 ``packages/domain/chapter/models.py`` /
  ``packages/domain/character/models.py`` 保持一致风格；Report / Context 都是面向调用方的
  强类型数据，便于序列化与回归 diff。
- Issue 字段集合与 :mod:`.issues` 中的 dataclass 完全等价；前者给 pydantic 序列化（dump /
  JSON）使用，后者给规则内部构造使用（避开 pydantic 校验的 import-cost 与循环）。
- QualityContext 中所有集合/字典字段默认空（Service / 调用方填值）。
- ``_meta`` 在 Report 中作为 ``dict``（不强制 shape）——engine 写入时保证 4 个固定键：
  scoring_version / llm_judge / evaluated_at / scoring_formula_hash。
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from .issues import Category, Gate, Severity

# ----------------------------------------------------------------------------- Issue


class Issue(BaseModel):
    """Quality Issue（与 spec §1.3 字段一一对应）。

    字段：
        severity: ``error`` / ``warning`` / ``info``。
        category: 13 个枚举值之一，与 Guardrail / 子分 / 爽感维度对齐。
        location: 形如 ``"<chapter_id>"`` 或 ``"<chapter_id>:<scene_id>"``，scene 缺则退化。
        rule_id: ``RULE_<NAME>`` 形式（错误/缺失/特殊规则允许其他前缀，如
            ``SCHEMA_VALIDATION_FAILED`` / ``scoring_missing_subscore``）。
        message: 人类可读的一句话。
        gate: 后果档 ``auto`` / ``confirm`` / ``block``（2026-09-18 P0-1，与 severity 正交）。
            材料化回显：``make_issue`` 与 ``QualityEngine.evaluate`` 按
            :func:`packages.core.quality.issues.issue_gate` 写入，落库后前端 / API 可直接读；
            **权威仍是 ``issue_gate``**——字段只能把表外规则单条上修为 ``confirm``，
            不能把表内规则降级。默认 ``"auto"`` 仅为 pydantic 缺省值（直接 ``Issue(...)``
            构造时不材料化）。
        suggestion / evidence_refs / judge_trace / source: 可选。
        source（2026-11-25 S2）：issue 来源轴——``deterministic`` / ``llm_semantic`` /
            ``system_fault``。默认 ``None`` 等价 ``deterministic``（存量规则零变化）；
            ``issue_gate`` 按它做分层：LLM 语义永不 ``block``（封顶 ``confirm``），
            技术故障 fail-closed 恒 ``block``（快通道也不例外）。
        quote / quote_verified / quote_match_mode（2026-11-25 S1）：LLM 审校引证与
            验真结果；``quote_verified=None`` = 非 LLM 引证型 issue（确定性规则 /
            存量报告），零行为影响。
    """

    severity: Severity
    category: Category
    location: str = "<unknown>"
    rule_id: str
    message: str
    gate: Gate = "auto"
    suggestion: Optional[str] = None
    evidence_refs: Optional[list[str]] = None
    judge_trace: Optional[dict[str, Any]] = None
    # 2026-11-25 S2：来源轴（deterministic / llm_semantic / system_fault）
    source: Optional[str] = None
    # 2026-11-25 S1：引证验真（仅 LLM 审校型 issue 有值）
    quote: Optional[str] = None
    quote_verified: Optional[bool] = None
    quote_match_mode: Optional[str] = None


# ----------------------------------------------------------------------------- QualityContext


class QualityContext(BaseModel):
    """Quality 评估的输入上下文。

    字段（多引用 spec §1.2 / §3.7）：
        chapter_id / chapter_number: 章节身份与序号。
        draft: 章节正文（UTF-8 str）。
        plan: ``chapter_plan`` 的 dict 形态；plot 子分读 ``key_beats``。
        snapshot_pre: 提交前 Canonical State dict（取自 Story State service 的
            ``build_initial_state`` / ``materialize_snapshot`` 输出）。
        delta: Observer 给出的 State Delta dict（顶 7 数组 + 元信息）。
        payoff_history: 最近若干章每章 payoff 计数（resolved_hooks + paid debts 数）。
        reference_texts / whitelist: REQ-Q6 参照书与白名单。
        ai_chars / human_chars: REQ-Q8 字符数。
        char_stats_note: REQ-Q8 统计口径 note（V3.9 批次 3.3；可空）。
        draft_version: 本 ctx 的正文取自哪一版草稿（P1-1，可空）。
        commit_id / run_id: 仅做报告回显。
    """

    chapter_id: str
    chapter_number: int
    draft: str = ""
    plan: dict[str, Any] = Field(default_factory=dict)
    snapshot_pre: dict[str, Any] = Field(default_factory=dict)
    delta: dict[str, Any] = Field(default_factory=dict)
    payoff_history: list[int] = Field(default_factory=list)
    reference_texts: list[str] = Field(default_factory=list)
    whitelist: list[str] = Field(default_factory=list)
    ai_chars: int = 0
    human_chars: int = 0
    # V3.9 批次 3.3：Q8 统计口径 note（如「writer:v1 按 prompt_version 推断为 AI」；
    # 无推断 / 无未知格式时为 None）。engine 透传给 req_q8 作为 info 留痕。
    char_stats_note: Optional[str] = None
    # ai_trace 跨章子信号：同项目最近 N 章正文（章节号降序）。
    # service / pipeline 现场拉取后传入；engine 不直接读 DB。
    previous_drafts: list[str] = Field(default_factory=list)
    # P1-1（2026-09-18）：``draft`` 取自哪一版草稿（``drafts.version`` 真值）。
    # 由 ``build_quality_context`` 经共享解析单点（``resolve_draft``）与正文**同一次**
    # 读出——engine 原样回显进 ``QualityReport.draft_version``，让报告标签与被量的
    # 那份正文同源；``None`` = 该章尚无草稿 / 调用方自行构造 ctx 未指定。
    draft_version: Optional[int] = None
    # M2-C 趋势监测：最近若干章 style 子分序列（章节号升序）。
    # 默认 None：不传则跳过 style 趋势监测（``engine`` 走兼容路径），
    # 旧调用方零影响。仅当长度 >= :data:`style_trend.WINDOW` 时启用监测。
    recent_style_scores: Optional[list[int]] = None
    commit_id: Optional[str] = None
    run_id: Optional[str] = None


# ----------------------------------------------------------------------------- QualityReport


class QualityReport(BaseModel):
    """Quality 评估输出（spec §1.1 + §2.2）。

    八字段（``overall / plot / character / continuity / style / pacing / foreshadowing /
    issues``）+ ``_meta`` + 回显字段（``report_id / chapter_id / chapter_number /
    commit_id / run_id``）。

    pydantic v2 限制字段名不能以下划线开头，因此 ``_meta`` 用
    ``Field(alias='_meta')`` 暴露为序列化别名；Python 端属性名仍为 ``meta``。
    """

    model_config = {"populate_by_name": True}

    # 九字段（七子分 + overall + issues；ai_trace 与 plot/character/.../foreshadowing 并列）
    overall: int = 0
    plot: int = 0
    character: int = 0
    continuity: int = 0
    style: int = 0
    pacing: int = 0
    foreshadowing: int = 0
    ai_trace: int = 0
    issues: list[Issue] = Field(default_factory=list)

    # 元信息（§2.2）—— Python 端属性名 ``meta``；JSON 序列化为 ``"_meta"``。
    meta: dict[str, Any] = Field(default_factory=dict, alias="_meta")

    # 回显
    report_id: str = ""
    chapter_id: str = ""
    chapter_number: int = 0
    commit_id: Optional[str] = None
    run_id: Optional[str] = None
    # V3.9 批次 4.3：本报告评估的草稿版本（``drafts.version``）。
    # ``None`` = 未知（存量报告 / 落库时该章尚无 draft）；落库时由
    # :meth:`QualityService.save_report` 取「当前最新 draft 版本」补全。
    draft_version: Optional[int] = None


__all__ = ["Issue", "QualityContext", "QualityReport"]


# ------------------------------------------------------------------- 人工评分 judge

# ⚠️ 下面三个模型是 **2026-10-15 批次（五）** 补的：`POST /chapters/{cid}/quality/judge`
# 此前是裸 ``dict`` body + 裸 dict 响应，OpenAPI 无 schema，前端手写契约无从校验。
#
# 字段形状经实测（`tests/api/test_reveal_and_judge_response_contract.py`），并有三条**反直觉**行为
# 记在这里，因为它们决定了模型必须怎么写：
#
# 1. **越界分不返 422，是静默夹取**。`QualityService.save_judge_score` 对四维做
#    ``max(0, min(100, int(v)))``，只有**非整数**才 ``ValueError``→422。
#    ⇒ 前端必须夹完**写回输入框**，否则作者填 150 看到 100 却不知情。
# 2. **``verdict`` / ``top_issues`` 后端零校验**（service 层原样保留进 JSON）。
#    ⇒ 长度约束只能在前端兜。
# 3. **judge_json 会存任意扩展键**：service docstring 明写「额外 verdict / top_issues /
#    score_avg / usage / dry_run 等字段一并存入 JSON（宽松校验）」。
#    ⇒ `QualityJudgeRecord` **必须 `extra="allow"`**；声明成严格模型会把这些键
#    静默丢掉（这正是 `tests/api/test_volume_membership_contract.py` 守的形状）。


class QualityJudgeRecord(BaseModel):
    """落库到 ``quality_reports.judge_json`` 的一格人工评分。

    ``extra="allow"`` 是**必需**的，理由见上方第 3 条：service 明确会一并存入
    ``score_avg / usage / dry_run`` 等扩展键。

    ⚠️ 本模型只用于**出参**（读回）。入参的校验口径更宽松，见 `QualityJudgePayload`。
    """

    model_config = ConfigDict(extra="allow")

    pacing: int
    style: int
    logic: int
    dialogue: int
    verdict: Optional[str] = None
    top_issues: Optional[list[str]] = None


class QualityJudgeResponse(BaseModel):
    """``POST /chapters/{cid}/quality/judge`` 的响应。

    ⚠️ ``judge`` 是 **nullable 但可缺省**：该章没有任何报告时后端 422，所以 200 回来
    时它一定非空；保留 ``None | None`` 是为了容忍存量行的 ``judge_json IS NULL``。
    """

    model_config = ConfigDict(extra="allow")

    report_id: str
    chapter_id: str
    # router 恒写这个键（`row.get("judge_json")`，无分时为 None）⇒ 必填可空。
    judge: Optional[QualityJudgeRecord]


__all__ = [
    "Issue",
    "QualityContext",
    "QualityReport",
    "QualityJudgeRecord",
    "QualityJudgeResponse",
    "QualityReportIssue",
    "QualityReportResponse",
]


# ------------------------------------------------------- quality 端点出参（2026-10-15 批次（六））

# ⚠️ 下面两个模型是 `GET /chapters/{cid}/quality` 与
# `POST /chapters/{cid}/quality/evaluate` 的出参。两条端点返回的是**同一份东西**
# （evaluate 末尾就是 `_attach_judge(latest_report(...))`），故共用一个模型。
#
# 三条实测得到的事实决定了模型怎么写：
#
# 1. **键集 = `quality_reports` 表的列集（`SELECT *`）＋ `judge`**。列集来源：
#    `0003_quality_reports.sql`（report_id/project_id/chapter_id/commit_id/run_id/
#    overall/scores_json/issues_json/created_at）+ `0012`（judge_json）+ `0024`
#    （draft_version）；`_attach_judge` 把 ``judge_json`` **弹出**并改写成 ``judge``。
#    ⇒ 表里再加一列，响应就多一个键 ⇒ 本模型必须 ``extra="allow"``，
#    否则新列会被 ``response_model`` **静默丢掉**（默认 ``extra="ignore"``）。
# 2. **`extra="allow"` 会吃掉「字段声明被删」这个信号**（键仍以 extra 身份透出）。
#    ⇒ 契约测试必须**另**断言 OpenAPI 的 ``properties`` / ``required``
#    （批次（五）突变 M20 实测存活的正是这一条）。
# 3. **severity 与 gate 是正交的两根轴，不许互相推导**（坑区「算出来的问题没人能说
#    『不』」的 P0-1 事故）。这里两者都声明为各自的 Literal，且 `gate` 有独立默认值
#    ``"auto"``——2026-09-18 之前落库的 issue 没有该键，靠这个默认值兼容。
#
# 为什么 `issues_json` 另立 `QualityReportIssue` 而不是直接复用上面的 `Issue`：
# `Issue` 是**引擎内部**类型（pydantic 校验会在构造期抛错），而 `issues_json` 是
# **历史落库数据**——里面可能混着 `gate` 字段引入之前的旧结构。出参模型必须对
# 存量脏数据鲁棒，故单列一份、字段更宽松（`extra="allow"`）。


class QualityReportIssue(BaseModel):
    """`issues_json[]` 的一格（**出参**形状；与内部 :class:`Issue` 字段同名同义）。

    ⚠️ ``extra="allow"``：issue 字典落库后可能被未来的规则追加证据字段
    （如 ``evidence_excerpt``），出参不该把它们裁掉。
    """

    model_config = ConfigDict(extra="allow")

    severity: Severity
    category: Category
    location: str = "<unknown>"
    rule_id: str
    message: str
    # 正交轴：回答「谁能说通过」，不从 severity 推导（2026-09-18 P0-1）。
    # 默认 "auto" 同时承担「2026-09-18 前的存量 issue 无此键」的兼容职责。
    gate: Gate = "auto"
    suggestion: Optional[str] = None
    evidence_refs: Optional[list[str]] = None
    judge_trace: Optional[dict[str, Any]] = None
    # 2026-11-25 S1/S2：来源轴与引证验真（存量报告缺这些键 → None，出参兼容）
    source: Optional[str] = None
    quote: Optional[str] = None
    quote_verified: Optional[bool] = None
    quote_match_mode: Optional[str] = None


class QualityReportResponse(BaseModel):
    """``GET /chapters/{cid}/quality`` 与 ``.../quality/evaluate`` 的出参。

    ``extra="allow"`` 的理由见上方第 1 条（键集随表列变化）。
    """

    model_config = ConfigDict(extra="allow")

    report_id: str
    project_id: str
    chapter_id: str
    commit_id: Optional[str] = None
    run_id: Optional[str] = None
    overall: int
    # 七子分 + ``_meta``（`scores_json` 落库形态）；解析失败时 service 兜成 ``{}``。
    scores_json: dict[str, Any] = Field(default_factory=dict)
    issues_json: list[QualityReportIssue] = Field(default_factory=list)
    # ``None`` = 该章尚无 draft / 存量报告未回填（0024 迁移的可空列）。
    draft_version: Optional[int] = None
    created_at: str
    # `_attach_judge` 恒写这个键；无 judge 时为 None。
    # ⚠️ 刻意**不给默认值**——给了默认值它在 OpenAPI 里就不是 required，
    # 而语义上它「恒在、可空」（与 ``QualityJudgeResponse.judge`` 同一口径）。
    # 非 null 的 judge_json 必然含四维分——`QualityService.save_judge_score`
    # 在写入前用 ``JUDGE_REQUIRED_SCORE_KEYS`` 校验过，缺键抛 ValueError（→422）。
    judge: Optional[QualityJudgeRecord]
    # B 级（2026-11-25）：**运行时**只读告警（当前唯一来源 = 会话疲劳 WRITE-SESSION-FATIGUE，
    # `quality/session_fatigue.py`）。不落库、不参与评分 ⇒ 独立于 `quality_reports` 列集，
    # 显式声明并默认空列表（列表端点不计算它 ⇒ 恒空；章节端点按需注入）。
    advisories: list[dict[str, Any]] = Field(default_factory=list)
