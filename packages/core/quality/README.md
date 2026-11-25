# core.quality — Quality Engine 纯核心

> 职责：实现 `docs/evaluation/quality-scoring-v0.md` 的 Quality Score 计算与 Guardrail 检查，
> 提供纯函数式评估能力（无 DB、无 pipeline 集成）。
> Sprint 6 上半产出；DB / pipeline 接入由 Sprint 6 下半集成任务在本包之上完成。

---

## 1. 模块结构

```
packages/core/quality/
├── __init__.py                 # 公共 API 导出（门面）
├── README.md                   # 本文件
├── models.py                   # pydantic：Issue / QualityContext / QualityReport
├── issues.py                   # Issue 构造器 / severity 矩阵 / 阻断白名单 BLOCKING_RULES / 确认白名单 CONFIRM_RULES
├── aggregate.py                # 七维平均 compute_overall + scoring_formula_hash（覆盖 severity 矩阵）+ GateSummary
├── engine.py                   # QualityEngine.evaluate(ctx) -> QualityReport
├── service.py                  # 落库层：QualityService / build_quality_context / compute_char_stats
├── guardrails.py               # 8 条 Guardrail（spec §4.1-§4.8）；公共 helper compute_shingles
├── scoring.py                  # 六子分 rule-based
├── payoff.py                   # 爽感 H-1~H-5（spec §3.7）
├── ai_flavor.py                # AI 味信号共享词表与密度工具
├── ai_trace.py                 # AI 痕迹子分（章内/跨章重复 + 套话命中）
├── ai_patterns.py              # AI 味 / AI 腔确定性检测——门面（规则表 + 唯一入口 scan_ai_patterns + 再导出）
├── ai_patterns_sentence.py     # 句式 / 词面族算子（禁用词 / 三连句式 / 代词堆砌 / 标点滥用 / 解释腔 / 对举）
├── ai_patterns_paragraph.py    # 段落族算子（短段 / 长段 / 拟人化喻体）
├── ai_patterns_dialogue.py     # 对白族算子（对白可见字占比 / 相邻对白回声）
├── ai_patterns_text.py         # 段切分口径（\n+）与最小判定长度（多族共用单点）
├── beat_repeat.py              # 同章远距小句字面复现（AI-BEAT-REPEAT）
├── continuity_taxonomy.py      # 评审固定分类法 + 连续性规则 id 稳定名册
├── continuity_time.py          # 章内时点矛盾（CONT-CLOCK-DAYBREAK / CONT-TIME-BACKSTEP）
├── normalize.py                # 正文规整与内部标识检出
├── outline_check.py            # 卷纲质量检查
├── style_trend.py              # Style 跨章趋势监测（M2-C）
├── wordcount.py                # 章节字数度量与字数带（V3.7）
├── session_fatigue.py          # 跨章会话疲劳只读告警（B 级 2026-11-25：8 章窗 / 后半衰减 25%）
├── detector_evidence.json      # 检测器效果证据表（人工维护；漂移看守比对代码实际值）
└── detector_evidence_corpus/   # 合成代理语料（供召回脚手架自检；**不是**人类基线）
```

> 本清单的 **`.py` 部分（24 个）**与 `tests/unit/quality/test_quality_module_inventory.py`
> **双向核对**：该用例解析**本段代码树**里的 `.py` 条目，与 `packages/core/quality/`
> 的 `glob("*.py")` **现场派生**清单比较（集合相等 ⇒ 本 README 多列 / 少列都红）。
> ⚠️ 权威清单仍是**目录**（不手挑名册）；本清单只是**待比对副本**。
> **改模块（新增 / 删除 / 改名）必须同批同步本段**，否则
> `test_quality_module_inventory_is_exact` 必红（2026-10-23 批次二十六 B 路 R-2）。

---

## 2. 公共 API（任务书与 `__init__.py` 对齐）

```python
from packages.core.quality import (
    QualityEngine,          # 主入口
    QualityContext,         # 评估输入
    QualityReport,          # 评估输出（含 _meta）
    Issue,                  # 单条问题
    compute_overall,        # §2.1 公式（直接调用，便于测试）
    MVP_SEVERITY_MATRIX,    # severity 矩阵常量（自检/文档用）
    BLOCKING_RULES,         # 阻断白名单（V3.9 批次 3.1）
    is_blocking_issue,      # blocking / informational 判定
    CONFIRM_RULES,          # 确认白名单（P0-1：不许静默通过的重复类算子）
    issue_gate,             # 后果档解析（auto / confirm / block，权威入口）
    GateSummary,            # 聚合侧的 block / confirm 摘要（engine 落 _meta.gate_summary）
    guardrails, scoring,    # 子模块（内部 helper）
)

# 公共 helper：13 字滑动 shingle 计算（spec §4.6 / Q6 / ai_trace 复用入口）
from packages.core.quality.guardrails import compute_shingles
from packages.core.quality.ai_trace import compute_ai_trace
# AI 味共享词表 + 密度工具（V3.9 批次 3.4）
from packages.core.quality.ai_flavor import AI_FLAVOR_MARKERS, AI_CLICHES, scan_ai_patterns
```

`QualityEngine.evaluate(ctx: QualityContext) -> QualityReport`：

- 纯函数，无副作用。
- 编排顺序固定：guardrails → compliance → payoff → 6 子分（continuity 复用已收集 issues）→ 聚合 → 报告。
- 报告 `_meta` 字段固定 4 键：`scoring_version="quality-scoring-v0"` / `llm_judge="deferred"` / `evaluated_at=now_iso()` / `scoring_formula_hash=<公式 + severity 配置指纹 sha256 前 16 位>`。

---

## 3. 输入与输出

**输入 `QualityContext`**（pydantic）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `chapter_id` | str | 是 | 章节 ID（如 `ch_<12hex>`）。 |
| `chapter_number` | int | 是 | 章节序号（1-based）；H-4 黄金三章专用。 |
| `draft` | str | 否 | 章节正文。 |
| `plan` | dict | 否 | `chapter_plan` 形态；plot 子分读 `key_beats[]`。 |
| `snapshot_pre` | dict | 否 | 提交前 Canonical State dict。 |
| `delta` | dict | 否 | Observer Delta dict（顶 7 数组 + 元信息）。 |
| `payoff_history` | list[int] | 否 | 最近 N 章每章 payoff 计数。 |
| `reference_texts` | list[str] | 否 | REQ-Q6 参照书。 |
| `whitelist` | list[str] | 否 | REQ-Q6 公共 shingle 白名单。 |
| `ai_chars` / `human_chars` | int | 否 | REQ-Q8 字符数。 |
| `char_stats_note` | str \| None | 否 | REQ-Q8 统计口径 note（V3.9 3.3 新增）：`build_quality_context` 按 `drafts.created_by` 推断出 AI 侧字符 / 遇到未知 created_by 时写入；engine 透传给 `req_q8` 作为 info issue（`RULE_Q8_STATS_NOTE`）留痕。 |
| `previous_drafts` | list[str] | 否 | ai_trace 跨章子信号：同项目最近 N 章正文（章节号降序），由 `build_quality_context` 现场拉取；缺失则跨章子信号降级满分。 |
| `draft_version` | int \| None | 否 | `draft` 取自哪一版草稿（P1-1 新增）：由 `build_quality_context` 经共享解析单点 `packages.domain.chapter.draft_resolver.resolve_draft` 与正文**同一次**读出，engine 原样回显进 `QualityReport.draft_version`；`None` = 该章尚无草稿 / 调用方自行构造 ctx。 |
| `commit_id` / `run_id` | str \| None | 否 | 仅做回显。 |

**输出 `QualityReport`**（pydantic）：九字段（七子分 + overall + issues） + `_meta` + 回显字段；`_meta` 使用 JSON 别名 `_meta`（Python 属性名 `meta`）。回显字段含 `draft_version`（V3.9 4.3 新增，可空）：经 `build_quality_context` → `QualityEngine.evaluate` 的正规路径由 ctx 带上（与正文同源，P1-1）；仅在调用方直接构造 `QualityReport` 时才由 `QualityService.save_report` 取当前最新 `drafts.version` 兜底补全。无草稿时为 `None`，用于改稿重评后把历史报告对应回草稿版本。

`build_quality_context(..., draft_version=None)`（P1-1）：`None` = 取当前最新一版；评审 / 提交门禁等「手里有一版被审对象」的调用方应显式传入（与 `quality_reports.draft_version` 同一口径）。

---

## 4. Issue 与 severity 矩阵

### 4.1 Issue 字段（spec §1.3）

```python
class Issue(BaseModel):
    severity: Literal["error","warning","info"]
    category: Literal[...]  # 14 个值，与 guardrail / 子分 / 爽感一一对齐
    location: str            # "<chapter_id>" 或 "<chapter_id>:<scene_id>"，缺则 "<unknown>"
    rule_id: str             # "RULE_<NAME>" 或特殊：SCHEMA_VALIDATION_FAILED / scoring_missing_subscore
    message: str             # 人类可读一句话
    gate: Literal["auto","confirm","block"]  # 后果档（2026-09-18 P0-1）；见 §4.3
    suggestion: Optional[str]
    evidence_refs: Optional[list[str]]
    judge_trace: Optional[dict]
```

14 个 `category`（顺序与 `packages/core/quality/issues.py` 的 `Category` 字面量逐字一致）：
`schema_validity / timeline_consistency / character_contradiction / world_rule_contradiction / knowledge_leakage / plot / character / continuity / style / pacing / foreshadowing / ai_trace / payoff / compliance`。

> ⚠️ `ai_trace` 是 ai_trace 子分（§5.4）产出的 issue 类别——V3.9 加 ai_trace 子分时
> 同步加进 `Category`，本 README 此前漏列（写成 13 个），2026-10-23 订正。

`gate` 是 **severity 之外的第二根轴**（「多严重」vs「必须怎么处理」）。
``make_issue`` 与 ``QualityEngine.evaluate`` 会材料化该字段落库（前端 / API 可直接读），
但**权威是 ``issues.issue_gate(issue)``**：字段只能把表外规则单条**上修**为 ``confirm``，
不能把表内规则降级，``block`` 更不接受字段指定（一律实时由 ``severity + BLOCKING_RULES`` 推出）。
详见 §4.3。

### 4.2 MVP severity 矩阵（主会话拍板口径；V3.9 批次 3.1/3.3/3.5 校正）

| category | MVP 最高 | 实现来源 |
|---|---|---|
| schema_validity | **error** | spec §4.1 |
| character_contradiction | **error** | spec §4.3 |
| world_rule_contradiction | **error** | spec §4.4 |
| compliance（REQ-Q6 / Q7 / Q8） | **error**（Q6 error；Q7 仅 warning；**Q8 默认 warning**——见 §4.3） | spec §4.6/4.7/4.8 + V3.9 3.3 |
| timeline_consistency | warning | spec §4.2，MVP 收窄 |
| knowledge_leakage | warning | spec §4.5，MVP 收窄 |
| 其余子分（plot/character/continuity/style/pacing/foreshadowing） | warning | spec §3.1-§3.6 |
| payoff（H-1~H-5） | **warning**（矩阵封顶；H-3 连续 ≥3 章命中时读矩阵也只得 warning，**不阻断**） | spec §3.7 + V3.9.1 收窄 |

矩阵常量导出为 `from packages.core.quality import MVP_SEVERITY_MATRIX` 与 `mvp_max_severity(cat)`；
规则级偏离（如 Q8）在 `MVP_RULE_OVERRIDES`，读取用 `rule_default_severity(rule_id, category)`。

**升级到 error**：把规格行的 severity 改为 `error` 即可；M0→V1 升级示例见 §6。
注意 `payoff` 行：矩阵封顶 warning，且 `payoff._payoff_severity()` 真读矩阵（V3.9.1 后）——
因此 H-3 连续 ≥3 章命中不会阻断。**改 payoff severity 的正确方式是改矩阵那一行**，
不要在规则里硬编码 error（历史文档曾写「H-3 可升 error」，已按代码现状校正，见 §5.3）。

### 4.3 后果档：blocking / informational / confirm（V3.9 批次 3.1 + 2026-09-18 P0-1）

`severity == "error"` 不再一律把 overall 归零。**overall 归零与后果档的唯一权威都是
`issues.issue_gate(issue)`**（`is_blocking_issue` 只判「规则够不够格」，不含来源轴——任何
「要不要停」的判定必须走 `issue_gate` / `GateSummary`，拿它另算一套会让 LLM 语义 issue
从后门硬停）：

```
source    ∈ {deterministic（缺省）, llm_semantic, system_fault}
block     ⟺ source == "system_fault"
            或（source ≠ llm_semantic 且 severity == "error" 且 rule_id ∈ BLOCKING_RULES）
confirm   ⟺ rule_id ∈ CONFIRM_RULES（与 severity 无关）
            或该条被显式上修（gate="confirm"）
            或 source == "llm_semantic" 且原本会判 block（封顶 confirm，永不硬停）
auto      ⟺ 其余
```

**来源轴（2026-11-25 S2）**：`llm_semantic`（LLM 语义判定）最高封顶 `confirm`——判不准的
语义判断亮红只会制造假阻断，所以它永远进不了 `block` 组，但仍要求作者显式接受；
`system_fault`（技术故障：草稿不可读 / 子分缺失 / parser 崩溃）恒 `block`，即使 severity
只是 info——「不可检」不是判定结果，是判定不可用，一律 fail-closed（快通道也不例外）。
存量 issue 无 `source` 字段 ⇒ 按 `deterministic` 处理，旧报告零行为变化。

「显式上修」是**量级依赖**后果的唯一载体（2026-09-18 起）：产出侧算出量级超限时给
**那一条**打 `gate="confirm"`，其余同 rule_id 的条目照旧 `auto`（先例见下节 trigram 两档）。

| 后果档 | 含义 | overall | quality_gate（enforce） |
|---|---|---|---|
| **block** | 提交物本身坏了 / 合规红线 / 评不出来（含来源为 `system_fault` 的技术故障） | `0` | 抛 ValueError 阻断 run，**不可覆盖** |
| **confirm** | 确定性、可复算的重复类算子命中**且量级落在实测尾带**；或 LLM 语义判定（作者无从辩驳，但「我认了」是合理回应） | **不变**（非结构性损坏，不靠分数表达） | 无有效 `gate_override` ⇒ 同样阻断；有 ⇒ 放行并留痕 |
| **auto** | warning / info / informational error | 保留七维平均部分分 | 只落库，不阻断 |

**为什么要第三档（P0-1 事故）**：2026-09-18 某章 9 段逐字重复（章内重复 20.3% /
trigram 重复 30.37%）照常提交，review 报 `errors: []`、quality `overall: 90`。
根因不是「重复不严重」——style/pacing/payoff 等 category 被 MVP 矩阵封顶 warning，
重复类问题在构造上永远进不了 blocking 白名单 ⇒ severity 三档之下后果只有「过」一档，
**没有任何一处有权限说「不许静默通过」**。对策不是调阈值，而是要求「看见并显式接受」。

`BLOCKING_RULES` 白名单（`packages/core/quality/issues.py`，6 条；**来源为 `system_fault`
的 issue 无需入表也恒 block**——技术故障不进这张表，因为它的到期不是「规则命中」而是
「判定不可用」）：

| rule_id | 入表理由 |
|---|---|
| `SCHEMA_VALIDATION_FAILED` | delta 不符合 schema：提交物结构损坏 |
| `RULE_CHAR_DEAD_ACTIVE` | 已死亡角色被写 location/goal/action：角色状态写坏 |
| `RULE_WORLD_HARD_RULE_CHANGED` | hard 世界规则被 remove / 改 statement：世界观写坏 |
| `RULE_Q6_OVERLAP_RATE` | 与参照书 13 字 shingle 重叠率 > 2%：抄袭红线 |
| `RULE_Q8_HUMAN_RATIO_LOW` | 人工占比红线；**默认 warning**（见 §4.5），仅 `NOVELOS_QUALITY_Q8_STRICT=1` 时产 error 并阻断 |
| `scoring_missing_subscore` | 子分缺失：无法给出有效评分（系统级） |

`CONFIRM_RULES` 白名单（`packages/core/quality/issues.py`，**1 条**）：

| rule_id | 入表理由 |
|---|---|
| `AI-BEAT-REPEAT` | 节拍 / 段落级逐字复现（`packages/core/quality/beat_repeat.py` 产出）。入表依据 = 实测分离：生成侧 307 处 / 1.17 处每千字、64/92 章达标；人类侧 2 处 / 0.05 处每千字、**0/19 章**达标——章级门（≥2 处且 >1.0/千字）在人类语料上零误报 |

**2026-09-18 撤出 `RULE_STYLE_REPETITION_TRIGRAM`（先验判断被推翻，留痕）**：
该规则曾因**一个**观测样本（事故章 30.37%）按阈值 0.08 入表。次日实测推翻：0.08 落在
**正常分布内部**——人类锚点书（榜一侯府弧 19 章）mean 0.0754 / max 0.0949（9/19 章超 0.08），
生成侧 92 章 p50 0.1333 / p90 0.1749 / max 0.2097（仅 2/92 章低于 0.08）。按 0.08 要求
签字 ⇒ 人写的稿子也要签字，门禁退化为橡皮图章（AGENTS.md「命中即报表把正常写法与真信号
混在一起」的形状）。

**替代方案：同一 rule_id 的两档 + 单条上修。** 静态 rule_id 表表达不了「同一条规则、
两种量级、两种后果」，故该规则改由产出侧按**实测分位**判定档位：

| 档 | 阈值（`scoring.py`） | 取法 | 后果 |
|---|---|---|---|
| warn | `STYLE_TRIGRAM_WARN_THRESHOLD = 0.16` | 生成侧 p85 = 0.1621 | 出 warning，`gate=auto`（无后果） |
| confirm | `STYLE_TRIGRAM_CONFIRM_THRESHOLD = 0.25` | 生成侧 max 0.2097 与事故 0.3037 的几何中点 | 该条打 `gate="confirm"` ⇒ 不许静默通过 |

**入表标准（严格）**：确定性、可复算、作者无从辩驳的**重复类**算子；且必须**自带分布无关的
强分离**（如 `AI-BEAT-REPEAT` 人类侧 0/19 章）。量级依赖分布的算子不得靠 rule_id 入表——
由产出侧按实测分位判定、只在异常量级给该条打 `gate="confirm"`（`issue_gate` 第 3 条路径），
先例即本节的 trigram 两档。明确**不收**任何
比值 / 占比类算子（对白占比、段落长度、可读性频率 …）——AGENTS.md 记录的 F-19 实证：
这类指标一旦成为硬指标，模型会为凑指标灌对白 / 拆短句，越改越坏。同时**不把任何既有
category 升 error**：gate 与 severity 正交，正是为了不靠改 severity 来造后果。

**放行契约（唯一出路）**：`ctx["gate_override"] = {"rule_ids": [...], "reason": "..."}`
（API：`StartWorkflowRequest.gate_override`，仅 chapter-commit 的 quality_gate 节点读取）。
`rule_ids` 必须**覆盖本次命中的全部** confirm rule id，`reason` 非空。缺失 / 部分覆盖 /
reason 为空 ⇒ 阻断，且 `runs.error` 与 `plan_json.revision_note` 同时给出
**规则清单 + 证据摘录**（调用方不可能在不知道自己在批准什么的情况下批准）。
放行后声明写进 `quality_reports._meta.gate_accepted_override` 与 run checkpoint（留痕）。
落点复用既有阻断路径（`plan_json.revision_note` + `gate_blocked`，其中
`gate_blocked.gate` 标 `confirm` 或 `block` 供前端区分「坏了」与「要你点头」）。

**Q8 裁决（3.3）**：见 §4.5。

### 4.4 severity / 后果矩阵变更流程（V3.9 批次 3.5 + 2026-09-18 P0-1，必读）

矩阵 / 规则级覆盖 / 阻断白名单 / 确认白名单 / **来源轴口径**是**评分口径的一部分**，任一变更必须：

1. 改 `packages/core/quality/issues.py`（`MVP_SEVERITY_MATRIX` / `MVP_RULE_OVERRIDES` /
   `BLOCKING_RULES` / `CONFIRM_RULES` / `SOURCE_KINDS` / `resolve_issue_source`；后果档解析在
   `issue_gate`）；
2. 同步本 README §4（本表 + 白名单表 + §4.3 的 source 段）与 `docs/evaluation/quality-scoring-v0.md`
   §2.1 / §2.2 / §4.9（`payoff.py` docstring 若描述 severity 也一并改）——**三处必须同口径**；
3. `aggregate.formula_hash()` 会自动变（输入含 `_FORMULA_TEXT` 公式文本 + `severity_config_fingerprint()`：
   矩阵 + 规则覆盖 + 阻断白名单 + 确认白名单），历史报告 `_meta.scoring_formula_hash` 可区分新旧口径；
   不要手写 hash。**改公式文本本身（如 2026-11-25 来源轴）同样会让 hash 变**——口径变了就要留痕，
   不要为了「保持 hash 不变」把新轴藏进实现；
4. 跑 `python -m pytest tests/unit/quality -q`（`test_severity_matrix.py` / `test_aggregate.py`
   对矩阵内容、白名单、hash 敏感度做了快照与突变验证；P0-1 的后果档另有
   `test_issue_gate.py` + `test_gate_blocking.py`，端到端在 `tests/api/test_gate_confirm_e2e.py`）。

**同规则的产出侧档位（如 §4.3 的 trigram 两档）算不算口径变更？** 算。它虽然不进
`severity_config_fingerprint()`（该指纹只覆盖 `issues.py` 的四张表，不含 `scoring.py` 的阈值——
与 `STYLE_SENTENCE_LEN_RANGE` 等既有阈值同待遇），但后果矩阵变了，故 §4.3 / §3.4 / 本 README §5.2 / §7
四处数字必须同批更新，并跑 `tests/unit/quality/test_trigram_tiers.py`（四带判别 + 阈值不变式）。

### 4.5 Q8 口径裁决（V3.9 批次 3.3，留痕）

**现象（改造前）**：`compute_char_stats` 只认 `created_by` 的 `agent:*` 前缀与 `human`，
其余忽略；生产 `chapter_write/pipeline.py` 写 draft 时硬编码 `created_by='writer:v1'`
⇒ Q8 统计不到 AI 侧字符，恒 `RULE_Q8_NO_DATA`（或只统计到人工侧，占比虚高）。

**证据**：生产代码只有两处写 drafts——`chapter_write/pipeline.py`（`writer:v1`）与
`domain/chapter/service.py`（`human`）；`data/novelos.db` 实测 44 行 draft：
`writer:v1` ×36、`human` ×8。旧口径下这 36 行全部被丢弃。

**统计修正（V3.9 3.3）**：`classify_created_by` 三态——
`agent:*` → ai（显式）；`human` → human；`writer:` / `polisher:` / `scene_planner:` /
`condense:` / `observer:` 前缀 → ai（**按 prompt_version 推断为 AI**，报告写
`RULE_Q8_STATS_NOTE` info 留痕）；其余 → unknown（不计入任何桶，同样留痕）。
纯未知格式且无其它字符 ⇒ 仍 `RULE_Q8_NO_DATA`。

**裁决**：< 30% 红线时 **默认 warning**（不再阻断）。理由：本工具就是 AI 写作工具，
生产章节是纯 AI 章（`human_ratio = 0`）——若维持 error，`NOVELOS_QUALITY_GATE=enforce`
默认模式下每一章都会被 Q8 拦死，门禁形同不可用；校正统计后 Q8 的正确语义是
「合规提示 + 自证导出」，阻断只应由作者显式开启。作者可设
`NOVELOS_QUALITY_Q8_STRICT=1` 升级回 error（该规则在白名单内，届时恢复阻断）。
矩阵一侧对应 `MVP_RULE_OVERRIDES["RULE_Q8_HUMAN_RATIO_LOW"] = "warning"`。

**口径 note 落点**：`QualityReport.issues` 中的 `RULE_Q8_STATS_NOTE`（info）+ CSV 导出
（§12，数字与 guardrail 同函数同口径）。

---

## 5. Guardrail 8 条与子分 6 维的实现要点

### 5.1 Guardrail 实现要点

| Guardrail | 关键判定 | severity |
|---|---|---|
| `schema_validity(delta)` | 复用 `packages.core.story_state.validator.validate_delta`；首条错误⇒error。 | error |
| `character_contradiction(snapshot, delta)` | dead 角色被 set active 字段 ⇒ RULE_CHAR_DEAD_ACTIVE error；`before` 与 snapshot 不一致 ⇒ RULE_CHAR_BEFORE_MISMATCH warning。 | error + warning |
| `world_rule_contradiction(snapshot, delta)` | hard rule（`data_json.hard==true`）被 remove / 改 statement ⇒ RULE_WORLD_HARD_RULE_CHANGED error；soft ⇒ warning。 | error / warning |
| `timeline_consistency(snapshot, delta)` | `new_events.time.timeline_day < 0` ⇒ RULE_TIMELINE_NEGATIVE_DAY warning；`< max_snapshot_timeline_day` ⇒ RULE_TIMELINE_NON_MONOTONIC warning。 | warning |
| `knowledge_leakage(snapshot, delta)` | 仅对显式声明 `who_knows` 的 event/hook 做严格校验；新 knowledge 命中受限实体描述但角色不在 who_knows ⇒ RULE_KNOWLEDGE_LEAK warning。 | warning |
| `req_q6(draft, references, whitelist)` | 13 字滑动 shingle；任意公共 ⇒ RULE_Q6_NGRAM_OVERLAP warning；总重叠字符占比 > 2% ⇒ RULE_Q6_OVERLAP_RATE error；`reference_texts` 空 ⇒ info。 | warning + error + info |
| `req_q7(draft)` | 每千字 AI marker ≥ 5 ⇒ warning；段落首词"然而/但是"占比 > 20% ⇒ warning；句长总体标准差 < 3（≥1000 字）⇒ warning。 | warning |
| `req_q8(ai_chars, human_chars, note=None)` | ratio < 30% ⇒ RULE_Q8_HUMAN_RATIO_LOW（**默认 warning**；`NOVELOS_QUALITY_Q8_STRICT=1` 时 error）；30%–40% ⇒ warning；ratio 缺失 ⇒ info；`note` 非空 ⇒ info `RULE_Q8_STATS_NOTE`（口径留痕）。 | warning / error（显式 strict）/ info |

### 5.2 六子分 rule-based 实现要点

| 子分 | 关键算法 | 起点/下限 |
|---|---|---|
| plot | 100 起；key_beats 未命中 -5/条；`len(new_events) > key_beats + 2` ⇒ 每超额 -10；plan 缺 key_beats ⇒ 85 + info。 | 0 |
| character | 一致率 × 100；mismatch 与 `RULE_CHAR_BEFORE_MISMATCH` 共用判定（guardrail 已写 issue，子分不重复 push）。 | 0 |
| continuity | 100 起；按 `_CONTINUITY_DEDUCTIONS` 表扣分；同 rule_id 一章只扣一次；warning × 0.5 / error 全额；累计扣至 0 下限。 | 0 |
| style | 100 起；句均字长出 [12, 28] -10；trigram 重复率 > 0.16（warn 档）-15 + warning，> 0.25（confirm 档）另把该条上修 `gate="confirm"`（见 §4.3；两档都带「重复次数最高的 trigram」证据摘录）；AI markers 每千字 ≥ 5 -15（词表/密度与 ai_trace 共享，见 §5.5）；对话占比出 [0.15, 0.65] -5。 | 0 |
| pacing | 100 起；5 段对话密度极差 < 0.05 -20；末段无钩子 -15；段落 < 1 不扣分。MVP 代理实现。 | 0 |
| foreshadowing | **埋设/兑现双通道**（V3.9 批次 3.2）：`score = round(100 × (resolved + 0.9 × new) / (resolved + new))`；涉及 0 ⇒ 85 + info。 | 0 |

**foreshadowing 公式推导与取值表（V3.9 批次 3.2）**

改造前为纯兑现率 `resolved / (new + resolved) × 100`，只奖兑现不奖埋设：铺垫期章节
（只埋不兑）结构性得 0 分，甚至低于「完全不涉及钩子」的 85 中性分——多埋钩子反而低分，
属于倒挂。改造后两条通道都计入：

- 兑现（resolved）是价值事件，权重 **1.0**；
- 埋设（new）是贡献，权重 **w = 0.9**：由两条约束定值——(A) 只埋不兑必须 ≥ 中性分 85
  （否则倒挂，诱导无视伏笔）⇒ w ≥ 0.85；(B) 只兑不埋 = 100 且兑 > 埋（同数量下）⇒ w < 1.0；
- 长期不兑不做数值惩罚（H-2 / H-3 warning 负责标记），因此埋设权重贴近 1 但不等于 1。

| new（埋） | resolved（兑） | 旧口径 | 新口径 | 变化 |
|---|---|---|---|---|
| 0 | 0 | 85（中性） | 85（中性 + info） | 0 |
| 1 / 3 / 5 / 20 | 0 | **0** | **90** | +90（倒挂修复） |
| 0 | 1 / 3 | 100 | 100 | 0 |
| 1 | 1 | 50 | 95 | +45 |
| 3 | 1 | 25 | 92 | +67 |
| 1 | 3 | 75 | 98 | +23 |
| 3 | 3 | 50 | 95 | +45 |
| 20 | 10 | 33 | 93 | +60 |

### 5.3 爽感 H-1~H-5

| # | 判定 | severity |
|---|---|---|
| H-1 | 末 200 字无 HOOK_MARKERS ⇒ RULE_H1_NO_END_HOOK warning。 | warning |
| H-2 | 最近 3 章 payoff 全 0 且本章无 resolved/debt paid ⇒ RULE_H2_NO_CLIMAX_3CH warning。 | warning |
| H-3 | 连续 2 章 0 payoff ⇒ RULE_H3_FILLER_2CH warning；连续 ≥3 章 ⇒ RULE_H3_FILLER_3CH，severity 读 `MVP_SEVERITY_MATRIX["payoff"]`（V3.9.1 后 = **warning**，不阻断）。 | warning（矩阵封顶） |
| H-4 | 仅 `chapter_number ∈ {1,2,3}` 启用：前 300 字无 CONFLICT_MARKERS ⇒ warning；末段无钩子 ⇒ warning；`chapter_number == 3` 三章 payoff 全 0 ⇒ warning。 | warning |
| H-5 | 境界类实体（name 命中"境/期/阶/层/重天"任一）跨 statement 不一致 ⇒ RULE_H5_REALM_INCONSISTENT warning；越级碾压检测 MVP 不实现。 | warning |

### 5.4 AI 痕迹子分（ai_trace）

为对抗番茄等平台的低质 AI 文检测（章节连续性重复率、文风机械性），新增 ai_trace 维度；
分数越高越"像人写"，扣分制。三个子信号合成（详见 `packages/core/quality/ai_trace.py`）：

| 子信号 | 算法 | 扣分阶梯（ratio → 扣分） |
|---|---|---|
| 章内重复 `intra_chapter` | 13 字 shingle（复用 `compute_shingles`）；重复 shingle 占比 = `extras / total` | <5% 0；5-15% 20；15-50% 50；≥50% 70 |
| 跨章重复 `cross_chapter` | 当前章节 shingle 集合 ∩ 最近 3 章 shingle 池 / 当前集合大小 | <10% 0；10-25% 20；25-45% 40；≥45% 60 |
| 套话命中 `cliche` | 共享中文 AI 高频套话表 `ai_flavor.AI_CLICHES`（~47 条，与 style 的转折/议论词同源），每千字命中数 → 阶梯扣分 | <0.5/千字 0；0.5-1.5 12；1.5-3.0 28；≥3.0 45（实现语义） |

合成公式（见 `ai_trace._FORMULA_TEXT`）：

```
ai_trace = round(100 - 0.40 * in_deduct - 0.35 * cross_deduct - 0.25 * cliche_deduct)
```

权重（`ai_trace.WEIGHTS`）：in 0.40 / cross 0.35 / cliche 0.25。校准基线（任务书）：

- 普通人工章节：≥ 80；
- 明显灌水（章内 + 跨章 + 套话三路同触发）：≤ 60。

overall 公式（`aggregate.compute_overall`）：七维平均。

```
overall = round((plot + character + continuity + style + pacing + foreshadowing + ai_trace) / 7)
```

**已知局限（ai_trace）**：

1. 套话表是默认中文（~47 条）；跨语言 / 细分题材（如玄幻特定套话）需扩展
   `ai_flavor.AI_CLICHE_DESCRIPTORS` / `AI_CLICHE_CONNECTIVES`（不要在本模块另起一份表）。
2. shingle 窗口固定 13 字（与 Q6 一致）；短句散文比例高时敏感度下降。
3. 跨章子信号在 `previous_drafts` 为空时降级满分（不阻断）；项目首章 / 单章节评测不扣分。
4. 不引入新第三方依赖；不读 LLM；纯确定性 rule-based。
5. 不产出 error 级 issue —— ai_trace 是 score 子分，不阻断提交（与 continuity / style / pacing 同档）。

### 5.5 AI 味信号分工（V3.9 批次 3.4「四算合一」）

「AI 味」此前有四条各自计算的通道，转折/议论类词（然而、但是、不仅…）在 style 与
ai_trace 各写一份，改一边忘另一边就漂移。现统一为 `packages/core/quality/ai_flavor.py`：

| 通道 | 职责 | 词表 / 工具 |
|---|---|---|
| `ai_patterns.scan_ai_patterns` | **权威信号源**：禁用词 / 三连句式 / 他她排比 / 章尾升华 / 标点滥用 / 解释腔 / 长段 / 对话占比 / 接词回声的模式级命中清单（chapter_review 的 basic_hints 消费，不进子分；可读性三条见 §5.6） | `AI_PATTERN_FORBIDDEN_WORDS` 等（定义在 `ai_patterns_sentence.py`，门面 `ai_patterns` 再导出） |
| `scoring.score_style` | **密度阈值**：`AI_FLAVOR_MARKERS` 每千字 ≥ 5 ⇒ -15 | 共享 `AI_FLAVOR_MARKERS` + `marker_hits_per_kchars` |
| `ai_trace.cliche_density` | **跨章重复 + 套话阶梯**：`AI_CLICHES` 每千字命中阶梯扣分；跨章用 13 字 shingle | 共享 `AI_CLICHES`（= descriptors + connectives）+ `marker_hits_per_kchars` |
| critic LLM `ai_flavor` 维度 | LLM 主观评分 | 本轮不接入评分（R9 留档，见 §6.1） |

行为约束：本次统一**只换来源不改阈值**——`tests/unit/quality/test_ai_flavor.py` 锁定了
5 个 fixture 的 style / ai_trace 旧值（`100/100`、`70/73`、`75/80`、`60/73`、`85/80`），
以及 `AI_CLICHES` 与改造前原文的多重集相等；词表任何增删都会让测试变红。

### 5.6 可读性算子（2026-09-17 新增；同日撤回其中一条的 error 档 + 补症状算子）

起因：`prj_bcb9d1930bd4` 全弧 48 章 / 122350 可见字 的读者反馈「可读性差」。
与文风锚点书榜一《快穿之人渣洗白手册》侯府弧（19 章 / 37806 可见字）对照，
两项指标**此前无任何算子看守**：

| 指标 | 榜一（人类基线） | 生成侧 | 算子 | 阈值 |
|---|---|---|---|---|
| 单段可见字 | >100 字 7 段（每章至多 1 段，最长 135）· >140 字 0 段 | >100 字 133 段 · >140 字 16 段（最长 212） | `AI-LONG-PARA` | >100 → warning（单章 ≥2 段）· >140 → error（单段即报） |
| 对话占比（成对“…”内可见字 ÷ 全章可见字） | 16.5% | 11.4% | `AI-DIALOGUE-LOW` | **<12% → warning（唯一档）**——<8% error 档 2026-09-17 撤回 |
| 相邻对白接词回声 | 1 对 / 1 章（19 章） | **23 对 / 18 章**（48 章；重叠系数可比性守卫生效后，无守卫时 34 对 / 24 章） | `AI-DIALOGUE-ECHO` | 复述型 ≥0.70 **或** 接词型 ≥0.66 且开口 ≥2 字 → warning（恒 warning） |

- 三条规则的**元数据与注册**在 `packages/core/quality/ai_patterns.py`（`AI_PATTERN_RULES`
  与 `scan_ai_patterns`，后者仍是唯一对外入口），**算子实现**按族拆到了子模块：
  长段 `count_long_paragraphs` 在 `ai_patterns_paragraph.py`、对话占比与相邻对白回声在
  `ai_patterns_dialogue.py`；severity 自带档位，`chapter_review._basic_checks_node`
  按 severity 自动分流 warnings/errors。
  （2026-10-13 订正：V4.0 把 `ai_patterns.py` 按 text/sentence/paragraph/dialogue 拆成
  5 个文件后，「三条规则都在 ai_patterns.py」已不再准确——门面是唯一公共面，但不再
  是实现所在地。段切分口径 `_split_paragraphs` 的唯一实现在 `ai_patterns_text.py`。）
- 段切分口径 `\n+`（外部锚点书一行一段；生产 draft 以空行分段，两口径在本仓语料上
  仅差 5 段 / 3061）；字数口径 `wordcount.visible_chars`；**可见字 <600 的片段不判
  长段/对话占比**（回声规则照 `_MIN_PROSE_CHARS_FOR_DENSITY` 先例取 200）。
- 「长段」逐章判定、「对话占比」以全弧为有效粒度（单章方差极大：榜一第 1 章 0.0%、
  第 19 章 40.6%）——人类侧看守与登记数字见
  `tests/unit/quality/test_readability_baseline.py`，复算入口
  `scripts/readability_audit.py`（只读）。

**2026-09-17 撤回对话占比的 error 档（留痕）**：该档（<8%）连同题材包/生成驱动里的
「对话占比 ≥20%」硬指标，把书改坏了——用户实测反馈「全是重复性的对话灌水，上一句
说了啥，下一句接着重复一遍」；实证为 ch3 为凑指标**编造对白并破人设**（主角主动交代
「七成发霉率」「三天后什么价」＝交出唯一底牌）、ch33 六句接龙零推进。对话占比是
**可优化指标而非质量判据**：逼模型凑数必然灌水，且人类锚点书 19 章里 8 章低于 12%
（首章 0.0%，人类写得出整章无对话）。故：

1. `AI-DIALOGUE-LOW` **只作提示不作闸门**——`_scan_dialogue_low` 已无任何返回 error
   的路径，`DEFAULT_DIALOGUE_LOW_ERROR_RATIO` 常量与 `dialogue_low_error_ratio`
   形参一并删除（判别：`tests/unit/quality/test_dialogue_low_warning_only.py`、
   `test_readability_baseline.py` 的「error 章数恒 0」断言、接线用例的降级断言）；
2. 把该副作用**留下的症状**做成算子 `AI-DIALOGUE-ECHO`（相邻对白接词回声）：复述型
   = 后句实义字 ≥70% 出现在前句；接词型 = 后句开口连续重合 ≥2 字且两侧重叠系数
   ≥0.66（0.66 而非 0.70 的实测依据：必命中样例「够七天。→ 七天之后呢？」为 2/3，
   人侧两阈值同为 0 对——见常量注释）。实义字 = 汉字与数字；单侧 <2 字不判；同一对
   只报一次；samples 取前 5 对（`前句→后句`）供人工过目；
3. 人类侧看守：`tests/unit/quality/test_dialogue_echo_baseline.py`（榜一全弧命中
   **≤1 对 / ≤1 章**、语料锚点 61 对相邻对白、低对话命中全为 warning、长段零命中）。

- **遗留**：① 回声阈值仍需更多人类语料复校（本次只有 19 章人侧 + 48 章生成侧）；
  ② 「对白是否有后果」无法正则化——回声算子只看字面重合，信息递增但用词撞车的正常
  对白会被计入（人侧那 1 对即此类），判定权在人工/LLM 评审；
  ③ 对话占比阈值仍需按更多人类语料复校，榜一逐章仍有 8/19 章低于 12%（动作戏章
  天然无对话），该噪声已登记为回归上限（≤10 章）。

### 5.7 检测器效果证据表与漂移看守（2026-10-19 新增）

§5.1~§5.6 里的每个数字（人类侧 vs 生成侧的命中数、每千字密度、精确率抽样）原本
**只以源码注释的形式存在**。注释没有机器校验 ⇒「改了阈值/词表但注释没改」会静默
发生——**声称还挂在，但已经不真了**。本节引入两张配套资产：

| 资产 | 路径 | 职责 |
|---|---|---|
| 证据表 | `packages/core/quality/detector_evidence.json` | 逐规则记录：严重度 / 人类侧数据 / 生成侧数据 / 语料与采集日期 / 阈值与定阈依据 / 已知误报 / 已知死规则 / 是否废弃。**人工维护**（表内 `generated_for` 字段写明了这一点） |
| 漂移看守 | `scripts/detector_evidence_check.py` | 把表里的**断言值**与**代码里的实际值**逐条比对，不一致就点名报错。**只读** |
| 召回脚手架 | `scripts/ai_pattern_recall.py` | 给定语料目录，按同一口径重算每条规则的命中数 / 每千字 / 阈值。**只读、不联网、不内置语料** |
| 合成代理语料 | `packages/core/quality/detector_evidence_corpus/` | 本批**原创**合成文本（`positive/` AI 腔 · `negative/` 自然句 · `time_markers/` 时间标记），用于验证脚手架口径自洽 |

**看守比对的四类量**（全部取自**代码里的真实值**，不是注释文本）：

1. **常量**——阈值、守卫下限、severity 升级门（`kind=value` / `dict_item`）；
2. **词表**——元素个数 **与** 内容 sha256 双查（只查个数会漏掉「换了一个词但个数不变」）；
3. **正则**——`re.Pattern.pattern` 的 sha256（算子过宽/过窄最常见的成因）；
4. **行为探针**——阈值**没有命名常量**的规则（`AI-TRIPLET-OPENING` / `AI-PRONOUN-PILE`
   的「3」是内联字面量）靠探针看守；探针成对（`expect_hit=true` 与 `false` 各一条），
   **双向**都成立才算探针活着。

外加两项全局：**规则集**（表里的 rule_id 集合必须与 `AI_PATTERN_RULES` 逐条相等）与
**severity**（必须与规则表登记的一致）。退出码：`0` 一致 / `1` 有漂移 / `2` 自身出错。

```bash
python scripts/detector_evidence_check.py            # 人读报告
python scripts/detector_evidence_check.py --json     # 机器可读
python scripts/ai_pattern_recall.py --corpus <目录> [--corpus <目录2> ...]
```

⚠️ **证据表不复制「定阈依据」的论证正文**，只存 `basis_ref`（权威出处指针）+
一句 `basis_summary`——复制论证正文等于制造第二份要同步的文本，那正是本表要治的病。
⚠️ **人侧/生成侧的数字无法由代码验证**（需语料复算），看守只核上面四类机器可判项；
数字本身的真伪靠表内 `recompute_entry` 指向的复算入口人工重算。
⚠️ **召回脚手架目前只能产出「合成代理」数字**：真实 AI 文本只能来自真实模型调用
（AGENTS §一 硬约束 2 禁止用 NovelOS 自身发起真实调用来验证软件行为），dev 库既有
书稿也不得作为验证语料（硬约束 1）⇒ 真实召回率**本批无法取得**。

**改任何检测器的阈值 / 词表 / 正则 / severity ⇒ 必须同时改证据表**，否则看守红。
判别：`tests/unit/quality/test_detector_evidence.py`（含正反一对与突变自检）、
`tests/unit/quality/test_ai_pattern_recall.py`。

---

## 6. MVP 收窄与 defer 清单（**显著声明**）

以下能力在 MVP 阶段**不实现**或**降级**；V1 / Sprint 7 接入时请按本清单回填：

1. **LLM judge 全部 deferred**（spec §3.1/§3.2/§3.4/§3.5/§3.6 的 LLM 0.6 权重部分）。
   现状：`_meta.llm_judge = "deferred"`；judge 四维分（pacing/style/logic/dialogue）由
   `scripts/m2_judge.py` + `QualityService.save_judge_score` 写入 `quality_reports.judge_json`
   作为**旁路探针**，不参与 `scores_json` / `overall` / `scoring_formula_hash`。
   **决策指针（V3.9 R9）**：judge 接入评分本轮不做——M2 双轨对比已证规则分与 judge 口径不一致，
   需先积累数据（`docs/evaluation/m2-verification.md`）；留档为 V4.x 候选。
   接入路径（届时）：替换 `scoring.score_*` 内的结果合并 LLM judge 分（双评取低），
   `_meta.llm_judge` 改 `"active"` 并补 `judge_model_versions`。
2. **REQ-Q6 embedding 双轨**（spec §4.6）未实现；仅 13 字滑动 shingle。
   接入路径：在 `req_q6` 内追加 embedding 相似度分支（阈值 0.85 / 0.92）。
3. **H-5 越级碾压检测**（spec §3.7）未实现；只实现境界名词一致性 warning。
   接入路径：在 `payoff._h5_realm_consistency` 中追加 `opponent_layer vs protagonist_layer` 比对。
4. **§3.5 pacing 真实张力曲线**（spec §3.5）未实现；MVP 代理为 5 段对话密度极差 + 末段钩子。
   接入路径：用 Scene 级 plan 张力等级做 Pearson 相关。
5. **§4.5 knowledge_leakage V1 升级 error**；MVP 仅 warning。
   接入路径：在 `guardrails.knowledge_leakage` 把检查后的 Issue severity 由 `warning` 改为 `error`，并同步更新 `MVP_SEVERITY_MATRIX["knowledge_leakage"]["mvp_max"]`（并按 §4.4 流程同步文档 + hash）。
6. **§4.2 timeline_consistency V1 升级 error**；MVP 仅 warning。同上路径。
7. **未建模字段一律 pass**（spec §3.3 / §4.5 收窄）：连续性规则严格按已建模字段生效，未建模字段不报告；Hook Ledger 未落地前 foreshadowing 数据源回退到 `plot_event`。
8. **ai_trace 套话表是中文默认**（~47 条）；跨语言 / 细分题材（如玄幻特定套话）需扩展
   `ai_flavor.AI_CLICHE_DESCRIPTORS` / `AI_CLICHE_CONNECTIVES`（V3.9 批次 3.4 起唯一属主在 `ai_flavor.py`）。
9. **ai_trace 跨章子信号取最近 3 章**（`PREVIOUS_CHAPTERS_LIMIT=3`）；项目首章（无历史）该子信号降级满分不阻断。
   接入路径：调整 `ai_trace.PREVIOUS_CHAPTERS_LIMIT`。
10. **critic LLM `ai_flavor` 维度不进评分**（V3.9 批次 3.4 决策）：规则侧信号已统一到
    `ai_flavor.py`；LLM 维度与规则分的对齐留待 R9（judge 接入评分）一起评估。

---

## 7. 阈值与公式（**建议值，待校准**）

所有数字均为"建议值待校准"，**未经首批 golden 章节评测前禁止用作产品口径**：

- §2.1 overall：七维平均（`plot + character + continuity + style + pacing + foreshadowing + ai_trace) / 7`）
- blocking：`issue_gate(issue) == "block"`（来源为 `system_fault`，或确定性规则的
  `severity=="error"` 且 `rule_id ∈ BLOCKING_RULES`）⇒ overall = 0；其余 error 为 informational（§4.3）
- confirm 命中：`rule_id ∈ CONFIRM_RULES` **或**该条被产出侧上修 `gate="confirm"` ⇒ overall **不变**
  （不归零），后果由 quality_gate 承担（§4.3）
- §3.4 trigram 重复率（2026-09-18 重定，两档）：warn 0.16（生成侧 p85）/ confirm 0.25
  （生成侧 max 0.2097 与事故 0.3037 的几何中点）；人类锚点书 max 0.0949 ⇒ 人稿零命中（§4.3）
- Q6：13 字 shingles / 2% 重叠率
- Q7：每千字 5 marker / 20% 段落首词 / 3.0 标准差 / 1000 字阈值
- Q8：30% 红线 / 40% 缓冲；< 红线默认 warning（`NOVELOS_QUALITY_Q8_STRICT=1` 升 error，§4.5）
- foreshadowing：`round(100 × (R + 0.9N) / (R + N))`，涉及 0 ⇒ 85（§5.2）
- ai_trace：见 §5.4；三子信号权重 0.40 / 0.35 / 0.25；shingle 窗口 13；跨章取最近 3 章
- §3.3 扣分表见 `scoring._CONTINUITY_DEDUCTIONS`
- §3.4/§3.5 风格与节奏常量集中在 `scoring.py` 模块顶

**维护约定**：阈值/权重变更后必须：

0. severity 矩阵 / 白名单 / 来源轴变更：按 §4.4 流程（三处文档 + hash + 回归测试）。
1. 同步更新 `aggregate.formula_text()`（`_FORMULA_TEXT`），`_meta.scoring_formula_hash` 自动重算。
2. 在 SPEC v0 → v1 的 PR 中显式列出 baseline 偏离（避免评分漂移被遗忘）。
3. `tests/unit/quality/test_aggregate.py` 中硬编码 `87` 等断言需要更新（先调测试，再调实现，最后跑 §6 Regression）。

---

## 8. 维护注意点

1. **不要直接 import `packages.core.db` / `packages.core.api`**：本包刻意与 DB、HTTP 解耦；
   集成在 Sprint 6 下半任务（Quality Engine ↔ Workflow 衔接）里进行。
2. **不要修改 `packages/core/story_state/validator.py`**：guardrails 的 schema_validity 复用了它。
   如需扩展校验，改后端 schema 文件 + 在 `validator.py` 加规则即可。
3. **Issue dataclass 已合并为唯一 pydantic 类**：`packages.core.quality.issues.Issue` 与 `models.Issue` 是同一类。
   不要在代码里出现 `dataclass`-based Issue 占位——会让 QualityReport 序列化报错。
4. **`_meta` 用 pydantic alias**：Python 端属性名是 `meta`；JSON / dump 时通过 `model_dump(by_alias=True)` 输出 `_meta`。
5. **issue 严重性 / 后果升级路径明确（V3.9 批次 3.1/3.5 + P0-1 更正）**：
   - **category 上限**改 `issues.MVP_SEVERITY_MATRIX`；**规则级偏离**改
     `issues.MVP_RULE_OVERRIDES`（如 Q8）；**阻断资格**改 `issues.BLOCKING_RULES`；
     **「不许静默通过」资格**改 `issues.CONFIRM_RULES`（P0-1）。
   - 具体规则产出处也可以直接决定 severity（如 `req_q8` 走 `q8_error_severity()` 读规则默认值 +
     `NOVELOS_QUALITY_Q8_STRICT` 开关；`payoff._payoff_severity()` 读矩阵）——**规则内不得写死 error**。
   - 阻断语义：`issue_gate(issue) == "block"` ⇒ overall=0 且 gate 阻断——即确定性规则的
     `severity=="error"` **且** `rule_id ∈ BLOCKING_RULES`，**或**来源为 `system_fault`（技术故障
     即使 severity=info 也 fail-closed）；`llm_semantic` 封顶 confirm、永不硬停（2026-11-25 S2）。
     其余 error 为 informational（只进 issues）。因此"改 matrix 不改引擎"的说法在 V3.9.1 前后都不对：
     矩阵/白名单既影响规则读值，也影响 `scoring_formula_hash`（见 §4.4 变更流程）。
   - **后果轴（P0-1）**：severity 只管「多严重」，`issue_gate()` 才是后果权威。要「必须显式接受」
     就把 rule_id 加进 `CONFIRM_RULES`（要求确定性可复算，见 §4.3 入表标准）——
     不要为了让重复类问题变严重去改 `MVP_SEVERITY_MATRIX`（那会顺带污染子分口径与分数线）。
   - 扩大 error 产出类别（如子分规则也产出 error）会改变阻断范围：若该 rule_id 不在白名单，
     只会保留部分分；若要阻断必须显式入表并走 §4.4 流程。
6. **本包零数据库迁移**：所有评估均为纯函数，State Delta 字段以 dict 形态传入。
7. **新加 rule_id 必须以 `RULE_` 开头**（除 SCHEMA_VALIDATION_FAILED / scoring_missing_subscore 等系统级）。

---

## 9. 测试

- 单元测试：`tests/unit/quality/` 覆盖 8 条 Guardrail / 5 项爽感 / 6 子分 / 聚合 / engine 端到端。
- 证据表与漂移看守：`test_detector_evidence.py`（表结构自洽 + 守卫视绿/红正反一对 +
  比较逻辑的突变自检）、`test_ai_pattern_recall.py`（召回脚手架跑通 / 输出自洽 /
  正负例区分度 / 只读）——详见 §5.7。
- Regression：Sprint 6 集成任务后须接入 `tests/evals/golden/`（spec §5）。
- 命名约定：以 `test_<feature>_<scenario>` 命名，与 `tests/unit/test_validator.py` 对齐。

---

## 10. 关联文档

- 权威规范：`docs/evaluation/quality-scoring-v0.md`
- Knowledge Permission：`docs/state-model/knowledge-permission-v0.md`（已迁内容仓 NovelOS-Content:docs/state-model/knowledge-permission-v0.md）
- State Delta：`docs/state-model/state-delta-v0.md`（已迁内容仓 NovelOS-Content:docs/state-model/state-delta-v0.md） + `docs/state-model/schemas/state-delta.schema.json`
- Story State 复用入口：`packages/core/story_state/validator.py::validate_delta`
- ID 与时间戳：`packages/core/ids.py::new_id/now_iso`
- Sprint 6 集成任务（后续）：与 `packages/workflows/chapter_review/` 衔接，由 State Committer 调用。

---

## 11. 集成方式（Sprint 6 下半落地说明）

Quality Engine 在 Sprint 6 下半完成了从「纯函数核心」到「可观测 / 门禁 / 查询」的集成。
本节列出集成位置与调用入口，给后续维护者一个全局图景。

### 11.1 落库层：``packages.core.quality.service``

- 持久化由 :mod:`packages.core.quality.service` 提供：
  - :class:`QualityService.save_report` —— 把 :class:`QualityReport` 落 ``quality_reports``（含
    七子分 + ``_meta`` + ``Issue[]``）。
  - :class:`QualityService.latest_report` / :class:`QualityService.list_reports` —— 按 chapter /
    project 查询；按 ``created_at`` 降序。
  - :func:`compute_char_stats` —— REQ-Q8 字符数统计（按 ``drafts.version`` 升序、首个版本
    ``len(content)``、后续 ``difflib.SequenceMatcher`` 算 ``replace+insert`` 增量）；
    V3.9 批次 3.3 起 ``created_by`` 三态分类（``agent:*`` 显式 AI / ``human`` / 生产
    ``writer:v1`` 等按 prompt_version 推断为 AI），明细与口径 note 见
    :func:`compute_char_stats_detail`。
  - :func:`build_quality_context` —— 现场组装 :class:`QualityContext`（pipeline 与 API 共用；
    自动拉取最近 3 章正文填充 ``previous_drafts`` 供 ai_trace 跨章子信号使用）。
  - :func:`load_reference_texts` / :func:`compute_payoff_history` —— 组装 helper。

### 11.2 数据库迁移

``database/migrations/0003_quality_reports.sql``（_Sprint 6 下半_）：
- 表 ``quality_reports``（``report_id`` 主键 + ``scores_json`` + ``issues_json``）
- 索引 ``idx_quality_reports_chapter (chapter_id, created_at)``

### 11.3 门禁位置：chapter_commit 业务流程 pipeline 模块

节点列表新增 ``quality_gate``（位于 ``inject_validate`` 之后、``high_risk_approval`` 之前）：

- 现场调 :func:`packages.core.quality.service.build_quality_context`；
- 跑 :class:`QualityEngine.evaluate`；
- 落库到 ``quality_reports``（独立事务，与 :meth:`StoryStateService.commit_delta`
  的事务互不污染）；
- ``NOVELOS_QUALITY_GATE`` = ``"enforce"``（**默认**）时：
  - 任一 **blocking** error（``issues.is_blocking_issue``，见 §4.3）⇒ 抛
    ``ValueError('quality gate blocked: [...]')`` 让 run FAILED、chapter 保持 REVIEWED；
  - 任一 **confirm** 命中（``issues.issue_gate == "confirm"``，见 §4.3）且无有效
    ``ctx["gate_override"]``（``/api/.../commit`` 请求体同名字段）⇒ 同样阻断，
    错误信息含 ``gate=confirm`` + rule_id 清单 + 证据摘录；有有效声明 ⇒ 放行并写
    ``plan_json`` 无标记 + ``quality_reports._meta.gate_accepted_override``（P0-1）；
  - informational error（severity=error 但不在白名单）只落库不阻断（与 ``compute_overall`` 同口径，
    V3.9 批次 3.1）。
- ``"report"`` 模式：error 仅落库不阻断，方便评审 / REQ-Q8 等 MVP 阻断观察。
- 模式优先级：``ctx["quality_gate_mode"]``（``/api/.../commit`` 请求体字段）→
  ``NOVELOS_QUALITY_GATE`` 环境变量 → 默认 ``"enforce"``。
- 节点返回 ``quality_error_count``（全部 error）、``quality_blocking_count``（白名单内）、
  ``quality_gate_summary``（block/confirm 摘要）与 ``quality_gate_accepted_override``（放行留痕）。

### 11.4 报告查询 API：``packages.core.api.routers.quality``

- ``GET /api/chapters/{chapter_id}/quality`` —— 最新一份；404 表示尚无 report。
- ``GET /api/projects/{project_id}/quality`` —— 项目全部（created_at DESC）。
- ``POST /api/chapters/{chapter_id}/quality/evaluate`` —— 现场组装 ctx + 评估 + 落库；201。
- ``GET /api/projects/{project_id}/quality/q8-export`` —— 全章节「人工加工占比」CSV
  导出（PRD §125 合规自证）。详见 §12。
- 该 router 由 ``discover_routers()`` 自动发现（模块顶层 ``router`` 变量即可被挂载到 ``/api``）。

### 11.5 前端入口

- ``apps/web/src/api/endpoints.ts``：``qualityApi.{latest, evaluate, listByProject}``。
- ``apps/web/src/api/types.ts``：``QualityReport/Issue/Scores/Meta`` 类型（``Scores`` 含
  ``ai_trace`` 字段）。
- ``apps/web/src/components/QualityPanel.tsx``：章节详情页质量评估面板（数据流见
  ``apps/web/README.md`` 的「Sprint 6 下半 — 质量评估面板」节）；七子分条形渲染（含
  ``ai_trace`` 中文标签"AI 痕迹"）。
- ``apps/web/src/components/QualityPanel.test.tsx``：7 例覆盖 overall 着色阈值、七子分
  渲染（``quality-subscores.children.length === 7``）、ai_trace 标签与条形、issue
  分组（payoff 单列）、evaluate 按钮回调、空态。

### 11.6 测试覆盖（Sprint 6 下半增量 + ai_trace 增量 + V3.9 批次 3 增量）

- ``tests/api/test_quality.py`` —— 8 例：evaluate / latest 404 / list 降序 / list 404 /
  unknown chapter / chapter-commit enforce 阻断 / chapter-commit report 不阻断 / payload
  完整性（七子分 + _meta）。
- ``tests/unit/quality/test_ai_trace.py`` —— 15 例覆盖子信号 + 集成路径（高分 / 低分 /
  套话 / 无历史 / 报告含 ai_trace / 七维平均）。
- ``tests/unit/quality/test_severity_matrix.py``（V3.9 3.1）—— 阻断白名单快照、
  blocking/informational 判定、Q8 规则级默认值、矩阵一致性。
- ``tests/unit/quality/test_aggregate.py``（V3.9 3.1）—— blocking 归零 / informational
  保留部分分 / formula_hash 覆盖矩阵、白名单、规则覆盖（突变验证）。
- ``tests/unit/quality/test_gate_blocking.py``（V3.9 3.1）—— quality_gate 节点对
  informational error 不阻断、blocking error 阻断并落 ``gate_blocked``；
  P0-1 增量：confirm 无声明 / 部分覆盖 / reason 为空 ⇒ 阻断（消息含规则 id + 证据摘录），
  全量声明 + reason ⇒ 放行且声明在节点输出与报告 ``_meta`` 双留痕；block 仍优先。
- ``tests/unit/quality/test_issue_gate.py``（P0-1）—— ``issue_gate`` 解析顺序与不可降级性、
  ``CONFIRM_RULES`` 快照 + 占比类算子守卫（F-19）、confirm 不归零 overall 但进 ``GateSummary``、
  ``formula_hash`` 覆盖确认白名单。
- ``tests/api/test_gate_confirm_e2e.py``（P0-1）—— 真实 app + mock LLM 全链路：
  高重复散文提交 ⇒ enforce 阻断（``gate=confirm``）；带全量 ``gate_override`` 重新提交 ⇒
  不再因 confirm 被拦且声明写进 ``quality_reports._meta``。
- ``tests/unit/quality/test_trigram_tiers.py``（2026-09-18）—— trigram 两档阈值的判别测试：
  四带（人类 0.094 / 生成中位 0.138 / 生成上沿 0.163~0.200 / 事故 0.335）各自的后果，
  以及阈值不变式「人类上沿 < warn < 生成上沿 < confirm < 事故值」（拿出与数据矛盾的数字即红）。
- ``tests/unit/quality/test_q8_stats.py``（V3.9 3.3）—— ``writer:v1`` → AI 侧、口径 note、
  真实 DB 接线（build_quality_context + engine）、strict 开关。
- ``tests/unit/quality/test_ai_flavor.py``（V3.9 3.4）—— 词表单一来源、与改造前套话表逐条相等、
  style / ai_trace 5 个 fixture 分数不变。
- ``tests/unit/test_migrations.py`` —— 计数更新到 29（28 business + quality_reports）。
- ``tests/integration/test_health.py`` —— ``data["tables"]`` 从 28 升到 29。
- ``apps/web/src/components/QualityPanel.test.tsx`` —— 7 例覆盖前端面板行为。

---

## 12. Q8 自证导出 & 合规立场

### 12.1 端点

``GET /api/projects/{project_id}/quality/q8-export``

- **目的**：按 PRD §125「人工加工占比统计 + 可导出自证」要求，把每章的 AI / 人工字符
  数与「人工占比」一次性导出 CSV，供作者在番茄平台投稿时附作自证材料。
- **数据源**：按章节实时调 :func:`packages.core.quality.service.compute_char_stats`
  （与 ``guardrails.req_q8`` 用同一函数——保证「导出数字 ≡ 评估口径」）；``evaluated_at``
  字段取该章 ``quality_reports.created_at`` 最新一行；未跑过评估的章节 ``evaluated_at``
  为空串。
- **响应**：
  - ``Content-Type: text/csv; charset=utf-8``
  - ``Content-Disposition: attachment; filename="q8-report-<project_id>.csv"``
  - UTF-8 with BOM（Excel 直接打开中文不乱码）
  - 表头：`chapter_number, chapter_title, chapter_status, ai_chars, human_chars,
    human_ratio, evaluated_at`
  - 按 ``chapter_number`` 升序；``human_ratio`` 为百分比保留 1 位小数；``total=0`` 时
    输出 ``0.0``（与 ``req_q8`` 给出 ``RULE_Q8_NO_DATA`` info 对齐——作者仍能看清章节存在但
    还没贡献字数，不是 bug）。
- **注意（V3.9 3.3）**：导出数字与评估同为「AI 侧含按 prompt_version 推断的 ``writer:v1``」口径；
  导出 CSV 不带 note 列，口径说明以质量报告 ``RULE_Q8_STATS_NOTE`` 为准。
- **错误码**：project 不存在 → 404（与 ``GET /projects/{pid}/quality`` 一致）。

### 12.2 合规立场

NovelOS 是**本地单机写作工具**，既不是「向公众提供生成式人工智能服务」的网络服务提供者，
也不是「提供网络信息服务的内容传播平台」——按《人工智能生成合成内容标识办法》（2025-09-01
施行）的「显式 + 隐式」标识义务主体划分，两类义务**均不直接落在 NovelOS 自身**。

故本产品 V1 不在正文内嵌「AI 生成」水印/标识——而是把合规责任落到**两条更轻、边界更清晰的接口**：

1. **侧通道自证**：本端点导出 CSV，让作者一次性取得「每章人工占比 + 该章评估时间」的
   可审计记录，应对番茄等平台审核时的「是否使用 AI / 占比多少」询问。
2. **作者投稿时如实声明**：作者把章节投到平台时，须自行勾选/声明「是否使用 AI」以及
   相应占比——这是平台规则定义下的作者侧义务，不在本地工具能力范围内。

未来若 NovelOS 上线**托管 / SaaS 版本**，或与番茄等平台做更深度集成（如内嵌标识、单章
水印、平台级报告回传），需重新评估本立场并按当时监管口径追加能力。

### 12.3 references 路径防护

:func:`load_reference_texts` 在拼 ``<db 父目录>/references/<project_id>/*.txt`` 之前会
用 ``re.fullmatch(r"[A-Za-z0-9_\-]+", project_id)`` 校验：不匹配（含 ``..``/``/`` 等）
直接返回空列表，**不抛错**——保持「无参照目录」既有容错语义同时关闭路径穿越面
（安全审计 P2-2；当前调用链不可达但属公共函数防御缺口）。

---

## 13. 字数度量与字数带（V3.7）

新增模块 :mod:`packages.core.quality.wordcount` 提供正文字数权威口径与字数带计算，
供 writer payload 注入 / review 校验 / signing_check / arc metrics 等全仓共用，
避免口径漂移。

### 13.1 公开 API

- :func:`visible_chars(text) -> int` —— 去除所有空白字符后的字符数；
  ``text=None`` / 空串 → 0。与 :func:`packages.core.signing_check.checks._count_chars`
  同式（``len("".join(text.split()))``），全仓统一引用此处。
- :func:`word_band(target, *, low_ratio=0.85, high_ratio=1.15, floor=1200) -> (low, high)`
  —— 返回字数带（int, int）。低带受 :data:`_MIN_BAND_FLOOR` 保护（writer 纪律 Rule 15：
  计划低于 1200 字时以 1200 为下限）。``target<=0`` 返回 ``(floor, floor)``。
- :func:`classify_prose_length(prose, target, **kw) -> dict` —— 一字数三态分类；
  返回字段：``visible_chars`` / ``target`` / ``band_low`` / ``band_high`` /
  ``deviation_pct``（保留 1 位小数）/ ``status``（``under`` | ``in_band`` | ``over``）。

### 13.2 阈值常量

| 参数 | 默认 | 说明 |
|---|---|---|
| `_MIN_BAND_FLOOR` | 1200 | band 低带保护下限（writer 纪律 Rule 15） |
| `word_band(low_ratio, high_ratio)` | 0.15 / 0.30 | 带构造参数（wordcount.word_band）；V3.9 5.2 起 review 的 warning/error 判据不再用固定比例，改为「出带即 warning、带外偏离超过带边缘到 target 的距离即 error」——阈值与项目自定义带同源 |

`_WARNING_RATIO` / `_ERROR_RATIO` 仍是 band 构造默认值（wordcount.py），但 V3.9 5.2 起
review 的 warning/error 判据不再直接引用这两个比例——改为带边缘判据后与项目自定义带同源
（默认带下数值等价）。如需项目级覆盖，传 ``low_ratio`` / ``high_ratio`` / ``floor`` 即可。

### 13.3 集成位置

- writer payload：``packages.core.context_engine.builders.build_writer_input`` 在
  ``chapter`` 子对象末尾注入 ``word_band: {low, high}``；prompt Rule 15 已静态声明
  1200 下限，故 payload 不再带 floor。
- review 校验：``packages.workflows.chapter_review.pipeline._basic_checks_node`` 改用
  :func:`classify_prose_length`，warning 升级带 ``rule_id`` (``W-LEN-DEVIATION``)，
  超 ±30% 追加到 review_report 的 ``errors`` 字段（新建字段，供下游 _author_review
  / mark_reviewed 消费）。
- signing_check：``packages.core.signing_check.checks._count_chars`` 单行委托到
  :func:`visible_chars`，函数名保留。
- arc metrics：``packages.core.arc.service._load_latest_draft_chars_per_chapter``
  内部计数改为调用 :func:`visible_chars`。
- m1 观测：``scripts/m1_long_run.py`` 采集结构新增 ``word_status`` / ``deviation_pct``，
  展示同步加列。
