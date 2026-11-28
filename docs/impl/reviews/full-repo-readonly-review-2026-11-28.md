# 全仓代码只读审查报告（2026-11-28）

> 范围：`packages/`、`apps/web/src/`、`scripts/`；只读审查，**未改动任何源码**。
> 基线：HEAD `f50d810`（Wave 1~4 竞品对标批次）。
> 结论：全量 pytest **4836 passed / 1 skipped / 2 xfailed**（4:49），`ruff` 默认面干净，
> `tsc --noEmit` 零错。下列缺陷均**不在现有测试覆盖内**，其中前两条已用独立探针复现。

---

## 一、结论摘要

| # | 严重度 | 位置 | 一句话结论 |
|---|---|---|---|
| 1 | **高** | `core/story_state/time_point.py:179-193` | 「写第 1 章之前」的时点状态返回的是**项目当前最新状态**，而非初始态 |
| 2 | **高** | `workflows/chapter_review/quote_verify.py:111,176-207` | 引文模糊匹配在文末窗口被截断时抛 `IndexError`，整段 critic 评审降级为 failed |
| 3 | 中 | `core/context_engine/writer_input.py:274`、`builders_common/common.py:80` | 项目级文风配置（POV / 对白比 / 禁词）从不进 writer 装配，只有硬编码默认值 |
| 4 | 中 | `domain/chapter/forecast.py:108-118`、`agent_runtime/runner.py:153-176` | 每生成一次叙事预报就遗留一条**永久 RUNNING** 的 `workflow_runs` 行 |
| 5 | 中 | `domain/chapter/proposals.py:54-55,108` | 三向合并的 `base_degraded` 恒为 `False`（空串被切成 `[""]`，判空失效） |
| 6 | 中 | `domain/chapter/proposals.py:326-342` | `reject_proposal` 无状态守卫：已 `applied` 的提案可被改成 `rejected`，并覆盖 `applied_by/applied_at` 审计列 |
| 7 | 中 | `core/api/routers/forecast.py:62-72` | 预报生成未映射模型/解析异常 ⇒ 模型输出不合规或 Provider 故障时返回裸 500 |
| 8 | 中 | `core/content_sync/service.py:1088-1096` | 内容仓里 manifest 损坏时静默跳过 ⇒ 同一项目被新建**第二个书目录**（内容分叉） |
| 9 | 低 | `core/workflow_runtime/engine.py:786` | 节点返回非 dict 时 `ctx.update(output)` 抛错，run 永久停在 RUNNING |
| 10 | 低 | `core/context_engine/builders_common/common.py:170-193` | `token_budget_exceeded` 按**裁剪前**体积计算，enforce 模式下裁剪成功仍报超预算 |
| 11 | 低 | `workflows/chapter_review/pipeline.py:327-333` | `floor` 抬高带下限使 `edge_distance` 变负 ⇒ 目标字数 < 1200 的项目，所有欠字稿都被判 error 级 |
| 12 | 低 | `scripts/mutation_probe.py:352-361` | `finally` 里 `return 3` 会吞掉正在传播的异常并覆盖返回值 |
| 13 | 低 | `domain/chapter/forecast.py:234-277` | stale 判定与写入分两次连接（TOCTOU），并发 commit 可绕过 409 校验 |
| 14 | 低 | `apps/web/src/pages/chapter/ChapterProposalPanel.tsx:56-80` | 应用/驳回最后一条提案后列表变空，成功提示与错误提示一起被 `return null` 吞掉 |

---

## 二、详细发现

### 1（高）时点状态：`before` 第 1 章返回「当前最新状态」

**位置**：`packages/core/story_state/time_point.py:179-193`

```python
if not per_chapter:
    initial = build_initial_state(conn, project_id)   # ← 读领域表 MAX(state_version)
    initial["state_version"] = 0
```

`mode="before"` 取 `chapter_number < 1` 的提交 ⇒ 对第 1 章恒为空，于是走这个分支。而
`build_initial_state` 的 docstring 自己写着「从领域表组装」，读到的是**最新**领域态。
`_baseline_state`（同文件 109-116）还专门警告过：「不能拿 `build_initial_state` 当默认基线：
它按领域表 `MAX(state_version)` 组装，读到的是当前最新领域态（已含后章变化）」。

**实测复现**（临时库 + 合成角色，跑 `tests/unit/test_story_state_at._setup`）：

```
BEFORE commit: chars= {}
AFTER  commit: chars= {"location": "A"}   sv=0  basis=initial
```

即第 1 章提交后，`get_state_at_chapter(..., 1, mode="before")` 返回的「写前状态」里已经
带着第 1 章之后的变化；有 60 章时就是全书终局状态。

**影响链**：`core/context_engine/assembly_time_point.py:41-43` 的判据是
`target <= latest_committed_chapter_no`，重产第 1 章必然命中 → `writer_input.py:236-247`
用这份状态生成 `character_state_excerpts` → writer 拿着**后章角色状态**写第 1 章
（剧透 + 人设/关系错位），且 `story_state_time_point.state_version=0` 让作者以为这是初始态。

**现有测试为何没抓住**：`tests/unit/test_story_state_at.py::test_state_before_first_chapter_is_initial`
只断言 `basis == "initial"` / `state_version == 0`，**没有断言正文内容**（标题里的
「is_initial」由标签自证）——正是「断言没打在真实值上」。

**修复建议**：`per_chapter` 为空但项目**已有有效提交**时，改用 `_baseline_state()`
（genesis 快照）；仅当项目从未物化过快照才回落 `build_initial_state`。
并把上述测试补成「提交第 1 章后 `before(1)` 的 characters 不含 ch1 的 delta」。

---

### 2（高）引文核验：模糊匹配窗口越界抛 `IndexError`

**位置**：`packages/workflows/chapter_review/quote_verify.py:106-111`、`176-207`

```python
start = idx_map[norm_start]
end = idx_map[norm_start + norm_len - 1] + 1   # ← 窗口在文末被截断时越界
```

L3 用 `best = norm_draft[s:s+len(norm_quote)]`，`s` 接近文末时窗口短于引文；若相似度
仍 ≥ 0.82（引文长度 20、末尾 17 字命中时 ratio=0.919）就会进入 `_span_from_normalized`，
而 `idx_map` 长度 = 正文长度 ⇒ `IndexError`。

**实测复现**：

```
quote = 20 字，draft = "前言前言" + quote 前 17 字
verify_quote(...) → IndexError: list index out of range
```

**影响**：调用点 `chapter_review/pipeline.py:808`（及 1026）的 `annotate_issue(...)` 在
`try/except Exception` 内，异常被吞成 `critic_status="failed"` ⇒ **一条近义引文就让整段
LLM 评审（全部 issues）消失**，只剩 `critic_error` 文本；不崩 run，也不告警到前端级别。

**修复建议**：`_span_from_normalized` 对 `end_index` 做 clamp（`min(idx, len-1)`），
或在 L3 里跳过 `start + len(norm_quote) > len(norm_draft)` 的候选；并补一条「引文落在文末」
的回归用例。

---

### 3（中）项目级 `style_constraints` 从不进 writer 装配

**位置**：`core/context_engine/writer_input.py:274`、`core/context_engine/builders_common/common.py:80`、
`workflows/chapter_plan/planner_input.py:196`

writer payload 恒为 `dict(_DEFAULT_STYLE_CONSTRAINTS)`（`pov=third_limited`、
`dialogue_ratio=0.4`、`forbidden_words=["仿佛","如同","本章目标","宛如"]`）。
`projects.style_constraints_id → style_constraints.config_json` 只有 **scene_planner**
（`planner_input.py:195-199`）读取；`build_writer_input` 没有该形参，chapter_write 链也不读。

而 writer 提示词明确承诺会遵守：`docs/agents/prompts/writer-v6.md:67,274`
（「`forbidden_words` 中的词不允许出现」）。⇒ 作者在项目里配的视角 / 对白比 / 禁词
**对正文生成完全无效**，且零告警（`数据源存在 ≠ 已进装配` 的同形状）。

同一批「S2 禁词单点」实际也只统一了默认值：

- writer：默认 4 词（不含项目题材包禁词；题材包词只落在 `style_constraints.genre_style.forbidden_words` 子键）；
- polisher：`load_forbidden_words_for_chapter`（默认 ∪ 题材包）；
- review：`chapter_review/pipeline.py:94` 的 `DEFAULT_FORBIDDEN_WORDS = ["仿佛","如同","本章目标"]`
  是**死常量**（全仓无引用），实际扫描走 `scan_ai_patterns`（`本章目标` 进硬套话、
  `仿佛/宛如` 只在弱词堆积 ≥3 次才报）。

⇒ 三个阶段仍能看到三份不同的禁词口径，与模块 docstring「全链唯一入口」不符。

**修复建议**：`build_writer_input` 接收并合并 `load_project_style_constraints()` 的
`config_json`（显式字段优先、缺省回落默认）；`build_scene_plan_input` 同样改为
「项目配置 ∪ 题材包 ∪ 默认」；review 侧删死常量并改用同一入口。

---

### 4（中）叙事预报遗留永久 RUNNING 的 `workflow_runs`

**位置**：`domain/chapter/forecast.py:108-118`（`_default_llm`）→
`core/agent_runtime/runner.py:153-176`（`create_adhoc_run` 固定插 `status='RUNNING'`）

`_default_llm` 建了 adhoc run 后只调 `run_agent`，**从不**把 run 收尾为 COMPLETED/FAILED，
也不写 `ended_at`。实测行形态：

```
{'status': 'RUNNING', 'ended_at': None, 'instance_id': None, 'chapter_id': None}
```

`chapter_id=NULL` 使其不触发 0017 活跃 run 唯一索引（不阻塞章节），但：

- 每次「生成预报」都新增一条永不结束的 run（库内单调累积）；
- `instance_id=NULL` ⇒ 启动自愈（`recovery.py` 只扫 `instance_id = 本进程`）**永远不会**回收；
- `/api/runs`、运行列表、任何「活跃 run」统计都会长期显示幽灵任务。

`agents.py:136` 的手工 agent 端点同源（成功/502 都留下 RUNNING 行）。

**修复建议**：`create_adhoc_run` 增加 `finish_run()` 收尾（或改为显式传入终态），
`_default_llm` 用 `try/finally` 落 COMPLETED/FAILED；并对存量 NULL-instance RUNNING 行加一次性清理脚本（只读审计先行）。

---

### 5（中）三向合并的 `base_degraded` 恒为 False

**位置**：`domain/chapter/proposals.py:54-55`、`108`

```python
def _paragraphs(text): return [p for p in (text or "").split("\n\n")]
...
"base_degraded": not base_p,
```

`"".split("\n\n") == [""]`（真值列表）⇒ 基稿为空（提案基于 v0、或 base 版本行已不存在）时
`base_degraded` 仍是 `False`，与 docstring「base 为空串…会在 base_degraded=True 时提示人工复核」相反。

**实测**：`merge_three_way("", "新稿第一段\n\n新稿第二段", "旧稿")`
→ `{'content': ..., 'conflicts': [...], 'base_degraded': False}`。

**影响**：API 把 `merge.base_degraded` 返给作者/前端作「合并不可靠」信号，值恒假 ⇒ 该信号失效；
且空串产生的空段落会进入 `"\n\n".join`，可能多出空行。

**修复建议**：`_paragraphs` 过滤空段（`if p.strip()`），或用 `base.strip() == ""` 判降级。

---

### 6（中）`reject_proposal` 无状态守卫

**位置**：`domain/chapter/proposals.py:326-342`

函数只校验存在性，然后无条件
`UPDATE ... SET status='rejected', applied_by=?, applied_at=?`。对比 `apply_proposal`（235 行）
有 `status != pending` 守卫，reject 没有 ⇒

- 已 `applied` 的提案可被驳回，状态从 `applied` 变成 `rejected`（已产生的新草稿版本仍在，
  审计链前后矛盾）；
- 驳回操作会写 `applied_by / applied_at`（语义上是「应用人/时间」），审计列被污染；
- `superseded` 的提案也能被改成 `rejected`。

**修复建议**：只允许 `pending → rejected`；驳回写独立列或复用 `applied_*` 时改名（迁移代价大时至少在 API 层拒绝非 pending）。

---

### 7（中）预报生成的异常未映射，裸 500

**位置**：`core/api/routers/forecast.py:62-72`

`generate_forecast` 会抛：`ValueError`（模型输出缺 `branches` / 非 JSON）、
`ProviderError` / `AgentOutputError`（`run_agent`）。路由只处理 `None → 404`。
对比 `agents.py:150-159` 已把 Provider/输出错误映射 502 ⇒ 同一类故障两套响应形态。
前端 `ChapterForecastPanel` 只能显示 `ApiError(500)` 原文。

**修复建议**：按 `agents.py` 同款映射（502 `provider_error` / `agent_output_invalid`，
解析失败 422 或 502）；`fail-closed` 但可控。

---

### 8（中）内容仓 manifest 损坏 ⇒ 同一项目新建第二个书目录

**位置**：`core/content_sync/service.py:1088-1096`

```python
try:
    existing = Manifest.from_dict(json.loads(mp.read_text(...)))
except Exception:
    continue          # ← 静默跳过该目录
if existing.project_id == project_id: slug = child.name
```

manifest 损坏（磁盘/半写/手工编辑）时，归属扫描直接跳过；随后 `unique_slug` 会在内容仓
**再建一个目录**给同一项目。`_write_manifest` 本身是原子写（`_write_json` 走 tmp+replace），
所以损坏多半来自外部，但一旦发生就是「书被分裂成两本」，且无日志、无提示。

**修复建议**：解析失败记 WARNING 并进入候选隔离（或在目录名 slug 与项目名匹配时仍认领）；
写 manifest 前的归属判定改为「解析失败 ⇒ 拒绝自动新建，报 conflict，交人工处理」。

---

### 9（低）节点返回非 dict ⇒ run 永久 RUNNING

**位置**：`core/workflow_runtime/engine.py:785-786`

`ctx.update(output)` 位于节点 `try/except` 之外。若某节点 `fn` 返回 `list`/`str`，
`dict.update` 抛 `ValueError`/`TypeError`，异常逃出 `_run_nodes`，只有
`_run_nodes_safe` 记日志 ⇒ run 停在 RUNNING（`ended_at` 空），直到进程重启/人工取消。

当前内置节点都返回 dict，属**潜在**缺陷（新增节点/插件式节点时会被踩）。

**修复建议**：`if not isinstance(output, Mapping): 视为节点失败`（与节点异常同路径收尾 FAILED），
或在 `_run_nodes_safe` 的兜底里补 `_finalize_run(FAILED)`。

---

### 10（低）`token_budget_exceeded` 与裁剪结果不一致

**位置**：`core/context_engine/builders_common/common.py:165-193`

`tokens` / `token_budget_exceeded` 在 `allocate_entries` **之前**算；`NOVELOS_CONTEXT_BUDGET_ENFORCE=1`
时随后删掉 dropped 顶层键并写 `estimate_tokens_enforced`，但 `meta["token_budget_exceeded"]`
仍是旧值 ⇒ 裁剪成功仍打「超预算」告警，preview 的 `within_budget` 也可能与 `budget_dropped`
自相矛盾（dropped 非空但 within_budget=True）。

**修复建议**：enforce 分支重算 `token_budget_exceeded`（用 `estimate_tokens_enforced`），
并把 `budget.within_budget` 改为裁剪后口径。

---

### 11（低）目标字数 < 1200 时所有欠字稿都被判 error

**位置**：`workflows/chapter_review/pipeline.py:325-333`

```python
edge_distance = target - band_low      # floor 抬高后可能为负
over_band = edge_deviation > edge_distance
```

`word_band` 有 `floor=1200` 保护；target=1000 时 `band_low=1200 > target`，
`edge_distance = -200`，任何 `word_count < 1200` 都 `over_band=True` ⇒ 报 error 级
`W-LEN-DEVIATION`（带「带边缘距 target -200 字」的费解文案）。errors 不阻断 run，
但 review UI 严重度失真。

**修复建议**：`edge_distance = max(0, ...)`，并在 `band_low > target` 时改用「带外绝对差」
或直接抑制该侧 error。

---

### 12（低）`scripts/mutation_probe.py` 的 `finally` 内 `return`

**位置**：`scripts/mutation_probe.py:352-361`

`finally: ... return 3` 会**吞掉**正在传播的异常并覆盖 `try` 的返回值（Python 语义）。
该脚本用于「复制→改→试→恢复」的探针流程，恢复阶段若已有异常，会被 `return 3` 静默改写，
排障时丢失原始堆栈。

**修复建议**：`finally` 只做恢复，返回值移到 `try` 之后；需要报告恢复失败时用标志位。

---

### 13（低）预报 stale 校验 TOCTOU

**位置**：`domain/chapter/forecast.py:234-247` → `248-277`

`get_forecast`（连接 A）算 `is_stale` 并抛 409；随后 `select_branch` 重新开连接 B 写入。
两步之间若有 commit 推进 `state_version`，409 判据已过期，但写入仍会成功 ⇒
`forced_stale=False` 的「非强制」选择实际发生在 stale 之后，留痕与实际不符。

**修复建议**：把 stale 判据与 UPDATE 放进同一连接/事务，`UPDATE ... WHERE base_state_version = (SELECT MAX(...))`；
或在写前重算一次并在 `is_stale` 时拒绝。

---

### 14（低）提案面板的成功/失败提示在列表清空后消失

**位置**：`apps/web/src/pages/chapter/ChapterProposalPanel.tsx:49-80`

`apply()` 成功 → `setMessage(...)` → `await load()` 后 `rows` 为空 → 第 80 行
`if (!loaded || rows.length === 0) return null` **先返回**，`message` 永远不渲染。
驳回最后一条同理；`load()` 失败也会把 `rows=[]` 并静默隐藏面板（作者看不到「加载失败」）。

**修复建议**：把「空列表 + message/error」也渲染（提示条独立于列表）；
`load` 的 catch 写入错误态而非空列表。

---

## 三、已核实无问题的方面（避免重复排查）

- 全量 pytest：4836 passed（含 0017 活跃 run 唯一索引、快通道 observer、门禁分层、缓存键族）；
- `ruff check packages scripts --select B,F,E9,PLE,PLW,ASYNC,SIM,RET`：仅风格类（B008 FastAPI 依赖、SIM 等），
  真实缺陷规则无未标注命中；
- 前端 `tsc --noEmit`：零错误；
- 迁移 0039/0040/0041 与代码侧读写列一致；rollback 删除 `commit_impacts` 已接线；
- 领域写路径 `bump_project_state_version` 覆盖 hooks/debts/plot/project；world/character 由
  `world_fp` / `chars_fp` 指纹维度覆盖（`cache.py` 有配套判别测试）。

## 四、局限

- 「找出所有 bug」在 18 万行 Python + 5 万行 TS 上不可能穷尽；本报告是**静态审查 + 定向探针**
  的结论，覆盖新批次（Wave 1~4）全部新增模块与高风险旧模块（engine / cache / gate / story_state / exporter / content_sync）。
- 未做的部分：未跑真实 LLM 链路（遵守「改软件禁真实调用」）；未做并发压测（TOCTOU 类结论为代码级推断）；
  未逐条复核 490+ 变异规格的腐化情况。
- 建议的下一步：按 #1/#2 先修（有复现、影响正文正确性），再处理 #3/#4（配置不生效 / 数据卫生）。
