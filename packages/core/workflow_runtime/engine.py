"""Workflow Engine（Sprint 4-A）。

职责：
- :class:`WorkflowEngine` 按工作流定义顺序执行节点，把节点输出合并进 ctx 跨节点传递。
- 工作流定义 = 有序节点列表，每节点 ``{"node_id": str, "kind": ..., "fn": callable(ctx)->dict}``。
- 执行流程：插 workflow_runs（status=RUNNING）→ 顺序执行每节点（插 workflow_run_nodes 行）
  → 写 checkpoint_json + UPDATE current_node。
- Human 节点：fn 抛 :class:`PauseRequested` → 节点行 status=PENDING、run status=PAUSED、
  checkpoint 落盘、返回。
- :meth:`resume` 从 checkpoint 恢复 ctx，把 human_input 并入 ctx["human_input"]，
  从 current_node 下一节点继续。
- AI 节点 fn 内部调 :func:`packages.core.agent_runtime.runner.run_agent`（run_id/node_run_id 传入），
  ``mock_providers`` 参数（``{agent_name: [scripted_responses...]}``）透传给 run_agent 的 mock_script。
- 节点异常：节点行 FAILED + error，run FAILED，不重试（重试在 run_agent 内部）。
- 启动自愈：:func:`recover_interrupted_runs` 在 lifespan startup 按 ``instance_id``
  归属把残留 ``status='RUNNING'`` 的 run 收尾为 FAILED——只清「本实例 +
  ``instance_id IS NULL``（0026 前历史行）」，跨实例（B 启动）不误杀（F6）。
  **语义代价**：未设 ``NOVELOS_INSTANCE_ID`` 时实例 id 每次启动重生成，「上一次
  的自己」崩溃留下的已打标 run 不在收敛范围（知情裁决，V3.9 对抗审查）——用
  ``db_maintenance fix --apply`` 清理，常驻服务应固定 ``NOVELOS_INSTANCE_ID``。
  PAUSED / 终态 run 不动。
- 协作式取消：:meth:`cancel_run` 把 RUNNING run 置为 CANCELLED（端点语义）。
  ``_run_nodes`` 节点循环**开始前**与**执行完毕 checkpoint 前**各查一次
  DB 状态：若已 CANCELLED 则停止推进——开始前命中时把刚 insert 的 RUNNING
  节点行收尾为 CANCELLED、剩余节点不再 insert；checkpoint 前命中时当前节点
  标 CANCELLED 且丢弃 output（不推进下游、不写 checkpoint）。LLM 节点不
  杀进程，让后台调用跑完结果丢弃即可（避免跨进程信号复杂度）。
  ``_finalize_run`` 的 PAUSED 分支同样带 ``WHERE status='RUNNING'`` 守卫：
  cancel 先落地、Human 节点随后抛 PauseRequested 的窗口内不得把 CANCELLED
  写回 PAUSED（M1）；守卫未命中且当前为 CANCELLED 时按 CANCELLED 语义收尾。

设计要点：
- checkpoint_json 每节点完成后落盘；崩溃后 :meth:`resume` 从最近一个 COMPLETED 节点的
  下一个节点继续。
- AI 节点的 mock_script 从 ``ctx["mock_providers"][agent_name]`` 取（list 形式：第一次返回 [0]、
  耗尽重复末条，与 MockProvider 语义对齐）。
- run_id 在 start_with_nodes() 内生成并插入；所有 workflow_run_nodes 行同 run_id 关联。
- pause/resume 场景下，PAUSED run 不再被任何新执行路径修改，仅 resume() 接手。
- resume 两路径在 ``_prepare_resume_ctx`` 之前从注册表按 run 反查 workflow 定义，
  取回 ``checkpoint_exclude`` 赋给本实例（新引擎实例没有 start 阶段的赋值，
  不取回则 resume 后的 checkpoint scrub 全失效——M3）。
- ``workflow_runs.instance_id``：写行时打上 ``current_instance_id()``，供启动自愈
  按实例归属收敛（F6）。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from packages.core.db import get_connection
from packages.core.ids import new_id, now_iso
from packages.core.logging_config import get_logger
from packages.core.workflow_runtime.checkpoint import (
    _CHECKPOINT_MAX_BYTES,
    _CHECKPOINT_TRUNCATED_KEY,
    _cap_checkpoint_payload,
    _dump_json,
    _dump_json_safe,
    _merge_error,
    _resolve_checkpoint_exclude,
    _scrub_ctx_for_checkpoint,
)
from packages.core.workflow_runtime.instance import (
    _PROCESS_INSTANCE_ID,
    current_instance_id,
)
from packages.core.workflow_runtime.recovery import (
    _active_run_conflict_message,
    _fetch_run_status,
    _find_active_run_for_chapter,
    recover_interrupted_runs,
)
from packages.core.workflow_runtime.runs import get_run as _get_run
from packages.core.workflow_runtime.token_budget import (
    PAUSE_PAYLOAD_KEY,
    maybe_token_budget_pause,
    record_budget_override,
)

log = get_logger("novelos.workflow_runtime")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class PauseRequested(Exception):
    """Human 节点抛出以请求挂起；payload 通过 ``args[0]`` 传出供 API 返回。"""

    def __init__(self, payload: dict[str, Any]) -> None:
        super().__init__("workflow paused for human input")
        self.payload = payload


class WorkflowRunConflict(Exception):
    """同 chapter 下已存在 RUNNING/PENDING run，启动被拒（409 语义）。

    设计要点：
    - 抛 ``sqlite3.IntegrityError`` 在 SQL 层由 0017 部分唯一索引
      ``idx_workflow_runs_active`` 兜底触发（覆盖 TOCTOU 窗口）。
    - engine 层捕获后转为业务异常，API 路由（``routers/workflows/control.py``）
      映射为 HTTP 409，与既有 ``_check_active_run_for_chapter`` 的 409
      同语义（避免 500/422 误导客户端）。
    """


def _ensure_workflow(conn: sqlite3.Connection, name: str, version: str = "v1") -> str:
    """确保 workflows 表有 name 行；返回 workflow_id。"""
    row = conn.execute(
        "SELECT workflow_id FROM workflows WHERE name = ?", (name,)
    ).fetchone()
    if row is not None:
        return row["workflow_id"]
    wf_id = new_id("wf")
    now = now_iso()
    conn.execute(
        """
        INSERT INTO workflows (workflow_id, name, version, definition_json, created_at, updated_at)
        VALUES (?, ?, ?, '{}', ?, ?)
        """,
        (wf_id, name, version, now, now),
    )
    return wf_id


def _get_agent_id(conn: sqlite3.Connection, agent_name: str | None) -> str | None:
    if not agent_name:
        return None
    row = conn.execute("SELECT agent_id FROM agents WHERE name = ?", (agent_name,)).fetchone()
    return row["agent_id"] if row else None


# ---------------------------------------------------------------------------
# WorkflowNode + Engine
# ---------------------------------------------------------------------------


class WorkflowNode:
    """工作流节点定义（in-memory）。"""

    def __init__(
        self,
        node_id: str,
        kind: str,
        fn: Callable[[dict[str, Any]], dict[str, Any]],
        agent_name: str | None = None,
    ) -> None:
        if kind not in {"AI", "State", "Transform", "Human", "Simulation"}:
            raise ValueError(f"unsupported node kind: {kind!r}")
        self.node_id = node_id
        self.kind = kind
        self.fn = fn
        # AI 节点可指定 agent_name（用于 workflow_run_nodes.agent_id 与 mock_providers 索引）
        self.agent_name = agent_name


class WorkflowEngine:
    """Workflow 执行器；构造接收 db_path，按工作流定义顺序执行节点。

    ``instance_id``（可选，F6）：写 run 行时落 ``workflow_runs.instance_id``。默认取
    进程级 ``current_instance_id()``；显式传入用于多进程语义模拟 / 测试（同一进程内
    构造「另一个实例」的引擎）。
    """

    def __init__(self, db_path: Path | str, *, instance_id: str | None = None) -> None:
        self.db_path = str(Path(db_path).resolve()) if not str(db_path).startswith(":memory:") else str(db_path)
        self._instance_id = instance_id or _PROCESS_INSTANCE_ID

    # -------------------------------------------------------------- ensure
    def ensure_workflow(self, name: str) -> str:
        """确保 ``workflows.name`` 行存在；返回 workflow_id。"""
        conn = get_connection(self.db_path)
        try:
            return _ensure_workflow(conn, name)
        finally:
            conn.close()

    # -------------------------------------------------------------- start_with_nodes
    def start_with_nodes(
        self,
        workflow_name: str,
        nodes: list[WorkflowNode],
        *,
        chapter_id: str | None = None,
        project_id: str | None = None,
        project_level_guard: bool = False,
        initial_ctx: dict[str, Any] | None = None,
        mock_providers: dict[str, list[str]] | None = None,
        checkpoint_exclude: list[str] | None = None,
    ) -> str:
        """启动并顺序执行 nodes 列表；返回 run_id。

        完整执行直到：
        - 全部节点完成 → run.status=COMPLETED。
        - 任意节点抛 :class:`PauseRequested` → 节点行 PENDING、run PAUSED、checkpoint 落盘、返回 run_id。
        - 任意节点抛其他异常 → 节点行 FAILED、run FAILED、checkpoint 落盘、返回 run_id。

        ``checkpoint_exclude``（可选）：落盘到 ``workflow_runs.checkpoint_json`` 之前剔除的 ctx
        顶层键列表（浅拷贝，不修改内存 ctx）。用于硬边界：参考书原文 ``ctx["text"]`` 等敏感
        数据不应落 workflow_runs / Pause 后被 audit export。
        """
        if not nodes:
            raise ValueError("nodes must be a non-empty list")

        ctx: dict[str, Any] = dict(initial_ctx or {})
        if chapter_id:
            # S4：预算按章聚合需要 chapter_id 在 ctx 里；run 行与 ctx 必须同源。
            ctx.setdefault("chapter_id", chapter_id)
        if mock_providers is not None:
            ctx["mock_providers"] = mock_providers
        self._checkpoint_exclude = list(checkpoint_exclude or [])

        run_id = self._insert_run_row(
            workflow_name=workflow_name,
            chapter_id=chapter_id,
            project_id=project_id,
            project_level_guard=project_level_guard,
        )

        self._run_nodes(
            run_id=run_id,
            nodes=nodes,
            ctx=ctx,
            start_index=0,
        )
        return run_id

    # -------------------------------------------------------------- start_with_nodes_async
    def start_with_nodes_async(
        self,
        workflow_name: str,
        nodes: list[WorkflowNode],
        *,
        chapter_id: str | None = None,
        project_id: str | None = None,
        project_level_guard: bool = False,
        initial_ctx: dict[str, Any] | None = None,
        mock_providers: dict[str, list[str]] | None = None,
        checkpoint_exclude: list[str] | None = None,
    ) -> str:
        """异步版 :meth:`start_with_nodes`：插入 RUNNING 行后立刻返回 run_id，执行在后台线程推进。

        设计要点：
        - 调用线程不做任何节点执行，只负责插行 + 启动 daemon thread 后立即返回。
        - 后台线程复用 :meth:`_run_nodes`（同一份异常/PAUSE/FAIL 收尾逻辑），不再包 try。
        - SQLite 跨线程安全由 ``packages.core.db.get_connection``（每次新建 + WAL +
          busy_timeout）保证；observer 双腿并行已在生产验证同模式。
        - ``_run_nodes`` 抛出的任何异常都会被引擎层（_finalize_run 等）兜底写 FAILED，
          若仍有外溢异常则在线程内 logging.exception 留痕，不二次写库。
        """
        if not nodes:
            raise ValueError("nodes must be a non-empty list")

        ctx: dict[str, Any] = dict(initial_ctx or {})
        if chapter_id:
            ctx.setdefault("chapter_id", chapter_id)
        if mock_providers is not None:
            ctx["mock_providers"] = mock_providers
        self._checkpoint_exclude = list(checkpoint_exclude or [])

        run_id = self._insert_run_row(
            workflow_name=workflow_name,
            chapter_id=chapter_id,
            project_id=project_id,
            project_level_guard=project_level_guard,
        )

        thread = threading.Thread(
            target=self._run_nodes_safe,
            kwargs={
                "run_id": run_id,
                "nodes": nodes,
                "ctx": ctx,
                "start_index": 0,
            },
            name=f"workflow-{run_id}",
            daemon=True,
        )
        thread.start()
        return run_id

    # -------------------------------------------------------------- internal: _insert_run_row
    def _insert_run_row(
        self,
        *,
        workflow_name: str,
        chapter_id: str | None,
        project_id: str | None = None,
        project_level_guard: bool = False,
    ) -> str:
        """确保 workflows 行 + 插入 workflow_runs 行（status=RUNNING）；返回 run_id。

        供 :meth:`start_with_nodes`（同步）与 :meth:`start_with_nodes_async`（异步）
        共用，保持两者落库口径一致。

        ``project_id``（0037 起）：写入 ``workflow_runs.project_id`` 可空列——run 的
        项目归属。chapter 级工作流 / outline-batch / project-init（挂载模式）由
        API 层传入；未传（adhoc 裸 run 等）⇒ NULL，零行为突变。

        ``project_level_guard``（0037 起）：**项目级工作流的原子并发守卫**。
        True 时在插入 run 行的**同一事务内**先查「同 workflow + 同 project_id +
        chapter_id IS NULL + RUNNING/PENDING」是否已有活跃 run，命中则抛
        :class:`WorkflowRunConflict`（API 层映射 409，detail 里的 run_id 必属本项目）。

        为什么要在这个事务里查（C-2 修法）：项目级 run（chapter_id IS NULL）不受
        0017 部分唯一索引 ``idx_workflow_runs_active`` 约束（该索引只覆盖
        chapter_id 非空的行）⇒ API 层「先查后起」两步之间的 TOCTOU 没有兜底，
        并发 N 个 POST 实测 N 个 201 + 重复章号。修法 = 查 + 写放进同一
        ``BEGIN IMMEDIATE`` 事务：写锁在事务开始即持有，守卫 SELECT 读到的是
        持锁后的最新已提交状态，且从 SELECT 到 INSERT 之间**任何其他写者都无法
        提交**（SQLite 单写者）⇒ 竞态窗口在构造上关闭。守卫查询与 run INSERT
        **同连接同事务**，不复刻「事务内另开连接写库 → database is locked」的坑
        （AGENTS 坑区 M1-a）。

        ``retry_count``：建行置 0，之后由 agent 层累加——每次真实发生的 LLM 重试
        （``_RETRY_HINT`` 解析/契约重试、provider 空流重试）在
        ``agent_runtime/runner.py::_bump_run_retry_count`` 里
        ``retry_count = retry_count + 1``（V3.9 批次 5.11；引擎自身不写该列，
        各写入方只动各自列，互不覆盖）。

        ``instance_id``：本引擎归属的进程实例 id（F6），启动自愈按此列过滤收尾范围。
        """
        if project_level_guard and project_id is None:
            # 防御：守卫开而归属缺失 = 调用方配错，fail fast 而非静默不守
            # （静默不守会把「忘了传 project_id」退化回无守卫的事故形态）。
            raise ValueError(
                f"project_level_guard=True requires project_id (workflow={workflow_name!r})"
            )
        conn = get_connection(self.db_path)
        try:
            # isolation_level=None：手动事务控制（autocommit），BEGIN/COMMIT/ROLLBACK
            # 全显式——守卫原子性依赖本连接上的事务边界，不依赖 legacy 隐式行为。
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            try:
                wf_id = _ensure_workflow(conn, workflow_name)
                if project_level_guard:
                    # 项目级守卫（带 project_id 过滤——跨项目互不拦截，C-1 修法）。
                    # wf.name 过滤等价于 workflow_id = wf_id（_ensure_workflow 刚按
                    # name 取/建的同一行），用 JOIN 写出语义便于对照守卫口径。
                    active = conn.execute(
                        """
                        SELECT wr.run_id FROM workflow_runs wr
                        JOIN workflows wf ON wf.workflow_id = wr.workflow_id
                        WHERE wf.name = ?
                          AND wr.chapter_id IS NULL
                          AND wr.project_id = ?
                          AND wr.status IN ('RUNNING', 'PENDING')
                        ORDER BY wr.started_at DESC
                        LIMIT 1
                        """,
                        (workflow_name, project_id),
                    ).fetchone()
                    if active is not None:
                        conn.execute("ROLLBACK")
                        raise WorkflowRunConflict(
                            f"project {project_id!r} already has an active "
                            f"{workflow_name} run "
                            f"(run_id={active['run_id']!r}); "
                            f"wait for it to reach a terminal state"
                        )
                run_id = new_id("wfr")
                now = now_iso()
                try:
                    conn.execute(
                        """
                        INSERT INTO workflow_runs
                            (run_id, workflow_id, chapter_id, project_id, status,
                             current_node, checkpoint_json, error, retry_count,
                             started_at, ended_at, instance_id)
                        VALUES (?, ?, ?, ?, 'RUNNING', NULL, '{}', NULL, 0, ?, NULL, ?)
                        """,
                        (run_id, wf_id, chapter_id, project_id, now, self._instance_id),
                    )
                    conn.execute("COMMIT")
                except sqlite3.IntegrityError as exc:
                    # 0017 部分唯一索引 ``idx_workflow_runs_active`` 兜底 TOCTOU：
                    # 双 start 窄窗口内第二个 INSERT 会被拒。转为业务异常供 API 层
                    # 映射为 409（与项目级守卫同语义）。
                    conn.execute("ROLLBACK")
                    msg = str(exc)
                    if "idx_workflow_runs_active" in msg or "UNIQUE" in msg.upper():
                        raise WorkflowRunConflict(
                            f"chapter {chapter_id!r} already has an active workflow run"
                        ) from exc
                    raise
            except BaseException:
                # 防御收尾：任何未提交路径（含守卫外的异常）先释放写锁再关连接，
                # 避免带着 RESERVED 锁 close（close 会回滚，但显式释放语义更清晰）。
                if conn.in_transaction:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise
        finally:
            conn.close()
        return run_id

    def _run_nodes_safe(
        self,
        *,
        run_id: str,
        nodes: list[WorkflowNode],
        ctx: dict[str, Any],
        start_index: int,
    ) -> None:
        """异步线程入口：包一层 try/except，捕获 _run_nodes 之外可能外溢的异常。

        _run_nodes 内部已经把 PauseRequested / BaseException 收尾为 PAUSED/FAILED，
        行状态由引擎内部维护，线程内不再二次写库——异常外溢仅作 logging 留痕。
        """
        try:
            self._run_nodes(
                run_id=run_id,
                nodes=nodes,
                ctx=ctx,
                start_index=start_index,
            )
        except BaseException as exc:  # noqa: BLE001
            log.exception("workflow run %s background thread crashed", run_id)
            # F9（2026-11-28）：_run_nodes 之外的异常（如非 Mapping 输出在旧实现里
            # 从 ctx.update 外溢）曾让 run 永久停在 RUNNING。兜底收尾 FAILED；
            # _finalize_run 自带状态守卫，已终态的 run 不受影响。
            try:
                self._finalize_run(
                    run_id,
                    status="FAILED",
                    ctx=ctx,
                    current_node=None,
                    error=f"background thread crashed: {type(exc).__name__}: {exc}",
                )
            except Exception:  # noqa: BLE001
                log.exception("workflow run %s fallback finalize FAILED also failed", run_id)

    # -------------------------------------------------------------- resume
    def resume(
        self,
        run_id: str,
        nodes: list[WorkflowNode],
        *,
        human_input: dict[str, Any] | None = None,
        regenerate: bool = False,
        token_budget_override: int | None = None,
        override_reason: str | None = None,
    ) -> str:
        """从最近一次 PAUSED 状态恢复执行；human_input 并入 ctx["human_input"]。

        ``regenerate=True`` 时从挂起节点本身重跑（而非其下一节点），用于「带意见
        重新生成当前关」。此时不会把上一轮的 PENDING 行收尾为 SKIPPED，让审计链
        保留两次执行（首次+重生成）。

        S4（2026-11-25）：``token_budget_override`` 非 None 时写入
        ``ctx["token_budget_override"]`` 并在 ``ctx["budget_override_audit"]`` 追加
        一条 ``{previous_budget, new_budget, reason, overridden_at}``——提额是作者
        的决定，必须可审计。

        返回 run_id（同入参）。如无 PAUSED run 或 run 已结束 → 抛 ValueError。
        同 chapter 已被别的 RUNNING/PENDING run 占用 → 抛
        :class:`WorkflowRunConflict`（409 语义，见 :meth:`_ensure_chapter_free_for_resume`）。
        """
        run = _get_run(self.db_path, run_id)
        if run is None:
            raise ValueError(f"workflow run {run_id!r} not found")
        if run["status"] != "PAUSED":
            raise ValueError(
                f"workflow run {run_id!r} status={run['status']!r}, must be PAUSED to resume"
            )
        self._ensure_chapter_free_for_resume(run)

        self._restore_checkpoint_exclude(run_id)

        ctx, start_index = self._prepare_resume_ctx(
            run=run,
            nodes=nodes,
            human_input=human_input,
            regenerate=regenerate,
        )
        if token_budget_override is not None:
            record_budget_override(
                ctx, new_budget=token_budget_override, reason=override_reason
            )
        # S4：顶层 __pause_payload__ 是「这一次暂停」的载荷。必须消费后清掉——否则它
        # 留在 checkpoint 里，下一次 Human 节点暂停时 _extract_pause_payload 的顶层优先
        # 会返回上一次的预算 payload，审批卡显示错内容（旧载荷 ≠ 当前决议）。
        ctx.pop(PAUSE_PAYLOAD_KEY, None)

        # 与 resume_async 同口径：恢复执行期 run 行为 RUNNING（见 _mark_run_running 注释）
        self._mark_run_running(run_id, chapter_id=run.get("chapter_id"))

        self._run_nodes(
            run_id=run_id,
            nodes=nodes,
            ctx=ctx,
            start_index=start_index,
        )
        return run_id

    # -------------------------------------------------------------- resume_async
    def resume_async(
        self,
        run_id: str,
        nodes: list[WorkflowNode],
        *,
        human_input: dict[str, Any] | None = None,
        regenerate: bool = False,
        token_budget_override: int | None = None,
        override_reason: str | None = None,
    ) -> str:
        """异步版 :meth:`resume`：参数校验在调用线程同步做，剩余执行在后台线程推进。

        设计要点：
        - 调用线程做必要的 PAUSED 校验（便于调用方 raise HTTPException）；校验失败抛
          ValueError，**不启动后台线程**。
        - 校验通过后启动 daemon thread 跑 ``_run_nodes_safe``，立即返回 run_id。
        - ``_skip_pending_node_rows`` 等收尾副作用放到后台线程里跑——它本身就是
          :meth:`_run_nodes` 之前必须做的 DB 写，不会影响 API 响应即时性。
        - S4：``token_budget_override`` / ``override_reason`` 与同步版同语义，
          在 ctx 拼装后立即写入（审计流水随 checkpoint 落盘，resume 前后可查）。
        """
        run = _get_run(self.db_path, run_id)
        if run is None:
            raise ValueError(f"workflow run {run_id!r} not found")
        if run["status"] != "PAUSED":
            raise ValueError(
                f"workflow run {run_id!r} status={run['status']!r}, must be PAUSED to resume"
            )
        self._ensure_chapter_free_for_resume(run)

        self._restore_checkpoint_exclude(run_id)

        ctx, start_index = self._prepare_resume_ctx(
            run=run,
            nodes=nodes,
            human_input=human_input,
            regenerate=regenerate,
        )
        if token_budget_override is not None:
            record_budget_override(
                ctx, new_budget=token_budget_override, reason=override_reason
            )
        # 同同步版：消费后清掉本次暂停载荷（见 resume 处注释）。
        ctx.pop(PAUSE_PAYLOAD_KEY, None)

        # 恢复执行前把 run 行置回 RUNNING：resume 执行期间 run 不再是「已暂停」，
        # 轮询方（前端 2s 轮询 / auto_revise 等待环）据此继续跟踪直到终态。
        # 同步时代无此翻转——执行期行一直标 PAUSED，端点阻塞到终态无人察觉；
        # 异步化后 PAUSED 会让轮询方误停，必须在调用线程同步翻转。
        self._mark_run_running(run_id, chapter_id=run.get("chapter_id"))

        thread = threading.Thread(
            target=self._run_nodes_safe,
            kwargs={
                "run_id": run_id,
                "nodes": nodes,
                "ctx": ctx,
                "start_index": start_index,
            },
            name=f"workflow-resume-{run_id}",
            daemon=True,
        )
        thread.start()
        return run_id

    # -------------------------------------------------------------- cancel_run
    def cancel_run(self, run_id: str) -> dict[str, str]:
        """协作式取消 RUNNING run（端点语义）。

        状态机：
        - run 不存在 → 抛 ``ValueError("workflow run ... not found")``。
          由 API 路由层映射为 HTTP 404。
        - status=RUNNING → UPDATE 为 CANCELLED（带 ended_at），返回
          ``{"run_id", "status": "CANCELLED", "previous_status": "RUNNING"}``。
        - status ∈ {COMPLETED, FAILED, CANCELLED, PAUSED} → 抛 ``ValueError``
          含 "must be RUNNING to cancel"，由 API 路由层映射为 HTTP 409。
          PAUSED run 的取消走 resume 后再 reject/approve 决议路径，不在本端点范围。

        协作式取消语义：仅 UPDATE run 行 + 写 ended_at；后台节点循环下一次
        探针（节点开始前 / checkpoint 前）查 DB 时命中 CANCELLED 即停止推进
        并把当前节点标 CANCELLED + 丢弃 output。LLM 节点不杀进程，让后台
        调用自然跑完、结果丢弃即可。
        """
        current = _fetch_run_status(self.db_path, run_id)
        if current is None:
            raise ValueError(f"workflow run {run_id!r} not found")
        if current != "RUNNING":
            raise ValueError(
                f"workflow run {run_id!r} status={current!r}, must be RUNNING to cancel"
            )

        conn = get_connection(self.db_path)
        try:
            # 单条 UPDATE：仅在 status='RUNNING' 时翻转（防御 TOCTOU：API 层
            # 校验后到此处窄窗口内 run 状态被改——节点异常/PAUSE/CANCELLED
            # 都可能——WHERE 兜底避免覆盖其他终态）。affected=0 → 不动。
            cur = conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'CANCELLED', ended_at = ?
                WHERE run_id = ? AND status = 'RUNNING'
                """,
                (now_iso(), run_id),
            )
            if cur.rowcount == 0:
                # 竞态：UPDATE 未命中说明状态已被改（例如 _run_nodes 刚置 FAILED）
                # → 不覆盖，抛 409。
                raise ValueError(
                    f"workflow run {run_id!r} status changed concurrently; "
                    f"current status is no longer RUNNING"
                )
            conn.commit()
        finally:
            conn.close()

        log.info("workflow run %s cancelled via cancel_run", run_id)
        return {
            "run_id": run_id,
            "status": "CANCELLED",
            "previous_status": "RUNNING",
        }

    # -------------------------------------------------------------- internal: _restore_checkpoint_exclude
    def _restore_checkpoint_exclude(self, run_id: str) -> None:
        """resume 前从 workflow 定义取回 ``checkpoint_exclude``（M3）。

        resume / resume_async 走的是新引擎实例（API 层 ``_engine(request)`` 每请求新建），
        没有 start 阶段的 ``_checkpoint_exclude`` 赋值；不取回则 resume 后所有 checkpoint
        落盘（``_update_run_checkpoint`` / ``_finalize_run``）的 scrub 全失效——被排除的
        大 payload 会经节点镜像 ``ctx[node_id] = output`` 原样回流 checkpoint_json。

        未注册 / 定义里没声明清单 → 空清单（不 scrub，与旧行为一致，不抛）。
        """
        self._checkpoint_exclude = _resolve_checkpoint_exclude(self.db_path, run_id)

    # -------------------------------------------------------------- internal: _prepare_resume_ctx
    def _prepare_resume_ctx(
        self,
        *,
        run: dict[str, Any],
        nodes: list[WorkflowNode],
        human_input: dict[str, Any] | None,
        regenerate: bool,
    ) -> tuple[dict[str, Any], int]:
        """构造 resume 用的 ctx + start_index。

        抽离自 :meth:`resume`，供 :meth:`resume_async` 复用，保证两条路径（同步/异步）
        的 ctx 拼装、``human_input`` 合并、``regenerate_stage`` 标记写入、
        ``_skip_pending_node_rows`` 副作用口径完全一致。
        """
        ctx: dict[str, Any] = dict(run.get("checkpoint_json") or {})
        if run.get("chapter_id"):
            ctx.setdefault("chapter_id", run["chapter_id"])
        ctx.setdefault("human_input", {})
        if human_input is not None:
            existing = ctx.get("human_input") or {}
            if isinstance(existing, dict):
                existing.update(human_input)
            else:
                existing = human_input
            ctx["human_input"] = existing

        # 定位 current_node 在 nodes 列表中的 index。
        # 默认从 index+1 开始（正常推进）；regenerate=True 时从 index 本身重跑当前挂起节点。
        current = run.get("current_node")
        start_index = 0
        matched_index = -1
        for i, node in enumerate(nodes):
            if node.node_id == current:
                matched_index = i
                start_index = i + 1
                break

        # C-7（fail-closed）：checkpoint 里的 current_node 是一个「身份承诺」。节点改名 /
        # 迁移后定义里找不到它时，旧实现静默 fallback 到 start_index=0 ⇒ 从第一个节点
        # 重跑整条链（AI 节点重复烧调用、写节点重复落库），且零日志。这里显式拒绝
        # resume（run 保持 PAUSED，调用方可修正节点定义后重试）。
        # current_node 为 NULL 的 PAUSED run 是历史/损坏数据：没有可核对的节点身份，
        # 保持旧行为但要留 WARNING（既有竞态用例以 nodes=[] 构造该形态）。
        if current is not None and matched_index < 0:
            raise ValueError(
                f"workflow run {run['run_id']!r} checkpoint current_node={current!r} "
                f"not found in the supplied node list "
                f"(nodes={[n.node_id for n in nodes]!r}); refusing to resume from the beginning"
            )
        if current is None:
            log.warning(
                "resume run %s has no current_node in checkpoint; "
                "falling back to start_index=0 (legacy/corrupt PAUSED row)",
                run["run_id"],
            )

        if regenerate and matched_index >= 0:
            start_index = matched_index
            # 在 ctx 写入标记：让 pipeline 的 _resolve_stage_input 知道
            # 当前正在重跑哪个关，以便跳过自身 revisions 优先层
            ctx["regenerate_stage"] = current
            # regenerate 不收尾旧 PENDING 行——保留审计链（首次+重生成两条节点行）
        else:
            # 收尾旧的 PENDING 节点行（标记 SKIPPED），便于审计
            self._skip_pending_node_rows(run["run_id"], current)

        return ctx, start_index

    # -------------------------------------------------------------- internal: _run_nodes
    def _run_nodes(
        self,
        *,
        run_id: str,
        nodes: list[WorkflowNode],
        ctx: dict[str, Any],
        start_index: int,
    ) -> None:
        """顺序执行 nodes[start_index:]；处理 PauseRequested / 异常 / checkpoint 落盘。"""
        for idx in range(start_index, len(nodes)):
            node = nodes[idx]

            # 协作式取消探针 1（节点开始前）：run 已 CANCELLED → 把当前节点标
            # CANCELLED（不写 output）、剩余节点不再 insert、run 收尾 CANCELLED、
            # 正常 return（不抛错）。LLM 调用若已在跑，让它自然结束结果丢弃即可。
            if _fetch_run_status(self.db_path, run_id) == "CANCELLED":
                self._finalize_run(
                    run_id, status="CANCELLED", ctx=ctx, current_node=None
                )
                log.info(
                    "workflow run %s cancelled before node %s (start probe)",
                    run_id, node.node_id,
                )
                return

            node_run_id = self._insert_node_row(run_id, node, ctx)
            t0 = time.monotonic()

            # 注入当前节点 run_id 与 node_run_id 进 ctx（便于 AI 节点 fn 内部传给 run_agent）
            ctx["run_id"] = run_id
            ctx["_current_node_run_id"] = node_run_id
            ctx["_current_node_id"] = node.node_id

            try:
                output = node.fn(ctx)
            except PauseRequested as exc:
                # Human 节点挂起：节点行 PENDING、run PAUSED、checkpoint 落盘
                latency = int((time.monotonic() - t0) * 1000)
                payload = exc.payload if isinstance(exc.payload, dict) else {"payload": exc.payload}
                ctx[node.node_id] = {"__pause_payload__": payload}
                dump_err = self._update_node_row(
                    node_run_id,
                    status="PENDING",
                    output=ctx[node.node_id],
                    latency_ms=latency,
                    error=None,
                )
                if dump_err is not None:
                    # C-4：pause payload 也来自外部（Human 节点可返回任意对象）。
                    # 兜底后节点行已被改判 FAILED；run 必须走终态，不能停在 PAUSED
                    # 让一个无法恢复的 checkpoint 继续可 resume。
                    self._finalize_run(
                        run_id,
                        status="FAILED",
                        ctx=ctx,
                        current_node=node.node_id,
                        error=f"pause payload not JSON-serializable: {dump_err}",
                    )
                    log.error(
                        "workflow run %s pause payload at node %s not JSON-serializable; "
                        "finalized as FAILED",
                        run_id, node.node_id,
                    )
                    return
                self._finalize_run(run_id, status="PAUSED", ctx=ctx, current_node=node.node_id)
                log.info("workflow run %s paused at node %s", run_id, node.node_id)
                return
            except BaseException as exc:  # noqa: BLE001
                # 节点异常：节点行 FAILED、run FAILED
                latency = int((time.monotonic() - t0) * 1000)
                self._update_node_row(
                    node_run_id,
                    status="FAILED",
                    output=None,
                    latency_ms=latency,
                    error=f"{type(exc).__name__}: {exc}",
                )
                self._finalize_run(run_id, status="FAILED", ctx=ctx, current_node=node.node_id, error=str(exc))
                log.warning("workflow run %s failed at node %s: %s", run_id, node.node_id, exc)
                return

            # 节点成功：合并输出进 ctx
            if output is None:
                output = {}
            latency = int((time.monotonic() - t0) * 1000)
            if not isinstance(output, Mapping):
                # F9（2026-11-28）：``ctx.update(<非 Mapping>)`` 会抛 TypeError/ValueError，
                # 而该异常发生在节点 try 之外 ⇒ 外溢到 ``_run_nodes_safe`` ⇒ 节点行
                # COMPLETED、run 永久 RUNNING。非 Mapping 输出按节点失败处理。
                err = f"node output must be a mapping, got {type(output).__name__}"
                self._update_node_row(
                    node_run_id, status="FAILED", output=None, latency_ms=latency, error=err
                )
                self._finalize_run(
                    run_id, status="FAILED", ctx=ctx, current_node=node.node_id, error=err
                )
                log.error(
                    "workflow run %s node %s %s; finalized as FAILED",
                    run_id, node.node_id, err,
                )
                return
            # 即便最终被取消，节点 fn 仍可能已调过 LLM 拿到产出——探针 2 在
            # checkpoint 前丢弃该 output；此处先把 output 暂存 ctx 但不写
            # workflow_runs.checkpoint_json（探针 2 命中时跳过 _update_run_checkpoint）。
            # 保留 ctx 是为 COMPLETED 路径写 checkpoint 时不丢上下文。
            ctx[node.node_id] = output
            ctx.update(output)  # 顶层 key 直接 merge，便于跨节点引用

            # 协作式取消探针 2（checkpoint 前）：run 已 CANCELLED → 节点标
            # FAILED（携带 error='cancelled by user' 区分真实失败）+ 丢弃
            # output（不写 output_json、不推进下游、不写 checkpoint）、run 收尾
            # CANCELLED、return。COMPLETED 路径不命中此分支时按既有口径写
            # COMPLETED + checkpoint。
            #
            # 节点行用 FAILED 而非 CANCELLED：workflow_run_nodes.status CHECK
            # 仅含 PENDING/RUNNING/COMPLETED/FAILED/SKIPPED（0001_init.sql L407），
            # 扩枚举需重建表会破坏 ai_call_logs FK 引用（FK 指向 wfrn 表名，
            # SQLite ALTER TABLE RENAME 不更新 FK 引用的表名），代价高于节点行
            # 复用 FAILED。error 字段足以在审计时区分「真失败」与「用户取消」。
            if _fetch_run_status(self.db_path, run_id) == "CANCELLED":
                self._update_node_row(
                    node_run_id,
                    status="FAILED",
                    output=None,
                    latency_ms=latency,
                    error="cancelled by user",
                )
                self._finalize_run(
                    run_id, status="CANCELLED", ctx=ctx, current_node=node.node_id
                )
                log.info(
                    "workflow run %s cancelled after node %s (checkpoint probe)",
                    run_id, node.node_id,
                )
                return

            dump_err = self._update_node_row(
                node_run_id,
                status="COMPLETED",
                output=output,
                latency_ms=latency,
                error=None,
            )
            if dump_err is not None:
                # C-4：成功路径上 output_json 落盘失败 ⇒ 节点行已被 _update_node_row
                # 改判 FAILED；run 必须显式收尾为 FAILED，否则永久 RUNNING。
                self._finalize_run(
                    run_id,
                    status="FAILED",
                    ctx=ctx,
                    current_node=node.node_id,
                    error=f"node {node.node_id} output not JSON-serializable: {dump_err}",
                )
                log.error(
                    "workflow run %s node %s output not JSON-serializable; finalized as FAILED",
                    run_id, node.node_id,
                )
                return

            # 每节点完成后写 checkpoint + 更新 current_node（崩溃可恢复）
            checkpoint_err = self._update_run_checkpoint(run_id, ctx, current_node=node.node_id)
            if checkpoint_err is not None:
                # C-4：ctx 里混入不可序列化值时 checkpoint 落不了盘 ⇒ 节点行改判
                # FAILED（不保留「成功但无可恢复点」的假象）并显式收尾 run。
                self._update_node_row(
                    node_run_id,
                    status="FAILED",
                    output=None,
                    latency_ms=latency,
                    error=f"checkpoint not JSON-serializable: {checkpoint_err}",
                )
                self._finalize_run(
                    run_id,
                    status="FAILED",
                    ctx=ctx,
                    current_node=node.node_id,
                    error=f"checkpoint not JSON-serializable: {checkpoint_err}",
                )
                log.error(
                    "workflow run %s checkpoint after node %s not JSON-serializable; "
                    "finalized as FAILED",
                    run_id, node.node_id,
                )
                return

            # S4（2026-11-25）：累计 token 用量保护。此刻节点已 COMPLETED 且
            # checkpoint 已落盘 ⇒ 超限置 PAUSED（不是 FAILED），resume 从**下一节点**
            # 继续（current_node=本节点、其行 COMPLETED），已完成节点不重跑。
            # payload 落 ctx 顶层（不是节点镜像，避免污染节点 output_json），
            # API 的 _extract_pause_payload 优先读顶层键。
            budget_pause = maybe_token_budget_pause(
                self.db_path,
                ctx,
                run_id=run_id,
                chapter_id=ctx.get("chapter_id"),
                node=node,
                next_node_id=(nodes[idx + 1].node_id if idx + 1 < len(nodes) else None),
            )
            if budget_pause is not None:
                ctx[PAUSE_PAYLOAD_KEY] = budget_pause
                self._finalize_run(
                    run_id,
                    status="PAUSED",
                    ctx=ctx,
                    current_node=node.node_id,
                    error=(
                        "token budget exceeded: "
                        f"{budget_pause['used_effective_tokens']}"
                        f"/{budget_pause['budget_tokens']}"
                    ),
                )
                log.info(
                    "workflow run %s paused at node %s: token budget exceeded",
                    run_id,
                    node.node_id,
                )
                return

        # 全部节点完成 → COMPLETED（_finalize_run 不会覆盖 CANCELLED——status
        # 在终态集合里走 L665 同分支；防御性断言此时 run 必非终态）。
        self._finalize_run(run_id, status="COMPLETED", ctx=ctx, current_node=None)
        # V3.9 检修：run 收官此前无任何 INFO 日志（PAUSED / FAILED / CANCELLED 都有），
        # 排障只能翻 DB。耗时用现成字段——节点行 latency_ms 求和（resume 场景含
        # 此前已完成的节点）。查询失败不影响收尾。
        try:
            conn = get_connection(self.db_path)
            try:
                row = conn.execute(
                    """
                    SELECT w.name AS workflow_name,
                           COUNT(n.node_run_id) AS node_count,
                           COALESCE(SUM(n.latency_ms), 0) AS total_ms
                    FROM workflow_runs r
                    LEFT JOIN workflows w ON w.workflow_id = r.workflow_id
                    LEFT JOIN workflow_run_nodes n ON n.run_id = r.run_id
                    WHERE r.run_id = ?
                    GROUP BY r.run_id
                    """,
                    (run_id,),
                ).fetchone()
            finally:
                conn.close()
            log.info(
                "workflow run %s COMPLETED: workflow=%s nodes=%s elapsed_ms=%s",
                run_id,
                row["workflow_name"] if row else None,
                row["node_count"] if row else 0,
                row["total_ms"] if row else 0,
            )
        except Exception as exc:  # noqa: BLE001 —— 日志失败不得影响收尾
            log.debug("completed-log query failed for run %s: %s", run_id, exc)

    # -------------------------------------------------------------- internal: DB helpers
    def _insert_node_row(
        self,
        run_id: str,
        node: WorkflowNode,
        ctx: dict[str, Any],
    ) -> str:
        node_run_id = new_id("wfrn")
        started_at = now_iso()
        agent_id = _get_agent_id(get_connection(self.db_path), node.agent_name) if node.agent_name else None
        # 把传入 ctx 序列化进 input_json（注意：避开 mock_providers 以防超长，仅写关键 key）
        input_payload = {
            "chapter_id": ctx.get("chapter_id"),
            "human_input": ctx.get("human_input"),
            "available_keys": sorted([k for k in ctx.keys() if k != "mock_providers"]),
        }
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO workflow_run_nodes
                    (node_run_id, run_id, node_id, agent_id, status,
                     input_json, output_json, prompt_version, model_id,
                     token_usage_json, latency_ms, error, started_at, ended_at)
                VALUES (?, ?, ?, ?, 'RUNNING', ?, NULL, NULL, NULL, NULL, NULL, NULL, ?, NULL)
                """,
                (
                    node_run_id,
                    run_id,
                    node.node_id,
                    agent_id,
                    _dump_json(input_payload),
                    started_at,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return node_run_id

    def _update_node_row(
        self,
        node_run_id: str,
        *,
        status: str,
        output: dict[str, Any] | None,
        latency_ms: int,
        error: str | None,
    ) -> str | None:
        """更新节点行；返回**序列化失败描述**（成功为 ``None``）。

        C-4：节点产出可能含不可 JSON 序列化对象（``object()`` / 自定义类型）。旧实现
        在成功路径上让 ``json.dumps`` 的 ``TypeError`` 穿出 ``_run_nodes`` ⇒ run 行
        永远 RUNNING、无终态 ⇒ 该章被活跃 run 守卫卡死。这里兜底为 ``repr`` 截断内容
        落 ``output_json``，同时把节点行改判 **FAILED**（兜底内容不得伪装成成功产出），
        并把错误描述返回给调用方以收尾 run。``error`` 列同样带上 repr 片段便于审计。
        """
        output_json: str | None = None
        dump_err: str | None = None
        if output is not None:
            output_json, dump_err = _dump_json_safe(output)
        if dump_err is not None:
            status = "FAILED"
            error = _merge_error(error, f"node output not JSON-serializable: {dump_err}")
            log.error(
                "workflow_run_nodes %s output is not JSON-serializable: %s",
                node_run_id,
                dump_err,
            )
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                """
                UPDATE workflow_run_nodes
                SET status = ?, output_json = ?, latency_ms = ?, error = ?, ended_at = ?
                WHERE node_run_id = ?
                """,
                (status, output_json, latency_ms, error, now_iso(), node_run_id),
            )
            conn.commit()
        finally:
            conn.close()
        return dump_err

    def _update_run_checkpoint(
        self,
        run_id: str,
        ctx: dict[str, Any],
        *,
        current_node: str,
    ) -> str | None:
        """每节点完成后落 checkpoint；返回序列化失败描述（成功为 ``None``）。

        C-4：``_cap_checkpoint_payload`` 只对「体积」兜底，序列化失败是原样返回；
        旧实现随后的 ``_dump_json(capped)`` 会抛 ``TypeError`` ⇒ run 永久 RUNNING。
        这里改为 ``repr`` 截断兜底落盘并返回错误，由 ``_run_nodes`` 收尾为 FAILED。
        """
        scrubbed = _scrub_ctx_for_checkpoint(ctx, getattr(self, "_checkpoint_exclude", None))
        capped, truncated_n = _cap_checkpoint_payload(scrubbed)
        if truncated_n:
            log.debug(
                "checkpoint capped for run %s: %d top-level values truncated",
                run_id, truncated_n,
            )
        checkpoint_json, dump_err = _dump_json_safe(capped)
        if dump_err is not None:
            log.error(
                "checkpoint for run %s is not JSON-serializable: %s", run_id, dump_err
            )
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                """
                UPDATE workflow_runs
                SET checkpoint_json = ?, current_node = ?
                WHERE run_id = ?
                """,
                (checkpoint_json, current_node, run_id),
            )
            conn.commit()
        finally:
            conn.close()
        return dump_err

    def _ensure_chapter_free_for_resume(self, run: dict[str, Any]) -> None:
        """resume 前置：同 chapter 是否已被别的 RUNNING/PENDING run 占用；占用 → 抛
        :class:`WorkflowRunConflict`（API 映射 409）。

        为什么在引擎里也守一道（API 层 ``resume_run`` 已有同语义守卫）：
        1. 不经 HTTP 的调用方（auto_revise 回路 / 脚本 / 测试直接 ``engine.resume``）
           没有 API 层守卫，出错时只能拿到 ``sqlite3.IntegrityError``；
        2. 放在 :meth:`_prepare_resume_ctx` **之前**，让「预检就能判定的冲突」不留副作用
           （该函数会把上一次的 PENDING 节点行收尾为 SKIPPED）。
        本函数是读操作，**不构成互斥保证**——真正的权威判定是
        :meth:`_mark_run_running` 里 0017 部分唯一索引的那次 UPDATE。
        """
        chapter_id = run.get("chapter_id")
        if not chapter_id:
            return
        conn = get_connection(self.db_path)
        try:
            active = _find_active_run_for_chapter(
                conn, chapter_id=chapter_id, exclude_run_id=run.get("run_id")
            )
        finally:
            conn.close()
        if active is not None:
            raise WorkflowRunConflict(
                _active_run_conflict_message(chapter_id, active, verb="resuming this run")
            )

    def _mark_run_running(self, run_id: str, chapter_id: str | None = None) -> None:
        """resume 接受后把 run 行置回 RUNNING（清 ended_at；error 留待终态覆盖）。

        同步时代 resume 执行期间行一直标 PAUSED（端点阻塞无人察觉）；异步化后
        轮询方依赖 status 区分「已暂停待审批」与「恢复执行中」，必须翻转。

        本 UPDATE 是 0017 部分唯一索引 ``idx_workflow_runs_active`` 的唯一落点，因此
        **是「同 chapter 至多一条 RUNNING/PENDING」的权威判定**；预检
        （:meth:`_ensure_chapter_free_for_resume`）与本次 UPDATE 之间存在窗口，调用方在
        预检后要拼 ctx / 读 checkpoint（毫秒~秒级），期间别的 run 可能已在同 chapter 落库
        （实机 2026-09-18：auto_revise 回路 daemon 线程启动 write 子 run 落在该窗口内，
        UPDATE 被索引拒绝，``sqlite3.IntegrityError`` 外溢成 HTTP 500）。故此处把索引拒绝
        转为 :class:`WorkflowRunConflict`（409 语义），与 ``start_with_nodes`` 的 INSERT
        路径同口径；非该索引的 IntegrityError 原样抛出（不掩盖别的约束缺陷）。

        C-3（TOCTOU）：UPDATE 带 ``AND status = 'PAUSED'``。resume 的 PAUSED 前置校验是
        check-then-act——同一条 run 的两个并发 resume 都会读到 PAUSED，若 UPDATE 只按
        run_id 匹配，二者会先后把它翻成 RUNNING 并双双进入 ``_run_nodes``（重复 AI 调用 /
        重复写库）。带上状态条件后，第二条 UPDATE 的 ``rowcount == 0`` ⇒ 抛
        :class:`WorkflowRunConflict`。该条件与唯一索引是**两条正交的冲突来源**，互不替代。
        """
        conn = get_connection(self.db_path)
        try:
            try:
                cur = conn.execute(
                    "UPDATE workflow_runs SET status = 'RUNNING', ended_at = NULL "
                    "WHERE run_id = ? AND status = 'PAUSED'",
                    (run_id,),
                )
                if cur.rowcount == 0:
                    # C-3 乐观守卫：状态已不是 PAUSED（并发 resume 已胜出 / run 已终态）。
                    # 不改写、不覆盖，按冲突语义抛出；run 当前状态原样保留。
                    row = conn.execute(
                        "SELECT status FROM workflow_runs WHERE run_id = ?", (run_id,)
                    ).fetchone()
                    current = row["status"] if row is not None else None
                    try:
                        conn.rollback()
                    except sqlite3.Error:  # pragma: no cover —— 连接已坏时仍给业务异常
                        pass
                    raise WorkflowRunConflict(
                        f"workflow run {run_id!r} is not resumable: expected status "
                        f"'PAUSED', found {current!r}; another resume may already be in progress"
                    )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                try:
                    conn.rollback()
                except sqlite3.Error:  # pragma: no cover —— 连接已坏时仍要给出业务异常
                    pass
                msg = str(exc)
                if "workflow_runs.chapter_id" not in msg and "UNIQUE" not in msg.upper():
                    raise
                # 冲突来源：rollback 后同一连接上重查（不再新开连接，避免嵌套写路径）。
                # 查不到（对方已收尾）时消息退化为无细节短句。
                active = (
                    _find_active_run_for_chapter(
                        conn, chapter_id=chapter_id, exclude_run_id=run_id
                    )
                    if chapter_id
                    else None
                )
                raise WorkflowRunConflict(
                    _active_run_conflict_message(chapter_id, active, verb="resuming this run")
                ) from exc
        finally:
            conn.close()

    def _finalize_run(
        self,
        run_id: str,
        *,
        status: str,
        ctx: dict[str, Any] | None,
        current_node: str | None,
        error: str | None = None,
    ) -> None:
        """把 run 收尾到 ``status``（COMPLETED / FAILED / CANCELLED / PAUSED）。

        C-4：checkpoint 序列化必须由本方法自己兜底——它是失败收尾的最后一道，若它
        自己因 ``json.dumps`` 抛错，run 就再也到不了终态。兜底内容（``repr`` 截断）
        落 checkpoint 并把原因追加进 ``error``，不改变调用方要求的终态。

        C-13：**实际写入的终态** ∈ {FAILED, CANCELLED} 时，把该 run 遗留的
        ``proposed`` / ``validated`` state_delta 置为 ``superseded``（复用既有闭集取值，
        不新增枚举、不 DELETE——保留审计与 FK 语义）。必须按实际终态判定：PAUSED
        分支在取消竞态中会实际落成 CANCELLED，而形参仍是 PAUSED。
        """
        scrubbed = _scrub_ctx_for_checkpoint(ctx or {}, getattr(self, "_checkpoint_exclude", None))
        # PAUSED 落盘不截断（人工审阅 resume 需要全量 ctx）；其余终态做软上限
        if status == "PAUSED":
            capped, truncated_n = scrubbed, 0
        else:
            capped, truncated_n = _cap_checkpoint_payload(scrubbed)
        if truncated_n:
            log.debug(
                "final checkpoint capped for run %s (%s): %d values truncated",
                run_id, status, truncated_n,
            )
        checkpoint_json, checkpoint_dump_err = _dump_json_safe(capped)
        if checkpoint_dump_err is not None:
            log.error(
                "final checkpoint for run %s (%s) is not JSON-serializable: %s",
                run_id, status, checkpoint_dump_err,
            )
            error = _merge_error(
                error, f"checkpoint not JSON-serializable: {checkpoint_dump_err}"
            )
        conn = get_connection(self.db_path)
        try:
            # 实际落库的终态（None = 本次未改写；PAUSED → CANCELLED 竞态兜底会改写）
            actual_terminal: str | None = None
            if status == "CANCELLED":
                # CANCELLED 收尾无守卫：cancel_run 已置 CANCELLED + ended_at，此处
                # 幂等重写（status=CANCELLED / ended_at=now / checkpoint 落盘）无害。
                conn.execute(
                    """
                    UPDATE workflow_runs
                    SET status = ?, ended_at = ?, checkpoint_json = ?, current_node = ?, error = ?
                    WHERE run_id = ?
                    """,
                    (status, now_iso(), checkpoint_json, current_node, error, run_id),
                )
                actual_terminal = "CANCELLED"
            elif status in ("COMPLETED", "FAILED"):
                # 守卫：WHERE status='RUNNING'。场景——节点 fn 完成（或抛异常）后
                # _update_node_row / _update_run_checkpoint 之间的 5-20ms 窗口内，
                # cancel_run 已把 run 翻 CANCELLED 并返回 200。若此处无守卫，
                # 本 UPDATE 会把 CANCELLED 覆盖回 COMPLETED/FAILED，取消契约被击穿。
                # resume 路径已先 _mark_run_running 翻 RUNNING，不受影响；PAUSED
                # 走 else 分支不动。
                # rowcount=0 → run 已被外部置 CANCELLED，cancel_run 已写 ended_at，
                # 此处不写 ended_at 覆盖、静默跳过收尾；debug 日志便于审计。
                cur = conn.execute(
                    """
                    UPDATE workflow_runs
                    SET status = ?, ended_at = ?, checkpoint_json = ?, current_node = ?, error = ?
                    WHERE run_id = ? AND status = 'RUNNING'
                    """,
                    (status, now_iso(), checkpoint_json, current_node, error, run_id),
                )
                if cur.rowcount == 0:
                    row = conn.execute(
                        "SELECT status FROM workflow_runs WHERE run_id = ?", (run_id,)
                    ).fetchone()
                    current = row["status"] if row is not None else None
                    if current == "CANCELLED":
                        # run 确实已被 cancel_run 收尾为 CANCELLED ⇒ delta 清理按
                        # 实际终态走（C-13 的「别用形参」）。
                        actual_terminal = "CANCELLED"
                    log.debug(
                        "_finalize_run skip: run %s status=%r (already not RUNNING); "
                        "likely cancelled during finalize window",
                        run_id, status,
                    )
                else:
                    actual_terminal = status
            else:  # PAUSED: 保留 ended_at = NULL（仍可 resume）
                # 守卫：WHERE status='RUNNING'（M1）。场景——用户 cancel_run（200
                # CANCELLED）之后 Human 节点才抛 PauseRequested（节点 fn 执行窗口内
                # 取消），若无守卫本 UPDATE 会把 CANCELLED 覆盖回 PAUSED 且 ended_at
                # 保持 NULL：取消被静默回滚、可被 resume 续跑。
                # rowcount=0 → 读当前状态：CANCELLED 时按 CANCELLED 语义收尾
                # （字段口径与上面的 CANCELLED 分支一致，含 ended_at）；其它终态
                # （FAILED / COMPLETED）不覆盖，静默跳过。
                cur = conn.execute(
                    """
                    UPDATE workflow_runs
                    SET status = ?, checkpoint_json = ?, current_node = ?, error = ?
                    WHERE run_id = ? AND status = 'RUNNING'
                    """,
                    (status, checkpoint_json, current_node, error, run_id),
                )
                if cur.rowcount == 0:
                    row = conn.execute(
                        "SELECT status FROM workflow_runs WHERE run_id = ?", (run_id,)
                    ).fetchone()
                    current = row["status"] if row is not None else None
                    if current == "CANCELLED":
                        cancelled_capped, _ = _cap_checkpoint_payload(scrubbed)
                        cancelled_json, cancelled_err = _dump_json_safe(cancelled_capped)
                        cancelled_error = error
                        if cancelled_err is not None:
                            log.error(
                                "cancelled checkpoint for run %s is not JSON-serializable: %s",
                                run_id, cancelled_err,
                            )
                            cancelled_error = _merge_error(
                                error,
                                f"checkpoint not JSON-serializable: {cancelled_err}",
                            )
                        conn.execute(
                            """
                            UPDATE workflow_runs
                            SET status = ?, ended_at = ?, checkpoint_json = ?, current_node = ?, error = ?
                            WHERE run_id = ?
                            """,
                            (
                                "CANCELLED",
                                now_iso(),
                                cancelled_json,
                                current_node,
                                cancelled_error,
                                run_id,
                            ),
                        )
                        actual_terminal = "CANCELLED"
                        log.info(
                            "_finalize_run: run %s cancelled during pause window; "
                            "finalized as CANCELLED (current_node=%s)",
                            run_id, current_node,
                        )
                        # M1-a（对抗审查）：竞态兜底与正常 cancel 的节点行口径对齐——
                        # Human 节点行已由 PauseRequested 处理落 PENDING（携带 pause
                        # payload）；取消既然胜出，按 engine 正常取消路径同款口径标
                        # FAILED + error='cancelled by user' + 丢弃 output，避免
                        # CANCELLED run 永久挂 PENDING 节点的审计/UI 噪声。
                        # 注意：必须复用本方法的事务连接——另开连接会与 conn#1 的
                        # 未提交写形成 WAL 单写者 busy（实测 database is locked）。
                        node_run_id = (ctx or {}).get("_current_node_run_id")
                        if node_run_id:
                            conn.execute(
                                """
                                UPDATE workflow_run_nodes
                                SET status = 'FAILED', output_json = NULL,
                                    error = 'cancelled by user', ended_at = ?
                                WHERE node_run_id = ?
                                """,
                                (now_iso(), node_run_id),
                            )
                    else:
                        log.debug(
                            "_finalize_run skip: run %s status=%r (not RUNNING); pause not applied",
                            run_id, current,
                        )
            # C-13：失败 / 取消的 run 不再可能走 commit，遗留 delta 归 superseded。
            # 与终态写在同一事务里（复用本连接），避免「run 已终态、delta 仍 proposed」。
            if actual_terminal in ("FAILED", "CANCELLED"):
                delta_cur = conn.execute(
                    """
                    UPDATE state_deltas
                    SET status = 'superseded'
                    WHERE workflow_run_id = ? AND status IN ('proposed', 'validated')
                    """,
                    (run_id,),
                )
                if delta_cur.rowcount:
                    log.info(
                        "_finalize_run: run %s terminal=%s; superseded %d stale state_deltas",
                        run_id, actual_terminal, delta_cur.rowcount,
                    )
            conn.commit()
        finally:
            conn.close()

    def _skip_pending_node_rows(self, run_id: str, current_node: str | None) -> None:
        """resume 时把上一次的 PENDING 行收尾为 SKIPPED，便于审计。"""
        if not current_node:
            return
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                """
                UPDATE workflow_run_nodes
                SET status = 'SKIPPED', ended_at = ?, error = 'resumed'
                WHERE run_id = ? AND node_id = ? AND status = 'PENDING'
                """,
                (now_iso(), run_id, current_node),
            )
            conn.commit()
        finally:
            conn.close()


__all__ = [
    "WorkflowEngine",
    "WorkflowNode",
    "PauseRequested",
    "recover_interrupted_runs",
    "current_instance_id",
    "_fetch_run_status",
    "_resolve_checkpoint_exclude",
    "_cap_checkpoint_payload",
    "_CHECKPOINT_MAX_BYTES",
    "_CHECKPOINT_TRUNCATED_KEY",
]
