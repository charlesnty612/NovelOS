# 全仓只读审查 · 可施工修复方案（2026-11-28）

> **依据**：[`docs/impl/reviews/full-repo-readonly-review-2026-11-28.md`](full-repo-readonly-review-2026-11-28.md)（基线 `HEAD f50d810`，pytest 4836 passed / 1 skipped / 2 xfailed）。
> **范围**：全量 14 项（F1~F14，对应报告 #1~#14），按风险与文件依赖切为 **Wave A / B / C** 三波独立可交付。
> **数据库**：**零迁移**（保持 `0001~0041`，45 张业务表 + `_migrations`）。
> **边界**：零真实 LLM 调用、零内容仓（`NovelOS-Content`）接触、零活库 `data/novelos.db` 业务数据改动；**本文件仅规划，未改源码**。

---

## 已对齐的用户裁决（施工期不得擅自推翻）

| 维度 | 裁决结论 |
|---|---|
| 范围与节奏 | 全量 14 项分 3 个独立可交付波次：**Wave A（#1/#2）→ Wave B（#3~#8）→ Wave C（#9~#14）**，每波独立验收、独立提交 |
| 施工方法论 | **双模兼容的六步工程闭环**（支持单会话顺序施工，也支持 `/teamwork` 或 subagent 并发派单） |
| #3 文风与禁词 | **订正报告前提、不新建表**，只闭环 S2 禁词单点（writer/planner 并入题材包禁词，删 `chapter_review/pipeline.py:94` 死常量，不动 `formula_hash`） |
| #4 adhoc run 收尾 | **只修代码**（`finish_adhoc_run` + `forecast.py`/`agents.py` 收尾），不写活库清理脚本、不碰 `data/novelos.db` |
| #6 `reject_proposal` | **零迁移方案**：原子 `pending → rejected`（非 pending 返 409），不再写入 `applied_by / applied_at` |
| #8 损坏 manifest | **精准 fail-closed**：健康目录匹配到本 `project_id` 则正常复用；未匹配且存在损坏 manifest 时拒绝新建目录并报错 |
| #11 短章字数判定 | **容差重锚**：`band_low >= target` 时下侧容差按 `max(1, round(band_low * (1 - low_ratio)))` 重算（默认 180 字），修正负数文案 |
| 落盘形态 | 单文件可施工总方案：`docs/impl/reviews/full-repo-fixplan-2026-11-28.md` |

---

## 一、施工方法论：双模兼容的六步工程闭环

### 1.1 五条核心不变量

1. **先验亲验优于信任报告**：任何审查报告的事实前提都必须对照源码、迁移 SQL 与既有测试亲验（本方案预研即捕获 #3、#4 两处前提偏差及 #10 的既有契约看守，见 §二）。
2. **断言打在机制与真实值上，禁止自证/恒真断言**：吸取 #1 教训（旧测试只断言 `basis == "initial"` 与 `state_version == 0` 却不断言角色状态正文）；禁止 `assert True`、同表达式自指、仅断言不抛异常或直接拷贝被测常量做期望值。
3. **撤修复必红（突变判别）**：每条核心修复必须能证明「将修复还原回缺陷形态 ⇒ 新增测试变红」，高风险/契约类条目落地为 `tests/mutation_specs/` 规格文件。
4. **fail-closed 与最小爆炸半径**：证据不可得 ≠ 合格/不存在（#8 精准 fail-closed、#6 原子状态守卫、#9 非 dict 收尾 FAILED）；严格遵守 YAGNI，不顺手重构无关代码，不放宽既有断言，不破坏存量突变规格锚点。
5. **全局红线纪律**：
   - 零真实 LLM 调用（一律 mock / fake callable / 临时库）；
   - 零内容仓接触、零活库 `data/novelos.db` 业务数据改动；
   - 后端命令一律使用 `.venv/Scripts/python.exe`；pytest 必须显式 `--basetemp=<仓外唯一子目录>`（Windows 下默认 temp 根目录可能触发 `PermissionError` 且 `conftest.py` 禁仓内路径）；
   - 单文件 ≤ 1500 行看守（`tests/unit/test_file_size_budget.py`）；
   - 突变实跑（`tests/mutation_specs/run_spec.py --all --changed`）期间**严禁**任何工作区并发写操作，且**严禁** `--jobs` 并发档。

### 1.2 六步闭环工作流

```text
Step 1 先验亲验 ──▶ Step 2 互斥切分 ──▶ Step 3 TDD 先红后绿
      │                                         │
      ▼                                         ▼
Step 6 串行终态闸门 ◀── Step 5 只读对抗审查 ◀── Step 4 机制断言与突变规格
```

1. **Step 1 · 先验亲验（Pre-flight Verification）**：动手前核对目标行号、调用方全集、`monkeypatch.setattr` 打点、既有 `tests/mutation_specs/` 锚点，以及目标文件当前行数余量（⚠️ `builders_common/common.py` 现 **1490 行**，距 1500 行硬限仅余 10 行）。
2. **Step 2 · 互斥切分与波次排期（Ownership & Wave Partitioning）**：同文件多缺陷必须串行或归同一工位（如 `forecast.py` 跨 #4/#13、`proposals.py` 跨 #5/#6、`chapter_review/pipeline.py` 跨 #3/#11）；跨互斥文件的任务可并发。
3. **Step 3 · TDD 先红后绿（Red → Green）**：先写判别用例并亲眼观测失败（留存失败输出摘要），再施加最小修复使其转绿。
4. **Step 4 · 机制断言与突变规格（Mutation Proof）**：每项执行撤修复必红验证；关键防御点补齐 `tests/mutation_specs/` 规格，并跑只读预检 `validate_specs.py` 与 `run_spec.py --all --precheck`。
5. **Step 5 · 只读对抗审查（Adversarial Read-Only Review）**：由独立角色（并发模式下由专职只读 Reviewer，单线模式下由专门自审阶段）从三镜头审查：
   - **行为等价与契约回归**：OpenAPI / 前端生成类型 / 既有测试是否被意外改写或放宽；
   - **边界遗漏与并发/异常路径**：连接泄漏、TOCTOU、缓存键失效、事务回滚；
   - **工程卫生**：1500 行预算、既有突变锚点完好、用例清单守恒、无残留文件。
6. **Step 6 · 串行终态闸门与留痕（Serial Gate & Traceability）**：由 Lead / 主会话串行执行：OpenAPI 漂移检查与 regen → lint → 前端 tsc/vitest/build → 树指纹(前) → 全量 pytest → 树指纹(后，逐位一致) → `smoke_e2e.py` + `check_state_sync.py` → 突变增量实跑 `--changed` → `check_test_inventory.py --update --reason` → 残留清点（`*.mutbak*` = 0、`MUTATION-` = 0）→ 追加 `CHANGELOG.md`（及必要时更新 `AGENTS.md`）→ 按波独立 commit。

### 1.3 双模执行指南

- **模式一 · 单会话顺序施工**：按 **Wave A → Wave B → Wave C** 逐波完整走完 Step 1~6，每波一次独立 commit；波间可随时暂停交付。
- **模式二 · `/teamwork` 或 Subagent 并发派单**：
  - 按 §六 派单矩阵将每波切分为文件完全互斥的 Worker 工位；
  - **Worker 禁令**：禁做 `git add/commit/checkout/reset` 等任何 git 写操作；禁跑全量 `pytest -n 20`；禁跑 `run_spec.py` 实跑（只能跑归属单测 + 只读 `validate_specs.py` / `--precheck`）；
  - 每波附设 **1 名专职只读 Reviewer** 对所有 Worker 改动做三镜头对抗审查；
  - 由 **Lead（主会话）** 串行执行 Step 6 终态闸门与提交。

---

## 二、源码亲验 · 审查报告事实订正（施工必读）

| # | 报告原述 | 源码亲验事实 | 施工约束 |
|---|---|---|---|
| **#3** | 「项目级 `style_constraints`（`projects.style_constraints_id → style_constraints.config_json`）只有 `scene_planner` 读，不进 `writer`」 | `database/migrations/`（0001~0041）**从未存在** `style_constraints` 表与 `projects.style_constraints_id` 列；[`test_db_error_scope_e4.py:240-265`](../../tests/unit/test_db_error_scope_e4.py#L240-L265) 及 `e4_plan_review.py` 已显式钉死 `load_project_style_constraints` 在真实迁移库走缺列降级返回 `_EXPECTED_DEFAULT_STYLE` | **不新建表/迁移，不动 `load_project_style_constraints` 返回值**；只闭环 S2 禁词单点（writer/planner 并入题材包禁词，删 `chapter_review/pipeline.py:94` 死常量） |
| **#4** | 「`instance_id=NULL` ⇒ 启动自愈（`recovery.py` 只扫 `instance_id = 本进程`）永远不会回收」 | [`recovery.py:151`](../../packages/core/workflow_runtime/recovery.py#L151) 实际 SQL 为 `scope_sql = "(instance_id = ? OR instance_id IS NULL)"`，重启时**会**扫描 NULL 行并标为 `FAILED (interrupted: service restart killed worker thread)` | 缺陷仍成立，真实危害为：**运行期间永久幽灵 RUNNING，重启后被误标为中断 FAILED 污染审计链**；只修代码收尾，不写活库清理脚本 |
| **#10** | 「`preview` 的 `within_budget` 也可能与 `budget_dropped` 自相矛盾」 | [`routers/workflows/models.py:346`](../../packages/core/api/routers/workflows/models.py#L346) 显式契约 `within_budget: total_tokens <= token_budget`，且 [`test_context_preview_api.py:128,236`](../../tests/integration/test_context_preview_api.py#L128) 明确断言 `body["within_budget"] == (body["total_tokens"] <= body["token_budget"])` | **不得破坏 `preview.py:588` 的既有顶层契约断言**；#10 精准修在 `builders_common/common.py::_attach_assembly_meta`（enforce 后重算 `token_budget_exceeded` 与 `meta["budget"]["within_budget"]`） |

---

## 三、全局文件所有权、冲突矩阵与防坑清单

### 3.1 多缺陷共享文件（必须串行或同工位）

| 文件 | 涉及条目 | 排期处理 |
|---|---|---|
| `packages/domain/chapter/forecast.py` | F4（Wave B `_default_llm`）+ F13（Wave C `select_branch`） | 跨波自然串行 |
| `packages/domain/chapter/proposals.py` | F5（Wave B `merge_three_way`）+ F6（Wave B `reject_proposal`） | Wave B 内归同一工位（Worker-B2） |
| `packages/workflows/chapter_review/pipeline.py` | F3（Wave B 删 L94 死常量）+ F11（Wave C L318-384 `edge_distance`） | 跨波自然串行 |
| `packages/core/api/routers/forecast.py` | F7（Wave B 异常映射 + `responses`） | 触发 OpenAPI 变更，Wave B 收尾必跑 regen |
| `packages/core/api/routers/proposals.py` | F6（Wave B 捕获 `ProposalConflictError → 409`） | Wave B 收尾跑 `export_openapi.py --check` |

### 3.2 文件体量红线（`tests/unit/test_file_size_budget.py`，硬限 1500 行）

以下为当前目标文件实测行数（`ReadAllLines` 口径，均未在 `_DEBT` 中）：

| 文件 | 当前行数 | 余量 | 注意事项 |
|---|---|---|---|
| `packages/core/context_engine/builders_common/common.py` | **1490** | **10 行** | ⚠️ **极度紧迫**：F10 净增必须 ≤ 8 行（建议 ≤ 4 行），否则 `test_file_size_budget.py` 直接变红 |
| `packages/core/workflow_runtime/engine.py` | 1370 | 130 行 | 安全，保持精简 |
| `packages/core/content_sync/service.py` | 1302 | 198 行 | 安全 |
| `packages/workflows/chapter_review/pipeline.py` | 1275 | 225 行 | 安全 |
| `packages/core/context_engine/writer_input.py` | 1169 | 331 行 | 安全 |
| 其余目标文件（`time_point.py` 257、`quote_verify.py` 258、`planner_input.py` 353、`forecast.py` 320、`runner.py` 639、`proposals.py` 356、`mutation_probe.py` 365、`ChapterProposalPanel.tsx` 126 等） | ≤ 639 | ≥ 861 行 | 充足 |

### 3.3 既有突变规格锚点禁触清单

改动前若打断以下精确文本锚点，会导致 `tests/mutation_specs/run_spec.py --all --precheck` 直接 `[ABORT]`：

- `packages/core/context_engine/writer_input.py`：`cache_key` 元组中 `volume_scope,` / `title_fp,` / `prev_draft_fp,` / `scene_fp…style_fp,` / `target_word_count…chars_fp,` / `world_fp…prompt_label,` 等行（被 `E1-1` / `SKILL-KEY-2` / `STYLE-KEY-1` / `TITLE-KEY-1` / `VOL-2` 锚定）——**F3 不改缓存键，绝勿碰这些行**。
- `packages/workflows/chapter_plan/planner_input.py`：`load_project_style_constraints` 及其 `is_missing_schema_error` 守卫（被 `e4_plan_review.py` 锚定）——**F3 只改 `collect_planner_context`，勿动 `load_project_style_constraints`**。
- `packages/core/context_engine/builders_common/common.py`：`if meta["token_budget_exceeded"]:` 原文（被 `g9_token_budget.py` L43/53/63 锚定）——**F10 必须原样保留该 `if` 行**。
- `scripts/mutation_probe.py`：`finally:` 内 `        target.write_bytes(original_bytes)\n        restored = sha256(target)\n` 两行原文（被 `l12_mutation_probe.py::MP-1` 锚定）——**F12 必须原样保留这两行缩进与文本**。
- `packages/core/workflow_runtime/engine.py`：被 `cb_cross_boundary.py`、`l27_engine_resume_serialize.py` 锚定的语句——F9 仅在 `_run_nodes` 与 `_run_nodes_safe` 最小插入，改后即跑 `--precheck` 验证。

---

## 四、分波施工细则（Wave A / B / C）

---

### Wave A · 高危正确性（F1~F2，影响正文与评审可用性）

#### F1（#1 · 高）：`get_state_at_chapter(..., 1, mode="before")` 返回当前最新状态

- **归属**：Wave A · Worker-A1
- **文件所有权**：
  - 源码：`packages/core/story_state/time_point.py`
  - 测试：`tests/unit/test_story_state_at.py`
  - 突变规格（新增）：`tests/mutation_specs/r1128_time_point.py`
- **根因与精确改法**：
  - 现状：`time_point.py:179-193` 在 `if not per_chapter:` 时直接调用 `build_initial_state(conn, project_id)`，后者按领域表 `MAX(state_version)` 组装，读取到的是最新领域态（已含 ch1 及后章变化）。
  - 改法：将 `L180` 改为复用同文件 `_baseline_state(conn, project_id)`（L109-132，读取项目最早快照 genesis v1；无快照时自动回落 `build_initial_state`）：
    ```python
    if not per_chapter:
        initial, _base_version = _baseline_state(conn, project_id)
        initial["state_version"] = 0
        return { ... }  # 其余字段与 basis="initial", state_version=0 保持不变
    ```
- **避坑与兼容边界**：
  - 对 `init_genesis` 之后新创建的角色（genesis 快照中无该角色条目），[`builders_common/excerpts.py:456`](../../packages/core/context_engine/builders_common/excerpts.py#L456) 在 `tp_entry is None` 时会走 DB 现值，无兼容性损失；
  - 保留 `state_version=0, basis="initial", replayed=False`，完全兼容 `StateAtChapterResponse` 与既有调用方。
- **TDD 判别用例**：
  1. 补强 `test_state_before_first_chapter_is_initial` 或新增 `test_state_before_first_chapter_excludes_ch1_delta`：先 `init_genesis`，提交 ch1（角色 `location="A"`）和 ch2（新增事件），再调 `get_state_at_chapter(db, pid, 1, mode="before")` ⇒ 断言返回 `state["characters"]` 中该角色 `current_state.get("location") != "A"`（且 `state["events"]` 不含 ch2 事件）；
  2. 端到端装配判别：经 `build_writer_input` 重产第 1 章时，payload 的 `character_state_excerpts` 不得出现 `"A"`；
  3. 反例（未 `init_genesis` 的空项目）：`before(1)` 仍正常回落 `build_initial_state` 并返回 `basis="initial"`。
- **突变验证点**：将 `_baseline_state(conn, project_id)` 改回 `(build_initial_state(conn, project_id), 0)` ⇒ 用例 1/2 必红。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/unit/test_story_state_at.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wa1
  ```

#### F2（#2 · 高）：引文模糊匹配文末窗口截断 `IndexError`

- **归属**：Wave A · Worker-A2
- **文件所有权**：
  - 源码：`packages/workflows/chapter_review/quote_verify.py`
  - 测试：`tests/unit/test_quote_verify.py`
  - 突变规格（新增）：`tests/mutation_specs/r1128_quote_verify.py`
- **根因与精确改法**：
  - 现状：`verify_quote` L3（L194-202）用 `window = norm_draft[start:start + len(norm_quote)]`，文末截断时 `len(window) < len(norm_quote)`；当相似度仍 ≥ 0.82 时将 `len(norm_quote)` 传入 `_span_from_normalized(idx_map, start, len(norm_quote))`，导致 `idx_map[norm_start + norm_len - 1]` 越界抛 `IndexError`。
  - 改法：
    1. L184 `best` 元组改为 `tuple[float, int, int] | None`（记录 `(ratio, start, len(window))`），L201-202 传 `win_len` 给 `_span_from_normalized(idx_map, start, win_len)`；
    2. `_span_from_normalized(idx_map, norm_start, norm_len)`（L106-112）增加防御 clamp：
       ```python
       if not idx_map or norm_len <= 0:
           raise ValueError("empty idx_map or non-positive norm_len")
       s = max(0, min(norm_start, len(idx_map) - 1))
       e = max(s, min(norm_start + norm_len - 1, len(idx_map) - 1))
       return idx_map[s], idx_map[e] + 1
       ```
- **避坑与兼容边界**：不简单跳过 `start + len(norm_quote) > len(norm_draft)` 的候选，因为文末轻微截断的真实引证仍应被模糊命中、避免误判为幻觉引证。
- **TDD 判别用例**：
  1. 复现用例：20 字 `quote`，`draft = "前言前言" + quote[:17]` ⇒ `verify_quote(draft, quote)` 不抛 `IndexError`，返回 `verified=True, match_mode="fuzzy"`，且 `matched_excerpt == draft[span[0]:span[1]]`；
  2. 调用链验证：通过 `annotate_issue({"quote": quote, ...}, draft)` 不抛异常并正确回填 `quote_verified=True`；
  3. 非截断 L1/L2/L3 现有回归全绿。
- **突变验证点**：撤掉 `len(window)` 传递与 `min(..., len(idx_map) - 1)` clamp（改回 `idx_map[norm_start + norm_len - 1]`）⇒ 用例 1 抛 `IndexError` 必红。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/unit/test_quote_verify.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wa2
  ```

---

### Wave B · 契约与数据卫生（F3~F8，4 个互斥并发工位）

#### F3（#3 · 中）：S2 禁词单点闭环（订正报告前提，不建表）

- **归属**：Wave B · Worker-B1
- **文件所有权**：
  - 源码：`packages/core/context_engine/writer_input.py`、`packages/workflows/chapter_plan/planner_input.py`、`packages/workflows/chapter_review/pipeline.py`（仅删 L94 死常量）
  - 测试（新增）：`tests/unit/test_s2_forbidden_words_unification.py`
  - 突变规格（新增）：`tests/mutation_specs/r1128_forbidden_words.py`
- **根因与精确改法**：
  1. `writer_input.py::_build_writer_input_uncached`（L274、L338-346 附近）：
     - 从已读取的 `genre_pack_inject`（零新增 DB 连接）提取题材包禁词：
       `pack_forbidden = ((genre_pack_inject or {}).get("style_constraints") or {}).get("forbidden_words") if isinstance(genre_pack_inject, dict) else None`
     - 用 `merge_forbidden_words(_DEFAULT_STYLE_CONSTRAINTS["forbidden_words"], pack_forbidden)` 写入 `payload["style_constraints"]["forbidden_words"]`（不修改全局 `_DEFAULT_STYLE_CONSTRAINTS`，且继续保留 `style_constraints["genre_style"]` 子键原样）；
     - **不改** `build_writer_input` 缓存键行（`genre_pack_ref` 已在键中，换包或改包版本自然 miss）。
  2. `planner_input.py::collect_planner_context`（L195-215）：
     - **不改 `load_project_style_constraints`**（守住 `test_db_error_scope_e4.py` 与 `e4_plan_review.py` 锚点）；
     - 获取 `style_constraints = dict(...)` 后，若 `chapter_id` 非空，调用 `load_forbidden_words_for_chapter(db_path, chapter_id)`，通过 `merge_forbidden_words(style_constraints.get("forbidden_words"), chapter_forbidden)` 更新 `style_constraints["forbidden_words"]`。因 `packages/workflows/chapter_write/scene_planner.py:141` 直接复用 `collect_planner_context`，此处单点同时覆盖 `director_planner` 与降级 `scene_planner`。
  3. `chapter_review/pipeline.py`：仅删除 L94 死常量 `DEFAULT_FORBIDDEN_WORDS = ["仿佛", "如同", "本章目标"]`（全仓无引用）；保留 `scan_ai_patterns` + `count_forbidden_word_hits` 既有分层扫描口径（不动 `formula_hash`）。
- **避坑与兼容边界**：严禁碰 `writer_input.py` 缓存键元组的锚点行；严禁修改 `load_project_style_constraints` 签名、异常处理与返回值。
- **TDD 判别用例**：
  1. 绑定含自定义禁词 `"命运的齿轮"` 题材包的项目：`build_writer_input`（full 与 paged 两模式）、`build_director_planner_input`、`collect_planner_context`、`load_forbidden_words_for_chapter` 四者顶层 `style_constraints.forbidden_words` 均包含 `DEFAULT_FORBIDDEN_WORDS ∪ {"命运的齿轮"}`；
  2. 缓存失效判别：修改题材包禁词使版本自增后，重调 `build_writer_input` 必须 miss 缓存并返回新禁词；
  3. 未绑定题材包时上述入口均等于 `list(DEFAULT_FORBIDDEN_WORDS)`；
  4. `not hasattr(chapter_review_pipeline, "DEFAULT_FORBIDDEN_WORDS")`。
- **突变验证点**：撤掉 `writer_input.py` 的 `merge_forbidden_words` 合并，或撤掉 `collect_planner_context` 的合并 ⇒ 用例 1 必红。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/unit/test_s2_forbidden_words_unification.py tests/unit/test_db_error_scope_e4.py tests/unit/test_context_genre_pack.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wb1
  ```

#### F4（#4 · 中）：`create_adhoc_run` 遗留永久 RUNNING 行

- **归属**：Wave B · Worker-B3（与 F7 同工位，因同属 `forecast` 调用链）
- **文件所有权**：
  - 源码：`packages/core/agent_runtime/runner.py`、`packages/core/agent_runtime/__init__.py`、`packages/domain/chapter/forecast.py`（仅 `_default_llm`）、`packages/core/api/routers/agents.py`
  - 测试（新增/扩展）：`tests/unit/test_adhoc_run_lifecycle.py`
  - 突变规格（新增）：`tests/mutation_specs/r1128_adhoc_run.py`
- **根因与精确改法**：
  1. `runner.py` 新增并导出 `finish_adhoc_run(db_path: Path | str, run_id: str, *, status: str = "COMPLETED", error: str | None = None) -> None`：校验 `status in ("COMPLETED", "FAILED")`，单连接执行 `UPDATE workflow_runs SET status = ?, error = ?, ended_at = ? WHERE run_id = ? AND status = 'RUNNING'` + `commit()`；同步导出至 `runner.__all__` 与 `agent_runtime/__init__.py`。保留 `create_adhoc_run` 原样。
  2. `forecast.py::_default_llm`（L108-118）用 `try / except BaseException as exc / else` 包裹 `run_agent(...)`：成功路径 `finish_adhoc_run(db_path, run_id, status="COMPLETED")`，异常路径 `finish_adhoc_run(db_path, run_id, status="FAILED", error=f"{type(exc).__name__}: {exc}")` 后原样 `raise`（`finish_adhoc_run` 自身若意外失败仅 `log.warning`，不掩盖业务异常）。
  3. `routers/agents.py::run_agent_endpoint`（L136-160）同款 `try / except BaseException as exc / else` 收尾：正常返回前落 `COMPLETED`；`PromptNotFoundError` / `ModelNotConfiguredError` / `ProviderError` / `AgentOutputError` 及未预期异常路径均先落 `FAILED` 再抛 `HTTPException` 或上抛。
  4. **不做活库清理脚本，不碰 `data/novelos.db`**。
- **TDD 判别用例**：
  1. mock `run_agent` 成功调用 `generate_forecast`（走 `_default_llm`）与 `POST /api/agents/{name}/run` ⇒ 查 `workflow_runs` 该 `run_id` 为 `status == "COMPLETED"` 且 `ended_at IS NOT NULL`，`status = 'RUNNING'` 总数为 0；
  2. mock `run_agent` 抛 `ProviderError` / `AgentOutputError` ⇒ 对应 `run_id` 为 `status == "FAILED"`、`ended_at IS NOT NULL`、`error` 非空；
  3. 回归 `tests/unit/test_cached_tokens_extraction.py` 与 `tests/unit/test_prompt_selfheal.py` 全绿。
- **突变验证点**：撤掉 `forecast.py` 或 `agents.py` 的 `finish_adhoc_run` 调用 ⇒ 用例 1 查到 `status == 'RUNNING'` 必红。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/unit/test_adhoc_run_lifecycle.py tests/unit/test_cached_tokens_extraction.py tests/unit/test_prompt_selfheal.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wb3a
  ```

#### F5（#5 · 中）：三向合并 `base_degraded` 恒为 `False`

- **归属**：Wave B · Worker-B2（与 F6 共用 `proposals.py`）
- **文件所有权**：
  - 源码：`packages/domain/chapter/proposals.py`（L54-56）
  - 测试：`tests/unit/test_draft_proposals.py`
  - 突变规格（新增）：`tests/mutation_specs/r1128_proposals.py`（与 F6 共用）
- **根因与精确改法**：
  - 现状：`_paragraphs` 对 `""` 返回 `[""]`，使 `not base_p` 恒为 `False`，同时在 `current=""` 时会在首行拼接多余 `"\n\n"`。
  - 改法：
    ```python
    def _paragraphs(text: str) -> list[str]:
        if not text or not text.strip():
            return []
        return text.split("\n\n")
    ```
  - 只对整体为空或纯空白的输入返回 `[]`，不粗暴过滤非空文本内部段落，保留既有段落索引对齐语义。
- **TDD 判别用例**：
  1. `merge_three_way("", "新稿一\n\n新稿二", "旧稿")` ⇒ `base_degraded is True` 且 `content` 不以 `"\n\n"` 开头；
  2. `merge_three_way("  \n", "新稿", "旧稿")` ⇒ `base_degraded is True`；
  3. `base` 非空时 `base_degraded is False`（反例）；
  4. `apply_proposal(..., merge_strategy="three_way")` 在 `base_draft_version=0`（无基线草稿）且作者手写 v1 后合并 ⇒ 返回 `merge["base_degraded"] is True`。
- **突变验证点**：将 `_paragraphs` 改回 `[p for p in (text or "").split("\n\n")]` ⇒ 用例 1 必红。

#### F6（#6 · 中）：`reject_proposal` 无状态守卫且污染 `applied_by / applied_at`（零迁移）

- **归属**：Wave B · Worker-B2（与 F5 同工位）
- **文件所有权**：
  - 源码：`packages/domain/chapter/proposals.py`（L326-343）、`packages/core/api/routers/proposals.py`（L143-173）
  - 测试：`tests/unit/test_draft_proposals.py`、`tests/api/test_proposals_api.py`
  - 突变规格：`tests/mutation_specs/r1128_proposals.py`
- **根因与精确改法**：
  1. `proposals.py::reject_proposal`：
     - 查询 `SELECT status FROM draft_proposals WHERE proposal_id = ?`，不存在抛 `ProposalNotFound(proposal_id)`；
     - 若 `row["status"] != STATUS_PENDING`，抛 `ProposalConflictError({"code": "proposal_not_pending", "proposal_id": proposal_id, "status": row["status"], "hint": "只能驳回 pending 状态的提案"})`；
     - 执行原子更新：`UPDATE draft_proposals SET status = 'rejected' WHERE proposal_id = ? AND status = 'pending'`（**不再写入 `applied_by / applied_at`**），若 `cur.rowcount == 0` 同样抛 `ProposalConflictError`；
     - 保留 `rejected_by: str = "user:local"` 形参兼容现有调用方，在 docstring 中注明零迁移下不写入 `applied_*` 审计列。
  2. `routers/proposals.py::reject_draft_proposal`：捕获 `ProposalConflictError` 并映射 `HTTPException(status_code=409, detail=exc.detail)`。
  3. 若 `tests/api/test_proposals_api.py` 中存在旧断言要求 reject 后 `applied_by` 非空，按本次「不污染 `applied_*`」裁决更新并在审查报告留痕。
- **TDD 判别用例**：
  1. 对已 `applied` 提案调 `reject_proposal` / `POST .../reject` ⇒ 抛 `ProposalConflictError` / 返回 `409`，DB 中 `status` 仍为 `applied`，且 `applied_by / applied_at / applied_draft_version` 逐字节不变；
  2. 对 `superseded` / `rejected` 提案调 reject ⇒ 同样 `409`；
  3. 对 `pending` 提案调 reject ⇒ 返回 `200`、`status == "rejected"` 且 `applied_by is None`、`applied_at is None`。
- **突变验证点**：撤掉 `WHERE ... AND status = 'pending'` 守卫或恢复写 `applied_by` ⇒ 用例 1/3 必红。
- **局部验证（Worker-B2 合并验证 F5+F6）**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/unit/test_draft_proposals.py tests/api/test_proposals_api.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wb2
  ```

#### F7（#7 · 中）：预报生成路由异常未映射（裸 500）

- **归属**：Wave B · Worker-B3（与 F4 同工位）
- **文件所有权**：
  - 源码：`packages/core/api/routers/forecast.py`（L57-73）
  - 测试：`tests/api/test_forecast_api.py`
  - 突变规格（新增）：`tests/mutation_specs/r1128_forecast_router.py`
  - 契约产物（Wave B 收尾由 Lead/主会话统一 regen）：`apps/web/openapi.json`、`apps/web/src/api/types.generated.ts`
- **根因与精确改法**：
  - 对齐 `packages/core/api/routers/agents.py:146-159` 口径，在 `create_forecast` 中包裹 `generate_forecast(...)`：
    - `PromptNotFoundError` → `404`（`detail=str(exc)`）
    - `ModelNotConfiguredError` → `422`（`detail=str(exc)`）
    - `ProviderError` → `502`（`detail={"error": "provider_error", "message": str(exc), "status_code": exc.status_code}`）
    - `AgentOutputError` → `502`（`detail={"error": "agent_output_invalid", "message": str(exc)}`）
    - `ValueError`（来自 `_parse_branches` 的非法 JSON / 缺 `branches`；`branch_count` 越界已由 Pydantic `Field(ge=2, le=5)` 拦成 422）→ `502`（`detail={"error": "agent_output_invalid", "message": str(exc)}`）
  - 在 `@router.post` 补 `responses={502: ...}` 文档声明（避免循环 import）。
- **TDD 判别用例**：在 `tests/api/test_forecast_api.py` 通过 monkeypatch 分别注入 `ProviderError`、`AgentOutputError`、`ValueError("forecast output is not valid JSON")`、`ModelNotConfiguredError`、`PromptNotFoundError` ⇒ 断言精准 HTTP 状态码（502 / 502 / 502 / 422 / 404）与 `detail["error"]`（不再出现 500）。
- **突变验证点**：撤掉 `ProviderError` / `ValueError` 捕获分支 ⇒ API 测试收到 500 必红。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/api/test_forecast_api.py tests/unit/test_forecast.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wb3b
  ```

#### F8（#8 · 中）：内容仓 `manifest.json` 损坏导致新建第二个书目录（精准 fail-closed）

- **归属**：Wave B · Worker-B4
- **文件所有权**：
  - 源码：`packages/core/content_sync/service.py`（L1068-1116 `_prepare_book_dir`）
  - 测试：`tests/unit/test_content_sync_service.py`（或新增 `tests/unit/test_content_sync_corrupt_manifest.py`）
  - 突变规格（新增）：`tests/mutation_specs/r1128_content_sync.py`
- **根因与精确改法**：
  - 在 `_prepare_book_dir` 遍历 `self.content_dir.iterdir()` 时收集 `corrupt_manifests: list[Path] = []`；
  - 读取/解析 `mp` 抛 `Exception` 时：记录 `log.warning("corrupt manifest skipped during ownership scan (%s): %s", mp, exc)` 并 `corrupt_manifests.append(mp)`；
  - 扫描结束后：
    1. 若在健康目录匹配到 `existing.project_id == project_id` ⇒ 正常复用该 `slug`（不被其他书损坏目录连坐）；
    2. 若 `slug is None` 且 `corrupt_manifests` 非空 ⇒ **拒绝自动新建目录**，抛 `ValueError`（含所有损坏 `manifest.json` 路径及「无法确认项目归属，请先修复或移走损坏的 manifest.json，避免同一项目被分叉成多个书目录」提示，自动对齐 `scripts/content_sync.py` 既有的 `ValueError → exit 1` 契约）；
    3. 若 `slug is None` 且 `corrupt_manifests` 为空 ⇒ 走原 `unique_slug(base_slug, self.content_dir)` 正常新建。
- **TDD 判别用例**：
  1. 项目 A 已同步到 `book-a`，将其 `manifest.json` 破坏为非法 JSON 后再 `push(A)` / `init_book(A)` ⇒ 抛 `ValueError` 且内容仓内**未新建** `book-a-2`（子目录集合不变）；
  2. 反例（防连坐）：内容仓同时存在健康目录 `book-a`（属项目 A）与损坏目录 `book-b`，对项目 A 执行 `push(A)` 必须成功复用 `book-a` 并记 WARNING 日志；
  3. 正常全健康目录下首次 `push(C)` 仍正常新建 `book-c`。
- **突变验证点**：撤掉 `if slug is None and corrupt_manifests: raise ValueError(...)` 改回静默跳过 ⇒ 用例 1 建出第二个目录必红。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/unit/test_content_sync_service.py tests/unit/test_content_sync_corrupt_manifest.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wb4
  ```

---

### Wave C · 稳健性与体验（F9~F14，6 项文件完全互斥）

#### F9（#9 · 低）：节点返回非 dict 导致 run 永久 RUNNING

- **归属**：Wave C · Worker-C1
- **文件所有权**：
  - 源码：`packages/core/workflow_runtime/engine.py`（L418-427、L778-787）
  - 测试（新增）：`tests/workflow/test_engine_non_dict_output.py`
  - 突变规格（新增）：`tests/mutation_specs/r1128_engine_output.py`
- **根因与精确改法**：
  1. 在 `_run_nodes` 中 `output = node.fn(ctx)` 之后（仍在 `try:` 块**内部**，紧接 `if output is None: output = {}`）：校验 `if not isinstance(output, Mapping): raise TypeError(f"node {node.node_id!r} returned {type(output).__name__}, expected Mapping or None")`（使用 `collections.abc.Mapping`），直接复用现有 `except BaseException` 的节点行 `FAILED` + `_finalize_run(FAILED)` 路径；
  2. 在 `_run_nodes_safe` 的 `except BaseException as exc:` 兜底中，若 `_fetch_run_status(self.db_path, run_id) == "RUNNING"`，尝试 `self._finalize_run(run_id, status="FAILED", ctx=ctx, current_node=None, error=f"background thread crashed: {type(exc).__name__}: {exc}")`（包 `try/except` 防二次异常）。
- **TDD 判别用例**：
  1. 节点返回 `["bad"]` / `"bad"` / `123` ⇒ 同步与异步执行后 run 均落 `FAILED`、`ended_at IS NOT NULL`、节点行 `status == "FAILED"`、`error` 含 `TypeError`；
  2. 返回 `None` 与正常 `dict` 行为零变化。
- **突变验证点**：撤掉 `isinstance(output, Mapping)` 校验 ⇒ 返回 `list` 时 run 停在 `RUNNING` 必红。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/workflow/test_engine_non_dict_output.py tests/workflow/test_engine_cancel.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wc1
  ```

#### F10（#10 · 低）：`token_budget_exceeded` 与 enforce 裁剪结果不一致

- **归属**：Wave C · Worker-C2
- **文件所有权**：
  - 源码：`packages/core/context_engine/builders_common/common.py`（L180-199，⚠️ **现 1490 行，净增必须 ≤ 8 行**）
  - 测试：`tests/unit/test_context_budget_entries.py`、`tests/unit/test_context_token_budget.py`
  - 突变规格（新增）：`tests/mutation_specs/r1128_token_budget_enforce.py`
- **根因与精确改法**：
  - 在 `_attach_assembly_meta` 的 `if allocation.dropped and enforcement_enabled():` 分支内，计算 `enforced_tokens = _estimate_tokens({k: v for k, v in payload.items() if k != "_assembly_meta"})` 后紧接着更新：
    ```python
    meta["estimate_tokens_enforced"] = enforced_tokens
    meta["token_budget_exceeded"] = enforced_tokens > _ASSEMBLY_TOKEN_BUDGET
    meta["budget"]["within_budget"] = enforced_tokens <= _ASSEMBLY_TOKEN_BUDGET
    ```
  - ⚠️ **双硬约束**：① **原样保留 `if meta["token_budget_exceeded"]:` 行**（被 `g9_token_budget.py` 锚定）；② **文件总行数 ≤ 1500**（净增仅 2 行，1490→1492 行）；③ **不动 `preview.py:588` 的 `within_budget`**。
- **TDD 判别用例**：
  1. `NOVELOS_CONTEXT_BUDGET_ENFORCE=1` 且裁剪后 `estimate_tokens_enforced <= 8000` ⇒ `meta["token_budget_exceeded"] is False`、`meta["budget"]["within_budget"] is True`、`meta["budget"]["enforced"] is True`、且不发 `_ASSEMBLY_BUDGET_WARN_TAG` WARNING 日志；
  2. `NOVELOS_CONTEXT_BUDGET_ENFORCE=1` 但裁剪后仍 `> 8000` ⇒ `meta["token_budget_exceeded"] is True` 且照常发 WARNING；
  3. 默认模式（enforce 关）下行为逐字不变。
- **突变验证点**：撤掉 `meta["token_budget_exceeded"] = enforced_tokens > _ASSEMBLY_TOKEN_BUDGET` ⇒ 用例 1 必红。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/unit/test_context_budget_entries.py tests/unit/test_context_token_budget.py tests/unit/test_file_size_budget.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wc2
  ```

#### F11（#11 · 低）：`target < 1200` 时 `edge_distance` 为负误报 error（容差重锚）

- **归属**：Wave C · Worker-C3
- **文件所有权**：
  - 源码：`packages/workflows/chapter_review/pipeline.py`（L318-334、L367-384）
  - 测试：`tests/unit/test_chapter_review_basic_checks.py`
  - 突变规格（新增）：`tests/mutation_specs/r1128_short_target_band.py`
- **根因与精确改法**：
  - 缓存 `band_cfg = resolve_band_config(word_band_overrides)` 并传入 `classify_prose_length(prose, target, **band_cfg)`。
  - 当 `word_count < band_low` 时：
    - 若 `band_low < target`（常规）：`edge_distance = target - band_low`，沿用原语义与文案；
    - 若 `band_low >= target`（被 `floor` 抬高，如 `target=1000, band_low=1200`）：`low_ratio = float(band_cfg.get("low_ratio", 0.85))`，`edge_distance = max(1, round(band_low * max(0.0, 1.0 - low_ratio)))`（默认 180），`over_band = edge_deviation > edge_distance`，且 error 文案改为正向描述（`below band_low {band_low} by {edge_deviation} 字 > 下限容差 {edge_distance} 字`），绝不出现负数。
  - 当 `word_count > band_high` 时：若 `band_high > target` 则 `edge_distance = band_high - target`，否则按 `max(1, round(band_high * max(0.0, float(band_cfg.get("high_ratio", 1.15)) - 1.0)))` 重锚。
- **TDD 判别用例**：
  1. `target=1000`（默认 `floor=1200, low_ratio=0.85` ⇒ 下限容差 180）：`word_count=1100` ⇒ 有 `W-LEN-DEVIATION` warning、**无** `error`；
  2. `target=1000, word_count=950`（低于 `band_low` 250 字 > 180）⇒ 有 `W-LEN-DEVIATION` `error`，且 `message` 不含负数字样（`"-200"` 不存在）；
  3. `target=2000` 常规场景完全不变。
- **突变验证点**：撤掉 `band_low >= target` 容差重锚改回 `edge_distance = target - band_low` ⇒ 用例 1 误报 error 必红。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/unit/test_chapter_review_basic_checks.py tests/unit/test_chapter_review_word_band_override.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wc3
  ```

#### F12（#12 · 低）：`scripts/mutation_probe.py` 的 `finally` 内 `return 3` 吞异常

- **归属**：Wave C · Worker-C4
- **文件所有权**：
  - 源码：`scripts/mutation_probe.py`（L320-362）
  - 测试：`tests/unit/test_mutation_probe.py`
- **根因与精确改法**：
  - `try:` 前初始化 `exit_code = 0`、`restore_ok = True`；`try` 内原本 `return 2` / `return 0 if ... else 1` 改为赋值 `exit_code = ...`；
  - `finally:` 中**原样保留** `        target.write_bytes(original_bytes)\n        restored = sha256(target)\n` 两行（**保 `l12_mutation_probe.py::MP-1` 锚点不断**），计算 `restore_ok = (restored == before)`，若 `not restore_ok` 仅打印 `[ABORT] ...`（**移除 `finally` 内的 `return 3`**）；
  - `try/finally` 之后执行：`if not restore_ok: return 3` 与 `return exit_code`。
- **TDD 判别用例**：
  1. 模拟 `run_tests` 抛 `RuntimeError("boom")` 且 `sha256` 还原校验失败 ⇒ `main()` 必须向外传播 `RuntimeError("boom")`；
  2. 模拟 `run_tests` 正常返回但还原校验失败 ⇒ `main()` 仍返回 `3`；
  3. 跑 `l12_mutation_probe` 确认 `MP-1/2/3` 全部 CAUGHT。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/unit/test_mutation_probe.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wc4
  ```

#### F13（#13 · 低）：预报 stale 校验 TOCTOU

- **归属**：Wave C · Worker-C5
- **文件所有权**：
  - 源码：`packages/domain/chapter/forecast.py`（L225-287 `select_branch`）
  - 测试：`tests/unit/test_forecast.py`
  - 突变规格（新增）：`tests/mutation_specs/r1128_forecast_toctou.py`
- **根因与精确改法**：
  - 移除 `select_branch` 头部对 `get_forecast(db_path, forecast_id)` 的跨连接预读；
  - 改为**单一连接 + `BEGIN IMMEDIATE` 事务**：在写锁事务内读取 `chapter_forecasts` 行（不存在或 `project_id` 不匹配则 `rollback` 并抛 `ForecastNotFound`）、计算 `current = _latest_state_version(conn, project_id)` 与 `is_stale = int(row["base_state_version"]) != current`（`is_stale and not force` 时 `rollback` 并抛 `StaleForecastError`）、校验 `branch_index`、读取并更新 `chapters.outline_json`（`forced_stale = bool(is_stale)`）、更新 `chapter_forecasts`，最后 `conn.commit()`；异常时 `conn.rollback()`。
- **TDD 判别用例**：
  1. 验证 `select_branch` 全程仅开 **1 次** DB 连接完成校验与写入；
  2. 构造「校验前刚推进 `story_states` 版本」场景 ⇒ `force=False` 必抛 `StaleForecastError` 且 `chapters.outline_json` 与 `chapter_forecasts.status` 均未被改写；
  3. `force=True` 时 `outline["forecast"]["forced_stale"]` 严格等于事务内实测 `is_stale`。
- **突变验证点**：拆回两次连接并在中间注入版本推进 ⇒ 错误写入且 `forced_stale=False` 必红。
- **局部验证**：
  ```bash
  .venv/Scripts/python.exe -m pytest tests/unit/test_forecast.py tests/api/test_forecast_api.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wc5
  ```

#### F14（#14 · 低）：`ChapterProposalPanel` 列表清空后吞掉成功/失败提示

- **归属**：Wave C · Worker-C6
- **文件所有权**：
  - 源码：`apps/web/src/pages/chapter/ChapterProposalPanel.tsx`（L35-86）
  - 测试：`apps/web/src/pages/chapter/ChapterProposalPanel.test.tsx`
- **根因与精确改法**：
  1. `load()` 的 `catch (e)`：设置 `setRows([])` 并写入 `setError(\`加载提案失败：${(e as Error).message || '未知错误'}\`)`；注意 `apply/reject` 成功后调用 `await load()` 时，若 `load()` 成功不应清空刚设的 `message`（只在发生加载错误时设置 `error`）。
  2. 渲染守卫 L80 改为：`if (!loaded) return null;` + `if (rows.length === 0 && !message && !error) return null;`；当 `rows.length === 0` 但存在 `message` 或 `error` 时，仍渲染容器与 `proposal-message` / `proposal-error`（仅在 `rows.length > 0` 时渲染「待处理修改提案（N）」列表）。
- **TDD 判别用例（Vitest + RTL）**：
  1. 仅 1 条 pending 提案，点击「应用（三向合并）」后 mock `list` 返回 `[]` ⇒ `data-testid="proposal-message"` 仍可见；
  2. 仅 1 条 pending 提案，点击「驳回」后 mock `list` 返回 `[]` ⇒ `data-testid="proposal-message"` 仍可见；
  3. 初始 `list` 抛错 ⇒ `data-testid="proposal-error"` 渲染「加载提案失败」；
  4. 初始 `list` 返回 `[]` 且无 message/error ⇒ 返回 `null`。
- **局部验证**：
  ```bash
  cd apps/web && npx vitest run src/pages/chapter/ChapterProposalPanel.test.tsx
  ```

---

## 五、波次验收与终态串行闸门

### 5.1 每波独立门禁（Wave A / B / C 各自执行）

```bash
# 1) 本波关联单测/API 测全绿（见各条目命令）
# 2) 文件体量预算 & 突变只读预检
.venv/Scripts/python.exe -m pytest tests/unit/test_file_size_budget.py -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-wave-gate
.venv/Scripts/python.exe tests/mutation_specs/validate_specs.py
.venv/Scripts/python.exe tests/mutation_specs/run_spec.py --all --precheck

# 3) 若触及路由/Pydantic（Wave B F6/F7）：契约检查与 regen
.venv/Scripts/python.exe scripts/export_openapi.py --check
# 若漂移：.venv/Scripts/python.exe scripts/export_openapi.py && .venv/Scripts/python.exe scripts/gen_frontend_types.py

# 4) 若触及前端（Wave B regen 或 Wave C F14）：
cd apps/web && npx tsc -b && npx vitest run && npm run build
```

### 5.2 全量终态闸门（Lead / 主会话串行执行）

```bash
.venv/Scripts/python.exe scripts/export_openapi.py --check
.venv/Scripts/python.exe -m ruff check packages scripts tests
.venv/Scripts/python.exe scripts/tree_fingerprint.py   # 跑测前指纹

.venv/Scripts/python.exe -m pytest -n 20 -q --basetemp=C:/Users/aistation/AppData/Local/Temp/novelos-full-gate
.venv/Scripts/python.exe scripts/tree_fingerprint.py   # 跑测后指纹：必须与前值逐位一致

cd apps/web && npx tsc -b && npx vitest run && npm run build
.venv/Scripts/python.exe scripts/smoke_e2e.py
.venv/Scripts/python.exe scripts/check_state_sync.py --db data/novelos.db

# 突变增量实跑（严格串行、禁止任何工作区写操作）
.venv/Scripts/python.exe tests/mutation_specs/validate_specs.py
.venv/Scripts/python.exe tests/mutation_specs/run_spec.py --all --changed

# 用例清单守恒 & 留痕
.venv/Scripts/python.exe scripts/check_test_inventory.py --update --reason "2026-11-28 全仓只读审查修复（Wave A/B/C 14 项）"
.venv/Scripts/python.exe scripts/check_test_inventory.py
```

- **残留清点**：确认仓内 `*.mutbak*` 为 0、源码无 `MUTATION-` 残留。
- **文档留痕**：追加 `CHANGELOG.md` 条目；如沉淀新规则/新坑（例如「报告前提亲验」「`builders_common/common.py` 1490 行警戒」），同步登记 `AGENTS.md`。

---

## 六、并发施工派单速查表（`/teamwork` 适配）

| 波次 | 工位 | 覆盖条目 | 独占源码文件 | 关联测试 / 规格 | 对抗审查焦点 |
|---|---|---|---|---|---|
| **Wave A** | Worker-A1 | F1 | `story_state/time_point.py` | `test_story_state_at.py` / `r1128_time_point.py` | `before(1)` 角色状态正文不含 ch1 delta；未 `init_genesis` 空项目反例 |
| **Wave A** | Worker-A2 | F2 | `chapter_review/quote_verify.py` | `test_quote_verify.py` / `r1128_quote_verify.py` | 文末截断仍可 fuzzy 命中；`_span_from_normalized` 边界 |
| **Wave B** | Worker-B1 | F3 | `writer_input.py`, `planner_input.py`, `chapter_review/pipeline.py`(仅L94) | `test_s2_forbidden_words_unification.py` / `r1128_forbidden_words.py` | 缓存键锚点完好；`load_project_style_constraints` 未动 |
| **Wave B** | Worker-B2 | F5, F6 | `domain/chapter/proposals.py`, `routers/proposals.py` | `test_draft_proposals.py`, `test_proposals_api.py` / `r1128_proposals.py` | 非 pending 原子 409；`applied_by/at` 未被污染；`base_degraded` 正反例 |
| **Wave B** | Worker-B3 | F4, F7 | `agent_runtime/runner.py`, `__init__.py`, `forecast.py`(_default_llm), `routers/agents.py`, `routers/forecast.py` | `test_adhoc_run_lifecycle.py`, `test_forecast_api.py` / `r1128_adhoc_run.py`, `r1128_forecast_router.py` | 所有异常路径均落 FAILED+`ended_at`；502/422/404 与 OpenAPI 同步 |
| **Wave B** | Worker-B4 | F8 | `content_sync/service.py` | `test_content_sync_corrupt_manifest.py` / `r1128_content_sync.py` | 他书损坏不连坐健康书；未匹配+损坏拒绝新建目录 |
| **Wave C** | Worker-C1 | F9 | `workflow_runtime/engine.py` | `test_engine_non_dict_output.py` / `r1128_engine_output.py` | `try` 块内校验 + `_run_nodes_safe` 兜底；既有锚点完好 |
| **Wave C** | Worker-C2 | F10 | `builders_common/common.py` | `test_context_budget_entries.py` / `r1128_token_budget_enforce.py` | **行数 ≤ 1500**；`g9_token_budget.py` 锚点完好；`preview.py` 契约不动 |
| **Wave C** | Worker-C3 | F11 | `chapter_review/pipeline.py` | `test_chapter_review_basic_checks.py` / `r1128_short_target_band.py` | 容差重锚无负数；`target=2000` 回归不变 |
| **Wave C** | Worker-C4 | F12 | `scripts/mutation_probe.py` | `test_mutation_probe.py` | `MP-1` 锚点完好；异常传播不丢失且还原失败仍返 3 |
| **Wave C** | Worker-C5 | F13 | `domain/chapter/forecast.py`(select_branch) | `test_forecast.py` / `r1128_forecast_toctou.py` | 单连接 `BEGIN IMMEDIATE`；失败 rollback |
| **Wave C** | Worker-C6 | F14 | `ChapterProposalPanel.tsx` | `ChapterProposalPanel.test.tsx` | 空列表+提示保留；无提案空态仍 `null` |

---

## 七、附带观察与明确不做（YAGNI 边界）

1. **不新建 `style_constraints` 表/迁移**（#3 仅做 S2 禁词单点闭环）。
2. **不编写或运行活库 `data/novelos.db` 的历史 RUNNING 清理脚本**（#4 仅修代码收尾）。
3. **不修改 `preview.py:588` 的顶层 `within_budget` 契约**（#10 仅修 `_attach_assembly_meta`）。
4. **不顺手重构 `content_sync::_prepare_genre_dir` 与 `review_report` 质量矩阵 `formula_hash`**（若巡检发现 `_prepare_genre_dir` 有同形损坏静默跳过，只作观察登记，另行评估）。
