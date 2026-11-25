"""六子分 rule-based 计算（packages.core.quality）。

对齐权威文档 ``docs/evaluation/quality-scoring-v0.md`` §3.1-§3.6。

> **MVP 收窄**：六个子分均只实现 rule-based 部分并归一化到 [0, 100]；
> **LLM judge 部分按规格标记 deferred**（不参与数值，仅 README / _meta 声明）。
> §3.5 pacing MVP 阶段无 Scene 张力曲线标注，使用简化代理实现（末段钩子 + 极差）。

每个 ``score_*`` 函数签名：

- 输入字段以纯参数传入；plan/snapshot/delta 都是 dict。
- 返回 ``tuple[int, list[Issue]]``：score 与新追加的 issues。
- 纯函数；不依赖 pydantic / engine。
"""

from __future__ import annotations

from .ai_flavor import AI_FLAVOR_MARKERS, marker_hits_per_kchars
from .guardrails import (
    HOOK_MARKERS,
    _dialogue_chars,
    _norm,
    _paragraphs,
    _sentence_lengths,
)
from .issues import Issue, make_issue

# style 子分的 AI 味词表（V3.9 批次 3.4）：与 ai_trace 套话表共享 ai_flavor 常量，
# 本模块只负责「密度阈值」判定（分工见 ai_flavor 模块 docstring）。
AI_MARKERS: tuple[str, ...] = AI_FLAVOR_MARKERS

# ============================================================================
# 常量（建议值待校准）
# ============================================================================

#: 正文**读不到**（草稿表不可用 / 查询异常）时的占位正文。
#:
#: ⚠️ 与「该章确实没有草稿」（正文 = **空串** ``""``）**严格区分**：
#:
#: - 空正文 = 「没有可评估的内容」⇒ 既有行为（子分 100、0 issue）——**逐字不变**；
#: - 本占位符 = 「有正文但读不到」⇒ **不可检**：子分 0 + 一条可见的阻断级 issue。
#:
#: 2026-10-23 critical C-1 / D-6：此前「读不到」被折叠成「空正文」⇒ 质量门给
#: **从未被评估**的章节发满分 0 issue。
DRAFT_UNAVAILABLE = "[novelos:draft-unavailable]"
"""正文不可读时的占位符（消费方：:func:`score_style` / :func:`score_pacing`）。"""


def is_draft_unavailable(draft: str) -> bool:
    """``draft`` 是否为「正文读不到」的占位符（见 :data:`DRAFT_UNAVAILABLE`）。"""
    return (draft or "") == DRAFT_UNAVAILABLE


def _draft_unavailable_issue(subscore: str) -> Issue:
    """正文读不到 ⇒ 该子分**不可得**（沿用 aggregate 的「子分缺失」口径与 rule_id）。

    ⚠️ **复用** ``scoring_missing_subscore``（``issues.BLOCKING_RULES`` 成员）而不新增
    rule_id 的理由：新增 rule_id = 评分口径变更（``scoring_formula_hash`` 变 + README §4
    与 spec §3.7/§4 三处文档同步），超出本任务范围；而「正文读不到 ⇒ 无法给出有效评分」
    与该 id 的既有语义（「子分缺失（无法给出有效评分，系统级）」）**完全一致**。

    ⚠️ **同一 rule_id 现覆盖两类语义**（2026-10-23 对抗审查 A 登记，客户端须知）：

    - aggregate 侧（子分为 ``None``）：message = 「{name} 子分缺失」；
    - 本模块侧（正文读不到）：message **一律以「正文读不到」开头**，
      ``suggestion`` **一律以「不可检：」开头**。

    ⇒ **客户端请按 message / suggestion 判别**，别只看 rule_id。
    """
    return make_issue(
        severity="error",
        category=subscore,  # type: ignore[arg-type]
        rule_id="scoring_missing_subscore",
        message=(
            f"正文读不到（草稿表不可用）：{subscore} 子分不可得，"
            "本次评估未进行，无法给出有效评分"
        ),
        suggestion=(
            "不可检：草稿表（drafts）不可用，本次评估未进行 —— "
            "这不是质量意见，请修复草稿表后重跑（不要去补 plan_json / submit_delta）"
        ),
        # 2026-11-25 S2：技术故障来源轴——issue_gate 对它恒 block（fail-closed），
        # 即使快通道（report 模式）也不例外；与「LLM 语义永不 block」互为反面。
        source="system_fault",
    )


# ---- plot (§3.1) -----
PLOT_BEAT_MISSING_DEDUCTION: int = 5
"""每条 key_beats 在 delta.new_events 中无任何子串命中即扣此分。"""

PLOT_UNAUTHORIZED_EVENT_DEDUCTION: int = 10
"""每条超出 plan 的 event 扣此分（阈值：超过 plan 数 + 2 即开始扣）。"""

PLOT_NO_PLAN_NEUTRAL: int = 85
"""plan 无 key_beats 时的中性分。"""

# ⚠️ **依据强度：规格来源（非实测分位）**（2026-10-22 批次二十一补记）。
#   出处：``packages/core/quality/README.md`` §4 子分表（plot 行）——
#   「``len(new_events) > key_beats + 2`` ⇒ 每超额 -10」。
#   ⇒ 数值来自**规格给定**，**不是**本仓实测分位；引用时勿称「实测阈值」。
PLOT_EXTRA_SLACK: int = 2
"""len(new_events) > len(key_beats) + PLOT_EXTRA_SLACK 才算"超额"。"""

# ---- continuity (§3.3) -----
# 按 rule_id 给定扣分；按 1 章只扣 1 次；warning ×0.5。
_CONTINUITY_DEDUCTIONS: dict[str, float] = {
    "RULE_CHAR_DEAD_ACTIVE": 30.0,
    "RULE_CHAR_BEFORE_MISMATCH": 5.0,
    "RULE_WORLD_HARD_RULE_CHANGED": 30.0,
    "RULE_WORLD_SOFT_RULE_CHANGED": 15.0,
    "RULE_TIMELINE_NON_MONOTONIC": 25.0,
    "RULE_TIMELINE_NEGATIVE_DAY": 12.0,
    "RULE_KNOWLEDGE_LEAK": 25.0,
}
_CONTINUITY_CATEGORIES = frozenset(
    {
        "character_contradiction",
        "world_rule_contradiction",
        "timeline_consistency",
        "knowledge_leakage",
    }
)

# ---- style (§3.4) -----
STYLE_SENTENCE_LEN_RANGE: tuple[int, int] = (12, 28)
STYLE_SENTENCE_LEN_DEDUCTION: int = 10

# trigram 重复率两档阈值（2026-09-18 重定；旧值 0.08 单档已废弃，理由见下）。
#
# 实测分布（2026-09-18 复算；口径 = 对每章最新草稿调 :func:`_trigram_repetition_rate`，
# 人类侧读内容仓 ``NovelOS-Content/reference-books/.../*.txt``；语料与 ``beat_repeat`` 同一批）：
#
# - 人类锚点书（内容仓 ``NovelOS-Content/reference-books/榜一-快穿之人渣洗白手册``
#   侯府弧 19 章，只读）：mean 0.0754 / median 0.0787 / min 0.0535 / **max 0.0949**；
# - 生成侧（``data/novelos.db`` 全项目最新草稿 92 章）：min 0.0619 / p25 0.1100 /
#   p50 0.1333 / p75 0.1494 / **p85 0.1621** / p90 0.1749 / p95 0.1850 /
#   p99 0.2022 / **max 0.2097**；仅 2/92 章低于 0.08。
# - 真实事故章（P0-1）：**0.3037**（``ch_92bac068ff0d`` v6 / 2374 字，该值存于
#   ``quality_reports.issues_json`` 的历史报文；同章其余 12 版为 0.085~0.130，
#   即事故是**单版异常**、不是整章问题——这正是「单章先验不足以为阈值定锚」的实证）。
#
# 旧值 0.08 落在**分布内部**（人类锚点书 9/19 章、生成侧 90/92 章都超）⇒ confirm 档
# 变成「人人必点」的橡皮图章，比不设门更坏。
#
# 三档预期判定（改常量前先照此表核对）：
#
# | 文本 | 实测率 | 预期后果 |
# |---|---|---|
# | 人类锚点书（7.4% 均带，max 9.49%） | ≤0.0949 | **无任何 issue**（连 warn 都不出） |
# | 生成侧普通章（p50 13.3%） | 0.13 | **无任何 issue** |
# | 生成侧偏上章（p85 16.2% / max 21.0%） | 0.16~0.21 | 至多 **warn**（gate=auto，无后果） |
# | 真实事故章 | 0.3037 | **confirm**（须显式接受才放行） |
STYLE_TRIGRAM_WARN_THRESHOLD: float = 0.16
"""trigram warn 档阈值：出 warning issue，``gate=auto``（无后果，只提示）。

取生成侧 **p85 = 0.1621** 圆整 —— 「比自家 85% 的章更重复」才提示；人类锚点书
最大值 0.0949 只有该值的 0.59 倍 ⇒ 正常人稿一条都不报。往下取（如 0.10）会让
65% 的生成章亮灯，属于「命中即报把正常写法与真信号混在一起」的噪声形状。
"""

STYLE_TRIGRAM_CONFIRM_THRESHOLD: float = 0.25
"""trigram confirm 档阈值：超此值才把该条 issue **单条上修**为 ``gate="confirm"``
（不许静默通过，须 ``gate_override`` 显式接受；见 ``issues.issue_gate`` 第 3 条路径）。

取「生成侧最大值 0.2097」与「真实事故章 0.3037」的**几何中点**（√(0.2097×0.3037)
= 0.252）圆整：即「比迄今测到的最差生成章还要重复 19% 以上」才要求作者签字。
判别：92 章生成侧 0 章达标（现有语料里 confirm 只对事故级文本生效），
人类锚点书 max 0.0949 仅为该值的 38%。
"""

STYLE_TRIGRAM_DEDUCTION: int = 15
"""任一档命中都扣此分（severity 恒 warning；后果差异只体现在 gate 轴，不体现在分数）。"""
STYLE_AI_MARKER_PER_KCHARS: float = 5.0
STYLE_AI_MARKER_DEDUCTION: int = 15
STYLE_DIALOGUE_RATIO_RANGE: tuple[float, float] = (0.15, 0.65)
STYLE_DIALOGUE_DEDUCTION: int = 5

# ---- pacing (§3.5) -----
PACING_FLAT_DEDUCTION: int = 20
PACING_NO_END_HOOK_DEDUCTION: int = 15
# ⚠️ **依据强度：规格来源（非实测分位）**（2026-10-22 批次二十一补记）。
#   出处：README §4 子分表（pacing 行）——「5 段对话密度极差 < 0.05 -20」。
PACING_FLAT_RANGE_THRESHOLD: float = 0.05
# ⚠️ **依据强度：规格来源（非实测分位）**（2026-10-22 批次二十一补记）。
#   出处同上（pacing 行）——MVP 代理实现按「5 段对话密度」分段，且「段落 < 1 不扣分」
#   ⇒ 段落目标与对话密度同口径，**5 段**。
PACING_PARAGRAPH_TARGET: int = 5

# ---- foreshadowing (§3.6) -----
# ⚠️ **依据强度：规则推导**（2026-10-22 批次二十一补记）。
#   数值由下方 :data:`FORESHADOW_PLANT_WEIGHT` 的**约束 A** 反推：只埋不兑的铺垫章
#   得分（= 中性分 + 权重增量）必须 **≥ 中性分**，否则「多埋钩子反而比不埋低分」
#   会诱导作者无视伏笔 ⇒ 中性分 ≤ 85 ⇒ 取 85。
#   ⇒ 它**不是**独立拍脑袋的数，但也**不是**语料实测分位。
FORESHADOW_NO_HOOKS_NEUTRAL: int = 85
"""本章完全不涉及钩子（new_hooks / resolved_hooks 均为空）时的中性分。"""

# ⚠️ **依据强度：规则推导（约束给出区间，区间内的具体取值是经验选择）**
# （2026-10-22 批次二十一补记）。下方 docstring 已逐条写出推导：
#   **0.85 ≤ w < 1 由约束 A/B 给出**；**具体取 0.9** 是该区间内的经验选择
#   （非语料实测分位），引用时勿称「实测标定值」。
FORESHADOW_PLANT_WEIGHT: float = 0.9
"""埋设通道权重（V3.9 批次 3.2「埋设/兑现双通道」公式）。

推导（取值表见 ``docs/evaluation/quality-scoring-v0.md`` §3.6 与 README §5.2）：

- 兑现（resolved_hooks）是价值事件，权重 1.0；埋设（new_hooks）是贡献，按权重 w 计入；
- 约束 A：只埋不兑的铺垫章得分必须 ≥ 中性分 85，否则「多埋钩子反而比不埋低分」，
  会诱导作者无视伏笔 ⇒ w ≥ 0.85；
- 约束 B：只兑不埋 = 100（满分锚点）；埋 + 兑应高于只埋（兑现的增量价值）；
- 取 w = 0.9：只埋 1~N = 90（中性偏上）；埋 1 兑 1 = 95；埋 3 兑 1 = 92；只兑 = 100。
- 长期不兑不做数值惩罚（避免与中性分倒挂），由 payoff H-2 / H-3 warning 标出。
"""


# ============================================================================
# plot (§3.1)
# ============================================================================


def score_plot(plan: dict, delta: dict) -> tuple[int, list[Issue]]:
    """§3.1 plot 规则子分。

    起点 100；plan.key_beats 中每条未命中扣 5；超额事件（>key_beats + 2）每个扣 10。
    plan 无 key_beats ⇒ 85 中性 + info issue。
    """
    key_beats = (plan or {}).get("key_beats") if isinstance(plan, dict) else None
    new_events = (delta or {}).get("new_events") if isinstance(delta, dict) else None
    new_events = new_events if isinstance(new_events, list) else []

    issues: list[Issue] = []
    if not isinstance(key_beats, list) or not key_beats:
        issues.append(
            make_issue(
                severity="info",
                category="plot",
                rule_id="RULE_PLOT_NO_PLAN",
                message="plan 无 key_beats，返回中性分",
            )
        )
        return PLOT_NO_PLAN_NEUTRAL, issues

    # 构造新事件的命中语料：name + description 汇总为一个大字符串池
    event_corpus: list[str] = []
    for ev in new_events:
        if isinstance(ev, dict):
            name = ev.get("name") or ""
            desc = ev.get("description") or ""
            text = f"{name}\n{desc}"
            event_corpus.append(_norm(text))
    corpus_text = "\n".join(event_corpus)

    score = 100
    missing = 0
    for beat in key_beats:
        if not isinstance(beat, dict):
            continue
        summary = beat.get("summary")
        if not isinstance(summary, str) or not summary:
            continue
        if _norm(summary) not in corpus_text:
            missing += 1

    if missing:
        score -= PLOT_BEAT_MISSING_DEDUCTION * missing

    # 超额事件
    extra = max(0, len(new_events) - len(key_beats) - PLOT_EXTRA_SLACK)
    if extra:
        score -= PLOT_UNAUTHORIZED_EVENT_DEDUCTION * extra

    return max(0, int(score)), issues


# ============================================================================
# character (§3.2)
# ============================================================================


def score_character(snapshot: dict, delta: dict) -> tuple[int, list[Issue]]:
    """§3.2 character 子分（一半来自 rule-based；此处先实现 rule 部分）。

    score = 一致率 × 100；rate = (total - mismatch) / total。
    mismatch 与 guardrail 的 ``RULE_CHAR_BEFORE_MISMATCH`` 共用判定，不重复 push issue。
    """
    issues: list[Issue] = []
    if not isinstance(delta, dict):
        return 100, issues
    changes = delta.get("character_changes") or []
    if not isinstance(changes, list) or not changes:
        return 100, issues

    snap_char_by_id: dict[str, dict] = {}
    for c in (snapshot or {}).get("characters") or []:
        if isinstance(c, dict) and isinstance(c.get("character_id"), str):
            snap_char_by_id[c["character_id"]] = c

    total = 0
    mismatch = 0
    for ch in changes:
        if not isinstance(ch, dict):
            continue
        op = ch.get("op")
        if op != "update":
            continue
        before = ch.get("before")
        field = ch.get("field")
        cid = ch.get("character_id") or ch.get("target_id")
        if not (isinstance(field, str) and isinstance(cid, str)):
            continue
        snap_char = snap_char_by_id.get(cid)
        if not isinstance(snap_char, dict):
            continue
        snap_state = snap_char.get("current_state") or {}
        if field not in snap_state:
            continue
        total += 1
        if not isinstance(before, (str, int, float, bool)):
            continue
        if snap_state.get(field) != before:
            mismatch += 1

    if total == 0:
        return 100, issues
    rate = (total - mismatch) / total
    return max(0, int(rate * 100)), issues


# ============================================================================
# continuity (§3.3)
# ============================================================================


def score_continuity(issues_in: list[Issue]) -> tuple[int, list[Issue]]:
    """§3.3 continuity 子分。

    起点 100；按 rule_id 扣分（warning ×0.5、error 全额），同 rule_id 一章只扣一次。
    只看 guardrail 已写入的 issues；不重复 push 自己的 issue。
    """
    score = 100
    seen: set[str] = set()
    for it in issues_in or []:
        if not isinstance(it, Issue):
            continue
        cat = it.category
        if cat not in _CONTINUITY_CATEGORIES:
            continue
        rid = it.rule_id
        if rid in seen:
            continue
        if rid not in _CONTINUITY_DEDUCTIONS:
            continue
        seen.add(rid)
        full = _CONTINUITY_DEDUCTIONS[rid]
        amount = full if it.severity == "error" else full * 0.5
        score -= amount

    return max(0, int(score)), []


# ============================================================================
# style (§3.4)
# ============================================================================


def _trigram_counts(text: str) -> dict[str, int]:
    """返回规范化文本的 trigram → 出现次数。"""
    t = _norm(text)
    n = 3
    if len(t) < n:
        return {}
    counts: dict[str, int] = {}
    for i in range(len(t) - n + 1):
        s = t[i : i + n]
        counts[s] = counts.get(s, 0) + 1
    return counts


def _trigram_repetition_rate(text: str) -> float:
    """返回 trigram 重复率 = ``(sum max(0, count-1)) / total_trigrams``。"""
    counts = _trigram_counts(text)
    if not counts:
        return 0.0
    total = sum(counts.values())
    extras = sum(c - 1 for c in counts.values() if c > 1)
    return extras / total if total else 0.0


def _top_repeated_trigrams(text: str, top: int = 3) -> list[str]:
    """返回重复次数最高的若干 trigram，形如 ``"「破屋的」×12"``（供证据摘录）。

    P0-1（2026-09-18）：``RULE_STYLE_REPETITION_TRIGRAM`` 超过 confirm 阈值时要求
    作者显式接受，因此 issue 必须带上**可核对的证据**，不能只给一个比率数字。
    **两档都带**（warn 档也带）：档位可能随改稿变化，证据不该时有时无。
    """
    counts = _trigram_counts(text)
    repeated = [(n, c) for n, c in counts.items() if c > 1]
    repeated.sort(key=lambda kv: (-kv[1], kv[0]))
    return [f"{s}×{c}" for s, c in repeated[:top]]


def _dialogue_ratio(draft: str) -> float:
    total = len(draft or "")
    if total == 0:
        return 0.0
    return _dialogue_chars(draft) / total


def _avg_sentence_length(draft: str) -> float:
    lens = _sentence_lengths(draft)
    if not lens:
        return 0.0
    return sum(lens) / len(lens)


def score_style(draft: str) -> tuple[int, list[Issue]]:
    """§3.4 style 子分（rule-based 部分）。

    trigram 重复率是**两档**算子：> :data:`STYLE_TRIGRAM_WARN_THRESHOLD` 出 warning
    （``gate=auto``），> :data:`STYLE_TRIGRAM_CONFIRM_THRESHOLD` 才把该条上修为
    ``gate="confirm"``；两档扣分相同，severity 恒 warning（后果在 gate 轴，不在 severity）。
    """
    issues: list[Issue] = []
    score = 100

    # ⚠️ 「正文读不到」≠「正文为空」：前者**不可检**（0 分 + 可见的阻断级 issue），
    # 后者是「该章确实没有草稿」⇒ 走既有的空正文分支（逐字不变，见下）。
    if is_draft_unavailable(draft):
        return 0, [_draft_unavailable_issue("style")]

    avg = _avg_sentence_length(draft or "")
    if avg > 0 and not (
        STYLE_SENTENCE_LEN_RANGE[0] <= avg <= STYLE_SENTENCE_LEN_RANGE[1]
    ):
        score -= STYLE_SENTENCE_LEN_DEDUCTION

    trigram_rate = _trigram_repetition_rate(draft or "")
    if trigram_rate > STYLE_TRIGRAM_WARN_THRESHOLD:
        score -= STYLE_TRIGRAM_DEDUCTION
        # 两档（2026-09-18）：warn 档只出条目（gate=auto，无后果）；超 confirm 阈值才
        # 把**这一条**上修为 gate="confirm"——规则 id 不变，后果随量级变，走
        # ``issues.issue_gate`` 的单条显式上修路径（静态 rule_id 表表达不了「同一条规则
        # 两种量级」，见 issues.CONFIRM_RULES 注释）。
        needs_confirm = trigram_rate > STYLE_TRIGRAM_CONFIRM_THRESHOLD
        issues.append(
            make_issue(
                severity="warning",
                category="style",
                rule_id="RULE_STYLE_REPETITION_TRIGRAM",
                message=(
                    f"trigram 重复率 {trigram_rate:.2%} > 确认阈值 "
                    f"{STYLE_TRIGRAM_CONFIRM_THRESHOLD:.0%}（须显式接受才放行）"
                    if needs_confirm
                    else f"trigram 重复率 {trigram_rate:.2%} > 警告阈值 "
                    f"{STYLE_TRIGRAM_WARN_THRESHOLD:.0%}"
                ),
                # P0-1：要求显式接受的档位必须带可核对证据（作者要看见自己在接受什么）。
                evidence_refs=_top_repeated_trigrams(draft or ""),
                gate="confirm" if needs_confirm else None,
            )
        )

    n_chars = len(draft or "")
    if n_chars > 0:
        marker_per_k = marker_hits_per_kchars(draft or "", AI_MARKERS)
        if marker_per_k >= STYLE_AI_MARKER_PER_KCHARS:
            score -= STYLE_AI_MARKER_DEDUCTION

    dr = _dialogue_ratio(draft or "")
    if dr > 0 and not (
        STYLE_DIALOGUE_RATIO_RANGE[0] <= dr <= STYLE_DIALOGUE_RATIO_RANGE[1]
    ):
        score -= STYLE_DIALOGUE_DEDUCTION

    return max(0, int(score)), issues


# ============================================================================
# pacing (§3.5)
# ============================================================================


def _contains_hook(text: str) -> bool:
    return any(m in (text or "") for m in HOOK_MARKERS)


def score_pacing(draft: str) -> tuple[int, list[Issue]]:
    """§3.5 pacing 子分（MVP 代理实现）。

    - 5 段对话密度极差 < 0.05 ⇒ -20（平铺）。
    - 末段无钩子 ⇒ -15。
    - 段数 < 1 时不扣分（视为空文本）。
    """
    issues: list[Issue] = []
    # ⚠️ 「正文读不到」≠「正文为空」：前者**不可检**（0 分 + 可见的阻断级 issue），
    # 后者是「该章确实没有草稿」⇒ 走下面的空正文分支（100 分 / 0 issue，逐字不变）。
    if is_draft_unavailable(draft):
        return 0, [_draft_unavailable_issue("pacing")]
    if not draft:
        return 100, issues

    paras = _paragraphs(draft)
    if not paras:
        return 100, issues

    score = 100

    # 均分 5 段（按段落数；段落 < 5 时按段落数）
    n_seg = min(PACING_PARAGRAPH_TARGET, len(paras))
    seg_size = max(1, len(paras) // n_seg) if n_seg > 0 else 1
    densities: list[float] = []
    for i in range(n_seg):
        start = i * seg_size
        end = (i + 1) * seg_size if i < n_seg - 1 else len(paras)
        seg_text = "\n".join(paras[start:end])
        d = _dialogue_chars(seg_text) / max(1, len(seg_text))
        densities.append(d)

    if densities and (max(densities) - min(densities)) < PACING_FLAT_RANGE_THRESHOLD:
        score -= PACING_FLAT_DEDUCTION

    last_para = paras[-1] if paras else ""
    if last_para and not _contains_hook(last_para):
        score -= PACING_NO_END_HOOK_DEDUCTION

    return max(0, int(score)), issues


# ============================================================================
# foreshadowing (§3.6)
# ============================================================================


def score_foreshadowing(snapshot: dict, delta: dict) -> tuple[int, list[Issue]]:
    """§3.6 foreshadowing 子分（V3.9 批次 3.2 起为「埋设 / 兑现双通道」）。

    ```
    score = round(100 × (resolved + 0.9 × new) / (resolved + new))
    ```

    - 只兑不埋 = 100；只埋不兑 = 90（中性偏上，见 :data:`FORESHADOW_PLANT_WEIGHT` 推导）；
      埋 + 兑高于只埋（兑现增量价值）；
    - 完全不涉及钩子 ⇒ 85 中性 + info（与旧口径一致）；
    - 长期不兑不进数值惩罚 —— 由 payoff H-2 / H-3 warning 标出。

    旧口径（V3.9.2 前）为纯兑现率 ``resolved / (new + resolved)``：铺垫期章节
    （只埋不兑）结构性地拿 0 分，且低于「完全不涉及钩子」的 85 中性分，属于倒挂；
    本函数即修复该行为（前后对照表见 README §5.2）。
    """
    issues: list[Issue] = []
    if not isinstance(delta, dict):
        return 100, issues

    new_hooks = delta.get("new_hooks") or []
    resolved = delta.get("resolved_hooks") or []
    if not isinstance(new_hooks, list):
        new_hooks = []
    if not isinstance(resolved, list):
        resolved = []

    involved = len(new_hooks) + len(resolved)
    if involved == 0:
        issues.append(
            make_issue(
                severity="info",
                category="foreshadowing",
                rule_id="RULE_FORESHADOW_NO_HOOKS",
                message="本章未涉及任何钩子",
            )
        )
        return FORESHADOW_NO_HOOKS_NEUTRAL, issues

    weighted = len(resolved) + FORESHADOW_PLANT_WEIGHT * len(new_hooks)
    score = int(round(100.0 * weighted / involved))
    return max(0, min(100, score)), issues


__all__ = [
    "score_plot",
    "score_character",
    "score_continuity",
    "score_style",
    "score_pacing",
    "score_foreshadowing",
]
