"""workflows 路由包共享层：请求模型 / 依赖 helper / auto_revise 回路注册表 / 子 run 启动口径。

V4.0 模块化重构 V2：自 ``packages/core/api/routers/workflows.py``（单文件 1675 行）
按端点域拆包，本模块承载被 ``control`` / ``runs`` / ``revise`` 共用的部分——
纯搬家零逻辑变更。

依赖方向：``common ← control / runs / revise``；本模块不得 import 同包兄弟模块。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from packages.core.logging_config import get_logger
from packages.core.workflow_registry import get_workflow
from packages.core.workflow_runtime.engine import WorkflowEngine
from packages.core.workflow_runtime.runs import get_run
from packages.domain.chapter.service import ChapterService

log = get_logger("novelos.routers.workflows")


# 缺陷 1（P0 高）：_run_workflow_return_payload 等待 run 终态的 deadline。
# 提为模块级常量便于测试注入（短超时复现），生产仍是 600s 覆盖真实 write 几分钟量级。
_RUN_WAIT_DEADLINE_SECONDS: float = 600.0


# ---------------------------------------------------------------------------
# Schemas（请求模型；同包多个子模块共用）
# ---------------------------------------------------------------------------


class StartWorkflowRequest(BaseModel):
    author_intent: str | None = None
    expected_role: str | None = None
    target_word_count: int | None = Field(default=None, ge=100, le=100_000)
    mock_providers: dict[str, list[str]] | None = None
    # Sprint 6 下半：chapter_commit pipeline 的 quality_gate 节点拦截模式
    # （"enforce" 阻断 / "report" 不阻断）。
    # ⚠️ **代码默认是 ``enforce``，不是 ``report``**（C-37 注释订正，批次三十六）：
    # 唯一解析点 ``chapter_commit/gate.py::_quality_gate_mode`` 的兜底为
    # ``os.environ.get("NOVELOS_QUALITY_GATE", "enforce")``。原注释写「任务书拍板默认
    # report」——那是**历史分歧**（任务书的意图 vs 落地实现），按仓纪律「注释与代码冲突
    # 以代码为准」只订正注释、**不改行为**（本字段缺省时仍是 enforce；改默认值会改变
    # 所有既有项目的提交门禁，属行为变更，须单独裁决议题）。
    # 显式注入便于测试覆盖两种模式。
    quality_gate_mode: str | None = None
    # V3 P0-1：chapter-review critic 采样模式（off / sample / always）。
    # 仅 chapter-review 节点读取；其他 workflow 忽略。优先级高于 NOVELOS_CRITIC_MODE 环境变量。
    critic_mode: str | None = Field(default=None, pattern="^(off|sample|always)$")
    # 单次 run 级别模型档案覆盖：key=capability 名（如 creative_writing/reasoning/light），
    # value=model_profiles.profile_id。本次 run 对应 capability 的 agent 调用强制使用该档案，
    # 不影响全局 capability_bindings。None 或缺省 → 不覆盖（走既有 capability_bindings / model_configs）。
    model_overrides: dict[str, str] | None = None
    # chapter-write 全章重写：True 时忽略 plan_json.revision_note 与最新 draft，
    # 强制走 write 模式（用于跨模型文风对比）。None/False → 维持既有 revise 判定。
    fresh_write: bool | None = None
    # chapter-review 指定审校稿版本：用户对比多模型多版本草稿时，可指定审 v7/v8 等
    # 特定版本（不再强制只审最新稿）。None → 维持既有"取最新 draft"语义。
    draft_version: int | None = Field(default=None, ge=1)
    # V1.3：deep_review 二审 AI 节点开关。仅 chapter-review 节点读取；其他 workflow 忽略。
    # None/False → 跳过 deep_reviewer（不调 AI）；True → 调 deep_reviewer 按三层清单核销。
    # verdict=revise 不驳回 run（advisory），与 critic 默认 always 形成差异化——critic 写法层
    # 每章评，deep_reviewer 事实层按需启用。
    deep_review: bool | None = None
    # P0-1（2026-09-18）：confirm 档规则的**显式接受声明**，仅 chapter-commit 的
    # quality_gate 节点读取（其他 workflow 忽略）。形如::
    #
    #     {"rule_ids": ["RULE_STYLE_REPETITION_TRIGRAM"], "reason": "刻意的复沓"}
    #
    # 语义：``enforce`` 模式下，``quality.issues.issue_gate`` 判为 ``confirm`` 的 issue
    # （``rule_id ∈ quality.issues.CONFIRM_RULES``，或产出侧按量级单条上修的，如
    # scoring 的 trigram > 0.25 档）不许静默通过；只有 ``rule_ids`` 覆盖本次命中的**全部** confirm rule id 且
    # ``reason`` 非空才放行。缺失 / 部分覆盖 → 照样阻断（落 ``plan_json.gate_blocked``），
    # 错误信息里带 rule_id 清单与证据摘录。``block`` 档不受此字段影响（硬停不可覆盖）。
    gate_override: dict[str, Any] | None = None
    # 快通道（2026-10-14，配套迁移 0031）：写完直接提交，跳过人工审批门与
    # quality_gate 阻断。None = 请求体没说（回落 projects.fast_mode → env → 默认关）；
    # 显式 False = 本次运行临时关闭（项目级开启后的**逃生舱**）。
    # 解析单点见同包 fast_mode.resolve_fast_mode；注入 ctx 见 control._start_workflow。
    # 注意：本字段只改「是否阻断/挂起」，**不改任何状态更新**（observer 照跑）。
    fast_mode: bool | None = None
    # 快通道自动衔接：仅对 ``/write`` 有意义。true 时写作 run 到达 COMPLETED 后，
    # 由守护线程自动起 chapter-commit run（不需要人工点「提交」）。
    # 对 /plan / /review / /commit 无效（被忽略）——避免误以为会自动写下一章。
    auto_commit: bool | None = None


class ProjectInitRequest(BaseModel):
    """project-init 触发请求体。

    - ``brief`` 必填：genre / logline / platform / target_words / title / author_notes。
    - ``project_id`` 可选：传入则挂载到已有项目并更新；不传则创建新项目。
    - ``chapter_seed_count`` 可选：默认 10 章。
    - ``mock_providers`` 可选：测试用脚本化 LLM 输出。
    - ``selected_stages`` 可选：仅跑白名单内的环节；未选环节从落库数据重建为
      下游 AI 输入，不调 AI、不抛 PauseRequested。省略时全选（与既有行为一致）。
    - ``model_profile_id`` 可选：本次初始化全部 4 个 AI 节点（premise_designer /
      world_builder / character_designer / volume_outliner）统一使用该 model_profiles
      档案调用 LLM；不影响全局 capability_bindings。None/缺省 → 走全局
      capability_bindings / model_configs。
    """

    brief: dict[str, Any]
    project_id: str | None = None
    # 上限 500：与 pipeline 推导 clamp（[10,500]）对齐，支持百万字 ÷ 单章 3000 ≈ 333 章的推导结果
    chapter_seed_count: int | None = Field(default=None, ge=1, le=500)
    mock_providers: dict[str, list[str]] | None = None
    # 分段审阅：True 时按 4 关卡（题材定位 → 世界观 → 核心角色 → 卷纲与章节种子）
    # 暂停等待人工审阅修订，通过 resume 端点 human_input.revisions 回灌并生效；
    # 省略/False 时保持一次性跑完（与既有行为一致）。
    step_mode: bool | None = None
    # 环节可选复用：仅跑白名单内的环节；未选环节从落库数据重建为下游 AI 输入。
    # 省略或 null 时等价于 ["premise", "world", "character", "outline"]。
    # 非法值（不在白名单内）→ 422。
    selected_stages: list[str] | None = None
    # 单次 run 级模型档案覆盖：本次初始化全部 AI 节点统一使用该档案；None → 走
    # 全局 capability_bindings。后端会校验该 profile_id 存在（model_profiles 表），
    # 不存在 → 400。
    model_profile_id: str | None = None


class OutlineBatchRequest(BaseModel):
    """outline-batch（批量续规划下一批章节）触发请求体。

    - ``chapter_count``：本次要规划的章数，1~50（越界 422），默认 10。
    - ``mock_providers``：测试用脚本化 LLM 输出（键 = ``outline_batch_planner``）。
    - ``model_profile_id``：单次 run 级模型档案覆盖（照 project-init 注入链路：
      后端校验该档案存在，不存在 → 400；None → 走全局 capability_bindings）。
    """

    chapter_count: int = Field(default=10, ge=1, le=50)
    mock_providers: dict[str, list[str]] | None = None
    model_profile_id: str | None = None


class ResumeRequest(BaseModel):
    human_input: dict[str, Any] | None = None
    # P0 自动改稿回路：resume chapter-review 被 revise 驳回时，可自动重跑 write→review。
    # 默认 2；0 表示禁用（保持原有 FAILED 终态）。
    auto_revise_max: int | None = Field(default=None, ge=0, le=10)
    # 自动回路中新的 write / review run 需要 mock 脚本时传入；不传则从原 run checkpoint 继承。
    mock_providers: dict[str, list[str]] | None = None
    # 重生成：true 时重跑当前挂起节点自身（而非下一节点）；可与 human_input.regenerate_note
    # 配合传一条重生成意见，pipeline 会注入到对应 AI 节点的 payload。
    regenerate: bool | None = None
    # 单次 run 级模型档案覆盖：与 StartWorkflowRequest.model_overrides 同语义。
    # 自动改稿回路（auto_revise）触发时，回路内重跑的 write / review 子 run 必须把同一份
    # model_overrides 透传到各自 ctx，避免首轮指定的档案在改稿回路里丢失。
    # None → 不覆盖（保持现状）；缺省从原 review run 的 ctx 中继承（如能取到）。
    model_overrides: dict[str, str] | None = None
    # 作者对本书的硬性要求：与 StartWorkflowRequest.author_intent 同语义。
    # 自动改稿回路（auto_revise）触发时，回路内重跑的 write 子 run 必须带上同一份
    # author_intent——丢掉它等于改稿轮在「无任何作者约束」状态下重写正文。
    # 2026-09-16 实证（新书 01 ch2）：v1 正文干净、改稿轮 v2 把内部字段名
    # ``recalled_passages`` 写进正文，根因就是回路子 run 只透传了 model_overrides。
    # 语义：请求体显式给出（非空字符串）→ 用它；None → 从原 review run 的 ctx 中继承
    # （如能取到非空字符串）；都取不到 → 回路不写该键（保持既有「缺省不出现键」行为）。
    author_intent: str | None = None
    # 本章目标字数：与 StartWorkflowRequest.target_word_count 同语义（同样约束区间）。
    # 自动改稿回路（auto_revise）触发时，回路内重跑的 write / review 子 run 必须带上
    # 与父 run **同一个**目标字数——否则子 run 的 review 会退回服务端默认 3000 去判
    # 字数带，回路据此在错误口径上判定成败、修错东西。
    # 2026-09-18 实证（另一路端到端）：作者按 ``--target-word-count 300`` 起稿，
    # 首轮 review 报「288/300 字」，改稿回路的 review 子 run 报「288/3000 字」。
    # 语义：请求体显式给出 → 用它；None → 从原 review run 的 ctx 中继承（如能取到）；
    # 都取不到 → 回路不写该键（保持既有「缺省不出现键」行为，下游回退既有解析链）。
    target_word_count: int | None = Field(default=None, ge=100, le=100_000)
    # S4（2026-11-25）：token 预算超限暂停（pause_reason=token_budget_exceeded）后的续跑提额。
    # 语义 = 本次 run 的**新预算**（不是增量）；0 显式关闭保护；None 保持原预算。
    token_budget_override: int | None = Field(default=None, ge=0, le=10_000_000)
    # 提额理由（可空；落 ctx.budget_override_audit 供审计）。
    override_reason: str | None = None


class GateReviseRequest(BaseModel):
    """「按门禁建议改稿」请求体（V3.9 批次 4.1）。

    只收「本次改稿 + 接力审校」用得到的透传字段：
    - ``mock_providers``：mock 脚本（write 与接力 review 共用同一份）；
    - ``model_overrides``：与其它 start 端点同语义的单次 run 级模型档案覆盖；
    - ``critic_mode`` / ``deep_review``：接力审校时会读取的开关；
    - ``target_word_count`` / ``author_intent``（2026-09-21 检修 m6 补）：与
      ``StartWorkflowRequest`` 同语义、同约束。此前方缺这两个键——作者按
      ``--target-word-count 300`` 起稿后被门禁拦下，点「按门禁建议改稿」时 target
      退回服务端默认 3000，改稿在错误口径上进行（与 auto_revise 回路 2026-09-18
      修过的同形缺陷，见 ``revise.py`` 的 ``target_word_count`` 段）。
    改稿意见本身不在这里传——它在 quality_gate 阻断时已写入 ``plan_json.revision_note``。
    """

    mock_providers: dict[str, list[str]] | None = None
    model_overrides: dict[str, str] | None = None
    critic_mode: str | None = Field(default=None, pattern="^(off|sample|always)$")
    deep_review: bool | None = None
    target_word_count: int | None = Field(default=None, ge=100, le=100_000)
    author_intent: str | None = None


# ---------------------------------------------------------------------------
# Helpers（共享依赖与派生）
# ---------------------------------------------------------------------------


def _engine(request: Request) -> WorkflowEngine:
    settings = request.app.state.settings
    return WorkflowEngine(settings.db_path)


def check_chapter_in_project(
    db_path: Path | str, project_id: str, chapter_id: str
) -> tuple[str, str]:
    """校验 chapter 属于该 project；返回 (project_id, chapter_id)。

    db_path 版（**权威实现**）。`_check_chapter` 是它的 Request 薄封装——
    拆出本函数的唯一原因是快通道的守护线程（auto-commit）手里没有 Request 对象，
    只有 db_path。校验逻辑只此一份，两条路径不得分叉。

    ⚠️ **两种归属失败返回逐字相同的 404**（2026-10-16 批次十收口）：
    「chapter 不存在」与「chapter 属于别的 project」**都**是 404 + 同一句 detail。
    - 为什么：本仓是**单用户本机自用工具**（AGENTS §一），「不属于本项目」不是权限
      问题而是**对象在本项目下查不到**。返回 400/403 等于告诉调用方「这个 chapter
      确实存在，只是不给你」——那是一条**跨项目存在性泄露**。
    - **只换状态码不够**：若留着 ``does not belong to project`` 的 detail，等于用
      detail 把要避免的泄露又漏一遍。判别：`tests/api/test_chapter_ownership_status.py`
      逐字断言 detail 模板一致且不含 `belong`/`project` 等线索。
    - 真正的区分写进 INFO 日志，作者侧读起来一样。
    - 本仓既有口径已一致：``story_state/branches.py`` 的 branch 跨作用域同样走 404。
    """
    chapter_pid = ChapterService(db_path).get_project_id(chapter_id)
    if chapter_pid is None:
        raise HTTPException(status_code=404, detail=f"chapter {chapter_id!r} not found")
    if chapter_pid != project_id:
        log.info(
            "chapter 不属于 project，按 404 处理：chapter=%s project=%s", chapter_id, project_id
        )
        raise HTTPException(status_code=404, detail=f"chapter {chapter_id!r} not found")
    return chapter_pid, chapter_id


def _check_chapter(request: Request, project_id: str, chapter_id: str) -> tuple[str, str]:
    """校验 chapter 属于该 project；返回 (project_id, chapter_id)。

    V1.5 起：通过 :class:`ChapterService.get_project_id` 取 project_id。
    委托给 :func:`check_chapter_in_project`（保持本函数的 Request 入参形状不变）。

    ⚠️ 2026-10-16 批次十**订正**本 docstring：原文写「chapter 不属于该 project → 400」，
    那已不是现行行为——权威实现现在对**两种**归属失败都返回 404 + 同一句 detail
    （理由见 :func:`check_chapter_in_project`）。**失准的注释比没有注释更贵**：它会让
    后来者按 400 去写调用方逻辑。
    """
    settings = request.app.state.settings
    return check_chapter_in_project(settings.db_path, project_id, chapter_id)


def _init_genesis_if_needed(db_path: str, project_id: str, chapter_id: str) -> None:
    """如无快照则调 init_genesis 创建 v1 快照；供 chapter-write / commit 等依赖 state 的节点使用。"""
    from packages.core.story_state.service import StoryStateService

    svc = StoryStateService(db_path)
    state_version = int((svc.get_current_state(project_id) or {}).get("state_version") or 0)
    if state_version < 1:
        svc.init_genesis(project_id, chapter_id)


def _extract_pause_payload(run: dict[str, Any]) -> dict[str, Any] | None:
    """从 run.checkpoint_json 中抽取 PENDING 节点的 __pause_payload__。

    优先取与 ``current_node`` 对应节点的 payload；当前挂起节点不存在时回退到
    checkpoint 中任意 PENDING 节点的 payload（兼容极端场景）。

    2026-11-25 S4：**引擎级暂停**（token 预算超限）把 payload 落在 ctx 顶层
    ``__pause_payload__``（不污染任何节点的 output_json）——最先检查它。
    """
    checkpoint = run.get("checkpoint_json") or {}
    if isinstance(checkpoint.get("__pause_payload__"), dict):
        return checkpoint["__pause_payload__"]
    current = run.get("current_node")
    if current and isinstance(checkpoint.get(current), dict) and "__pause_payload__" in checkpoint[current]:
        return checkpoint[current]["__pause_payload__"]
    for node_id, val in checkpoint.items():
        if isinstance(val, dict) and "__pause_payload__" in val:
            return val["__pause_payload__"]
    return None


# ---------------------------------------------------------------------------
# V3.9 批次 4.2：auto_revise 回路级取消（进程内注册表）
# ---------------------------------------------------------------------------
#
# 设计取舍：回路只存活在本进程的 daemon 线程里（进程重启即消失），因此回路状态也放在
# 进程内注册表，不落库——落库会产生「重启后 active 标记永远挂着」的僵尸状态，还会扩大
# 存储面（任务书要求不扩大存储面）。记录形态：
#   {loop_id: {"chapter_id", "project_id", "parent_run_id", "max_iter",
#              "child_run_ids": [...], "cancelled": bool,
#              "cancelled_reason": str | None, "started_at": float}}
# 取消入口沿用既有 ``POST /runs/{run_id}/cancel``：取消任一属于本回路的子 run 时，
# 注册表把该回路标记 cancelled；``_auto_revise_loop`` 每轮启动子 run 前同时检查
#   1) 注册表 cancelled 标记（覆盖「回路正在两轮之间、当前没有 RUNNING 子 run」的窗口），
#   2) 已记录子 run 在本进程 DB 里的状态是否 CANCELLED（兜底注册表缺失/竞态）。
# 命中即终止回路，不再启动下一轮 write / review。
_AUTO_REVISE_LOOPS: dict[str, dict[str, Any]] = {}
_AUTO_REVISE_LOOPS_LOCK = threading.Lock()


def _register_auto_revise_loop(
    *,
    loop_id: str,
    parent_run_id: str | None,
    chapter_id: str,
    project_id: str,
    max_iter: int,
) -> None:
    with _AUTO_REVISE_LOOPS_LOCK:
        _AUTO_REVISE_LOOPS[loop_id] = {
            "chapter_id": chapter_id,
            "project_id": project_id,
            "parent_run_id": parent_run_id,
            "max_iter": int(max_iter),
            "child_run_ids": [],
            "cancelled": False,
            "cancelled_reason": None,
            "started_at": time.monotonic(),
        }


def _finish_auto_revise_loop(loop_id: str) -> None:
    with _AUTO_REVISE_LOOPS_LOCK:
        _AUTO_REVISE_LOOPS.pop(loop_id, None)


def _record_auto_revise_child(loop_id: str, run_id: str) -> None:
    if not run_id:
        return
    with _AUTO_REVISE_LOOPS_LOCK:
        rec = _AUTO_REVISE_LOOPS.get(loop_id)
        if rec is None or run_id in rec["child_run_ids"]:
            return
        rec["child_run_ids"].append(run_id)


def _mark_auto_revise_loops_cancelled_for_run(
    run_id: str, *, reason: str = "child-run-cancelled",
) -> list[str]:
    """把「子 run ``run_id`` 所属」的活跃回路标记为 cancelled；返回命中的 loop_id 列表。"""
    hit: list[str] = []
    with _AUTO_REVISE_LOOPS_LOCK:
        for loop_id, rec in _AUTO_REVISE_LOOPS.items():
            if run_id not in rec["child_run_ids"]:
                continue
            if not rec["cancelled"]:
                rec["cancelled"] = True
                rec["cancelled_reason"] = reason
            hit.append(loop_id)
    return hit


def _auto_revise_loop_cancelled(loop_id: str, db_path: str) -> tuple[bool, str]:
    """回路是否应终止；返回 ``(cancelled, reason)``。"""
    with _AUTO_REVISE_LOOPS_LOCK:
        rec = _AUTO_REVISE_LOOPS.get(loop_id)
        snapshot = dict(rec) if rec is not None else None
    if snapshot is None:
        return False, ""
    if snapshot["cancelled"]:
        return True, str(snapshot.get("cancelled_reason") or "cancelled")
    for child_run_id in snapshot["child_run_ids"]:
        child = get_run(db_path, child_run_id)
        if child is not None and child.get("status") == "CANCELLED":
            with _AUTO_REVISE_LOOPS_LOCK:
                cur = _AUTO_REVISE_LOOPS.get(loop_id)
                if cur is not None and not cur["cancelled"]:
                    cur["cancelled"] = True
                    cur["cancelled_reason"] = f"child-run-{child_run_id}-cancelled"
            return True, f"child-run-{child_run_id}-cancelled"
    return False, ""


def _run_workflow_return_payload(
    engine: WorkflowEngine,
    db_path: str,
    workflow_name: str,
    project_id: str,
    chapter_id: str,
    mock_providers: dict[str, list[str]] | None,
    initial_ctx_extra: dict[str, Any] | None = None,
    *,
    wait_deadline_seconds: float | None = None,
    on_run_started: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """启动指定 workflow 并返回标准响应 payload（run_id / status / current_node / pause_payload）。

    缺陷 1（P0 高）修复：等待 deadline（默认 ``_RUN_WAIT_DEADLINE_SECONDS`` = 600s）到了之后，
    若 run 仍未到终态（仍 RUNNING/PENDING），payload 显式标记 ``timeout=True`` 并附加人类可读
    ``detail``，明确告知调用方后台 run 仍在执行；不杀后台线程（它会自行到终态）。
    ``wait_deadline_seconds`` 仅用于测试注入，生产调用方不传。

    ``on_run_started``：子 run 落库（status=RUNNING）后的即时回调，供 auto_revise 回路的
    注册表在其「在途」阶段就登记该子 run（否则用户在子 run RUNNING 期间取消时，
    回路线程还可能再启动下一轮）。None → 不回调（既有调用方零影响）。
    """
    workflow = get_workflow(workflow_name)
    if workflow is None:
        raise HTTPException(status_code=500, detail=f"workflow {workflow_name!r} not registered")

    if workflow_name in ("chapter-write", "chapter-commit", "chapter-review"):
        _init_genesis_if_needed(db_path, project_id, chapter_id)

    initial_ctx: dict[str, Any] = {
        "db_path": str(db_path),
        "project_id": project_id,
        "chapter_id": chapter_id,
    }
    if initial_ctx_extra:
        initial_ctx.update(initial_ctx_extra)

    run_id = engine.start_with_nodes_async(
        workflow_name,
        workflow["nodes"],
        chapter_id=chapter_id,
        initial_ctx=initial_ctx,
        mock_providers=mock_providers,
        checkpoint_exclude=workflow.get("checkpoint_exclude"),
    )
    if on_run_started is not None:
        # 回调只在注册表登记（O(1)、无 IO）；异常不外抛，避免影响子 run 等待逻辑。
        try:
            on_run_started(run_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("on_run_started callback failed: run_id=%s err=%s", run_id, exc)

    # 异步启动后本函数仅被 auto_revise 回路内部使用：调用方依赖返回的
    # status 判断本轮 write/review 是否 COMPLETED/PAUSED/FAILED，因此必须
    # 同步等到终态（引擎已在后台线程推进，这里只轮询 run 行）。上限默认 600s
    # 覆盖真实 write（几分钟量级）；测试可通过 wait_deadline_seconds 注入短超时。
    import time as _wait_t

    deadline_seconds = (
        wait_deadline_seconds
        if wait_deadline_seconds is not None
        else _RUN_WAIT_DEADLINE_SECONDS
    )
    deadline = _wait_t.monotonic() + deadline_seconds
    run: dict[str, Any] | None = None
    while _wait_t.monotonic() < deadline:
        run = get_run(db_path, run_id)
        if run is not None and run["status"] in ("COMPLETED", "PAUSED", "FAILED", "CANCELLED"):
            break
        _wait_t.sleep(0.5)
    if run is None:
        raise HTTPException(status_code=500, detail="run disappeared after start")
    payload: dict[str, Any] = {
        "run_id": run_id,
        "status": run["status"],
        "current_node": run.get("current_node"),
    }
    if run["status"] == "PAUSED":
        payload["pause_payload"] = _extract_pause_payload(run)
    # 缺陷 1（P0 高）：超时分支显式标记。RUNNING 保留供调用方识别当前实际状态；
    # timeout=True + detail 是「后台仍在跑」的明确信号；不杀后台线程。
    if run["status"] not in ("COMPLETED", "PAUSED", "FAILED", "CANCELLED"):
        payload["timeout"] = True
        payload["detail"] = (
            f"等待 run 终态超时（{int(deadline_seconds)}s），"
            f"run 仍在后台执行；请稍后在 run 列表查看结果"
        )
        log.warning(
            "_run_workflow_return_payload 超时: run_id=%s workflow=%s deadline=%ss",
            run_id, workflow_name, int(deadline_seconds),
        )
    return payload
