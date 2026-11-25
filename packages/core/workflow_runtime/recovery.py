"""Run 状态探针与启动自愈（2026-11-25 从 ``engine.py`` 拆出）。

搬运范围（零行为变更，``engine.py`` 门面 re-export 保 patch 契约）：

* :func:`_fetch_run_status` —— 协作式取消的 DB 状态探针；
* :func:`_find_active_run_for_chapter` —— 0017 部分唯一索引的业务侧镜像（只读）；
* :func:`_active_run_conflict_message` —— 409 文案；
* :func:`recover_interrupted_runs` —— 启动自愈（F6 实例归属 + C-13/C-4 收尾口径）。

⚠️ ``tests/workflow/test_engine_cancel.py`` 对门面 ``engine._fetch_run_status`` 做了
``monkeypatch.setattr``；引擎内部调用点写的是**裸名**（模块全局查找），故只要
``engine.py`` 保留同名绑定（``from .recovery import _fetch_run_status``）即不受影响。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from packages.core.db import get_connection
from packages.core.ids import now_iso
from packages.core.logging_config import get_logger

log = get_logger("novelos.workflow_runtime")


def _fetch_run_status(db_path: str | Path, run_id: str) -> str | None:
    """单行 SELECT workflow_runs.status；run 不存在 → None。

    协作式取消的探针：节点循环开始前 / checkpoint 前各调一次，确认 run
    是否已被外部置为 CANCELLED。轻量、无锁；SQLite 跨线程由 WAL + busy_timeout
    保证。返回的 status 是 DB 权威值——内存里持有的旧快照不可信。
    """
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT status FROM workflow_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
    finally:
        conn.close()
    return row["status"] if row else None


def _find_active_run_for_chapter(
    conn: sqlite3.Connection,
    *,
    chapter_id: str,
    exclude_run_id: str | None = None,
) -> dict[str, Any] | None:
    """同 chapter 下是否存在其他 RUNNING/PENDING 的活跃 run（0017 部分唯一索引的业务侧镜像）。

    语义词源 = ``idx_workflow_runs_active``：
    ``WHERE status IN ('RUNNING','PENDING') AND chapter_id IS NOT NULL``；
    ``exclude_run_id`` 供 resume 排除自身（自身此时必为 PAUSED，不受 WHERE 命中）。

    **只用于给出冲突来源的可读消息**——本函数是读操作，与紧随其后的
    :meth:`WorkflowEngine._mark_run_running` UPDATE 之间存在窗口，权威约束始终在索引。
    """
    if exclude_run_id:
        row = conn.execute(
            """
            SELECT run_id, status FROM workflow_runs
            WHERE chapter_id = ? AND run_id != ? AND status IN ('RUNNING', 'PENDING')
            ORDER BY started_at DESC
            LIMIT 1
            """,
            (chapter_id, exclude_run_id),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT run_id, status FROM workflow_runs
            WHERE chapter_id = ? AND status IN ('RUNNING', 'PENDING')
            ORDER BY started_at DESC
            LIMIT 1
            """,
            (chapter_id,),
        ).fetchone()
    if row is None:
        return None
    return {"run_id": row["run_id"], "status": row["status"]}


def _active_run_conflict_message(
    chapter_id: str | None,
    active: dict[str, Any] | None,
    *,
    verb: str,
) -> str:
    """活跃 run 冲突的统一文案（``WorkflowRunConflict`` → HTTP 409 detail）。

    ``verb`` 是动作短语（``"starting a new one"`` / ``"resuming this run"``），
    与 API 层既有 409 detail 同形，客户端可用同一口径识别；``active`` 为空
    （异常路径下查不到冲突行）时退化为无细节的短句。
    """
    if active is None:
        return f"chapter {chapter_id!r} already has an active workflow run"
    return (
        f"chapter {chapter_id!r} already has an active workflow run "
        f"(run_id={active['run_id']!r}, status={active['status']!r}); "
        f"wait for it to reach a terminal state before {verb}"
    )


# ---------------------------------------------------------------------------
# Startup self-healing: 工作线程只活在进程内，进程重启后 DB 中残留的 RUNNING
# run 必为孤儿（永不推进），且会触发 409 唯一索引阻断同 chapter 的新 run。
# 单进程部署下，启动瞬间不可能存在真正还在跑的 RUNNING run → 一律按中断
# 收尾为 FAILED；PAUSED 不动（合法持久状态，等待人工 resume）。
# 此外，对历史已 FAILED/CANCELLED 但节点行仍 RUNNING/PENDING 的孤儿节点
# （run 收尾时漏掉节点行的产物），启动时一并清扫为 FAILED，避免永远推进。
# ---------------------------------------------------------------------------


def recover_interrupted_runs(
    db_path: Path | str, instance_id: str | None = None
) -> list[str]:
    """启动时把「本实例 + 0026 前旧行」残留的 ``status='RUNNING'`` run 收尾为 FAILED。

    收尾范围（F6）：``instance_id = ? OR instance_id IS NULL``——只清本实例的 run 与
    ``instance_id IS NULL`` 的历史行（0026 之前无归属标记，保持旧语义一次性收敛）。
    他实例（别的服务进程）正在跑的 run 绝不动：旧实现无差别清剿全部 RUNNING，
    实例 B 启动会把实例 A 在跑的 run 置 FAILED（m1_long_run 历史事故）。
    ``instance_id=None``（不传参的旧调用形态）语义退化为「只收 NULL 旧行」。

    收尾口径：
    - run 行：``status='FAILED'``, ``error='interrupted: service restart killed worker thread'``,
      ``ended_at=<UTC now ISO>``。
    - 该 run 下仍处于 ``RUNNING`` / ``PENDING`` 的节点行：``status='FAILED'``,
      ``error='interrupted by restart'``, ``ended_at=<UTC now ISO>``（已
      ``COMPLETED`` / ``FAILED`` / ``SKIPPED`` 的节点行保留原状，便于审计）。
    - 该 run 遗留的 ``proposed`` / ``validated`` state_delta：``status='superseded'``
      （C-13；run 已 FAILED 不可能再 commit，保留行不 DELETE）。
    - 孤儿节点清扫：run 已处于 ``FAILED`` / ``CANCELLED`` 终态（同受 instance_id 归属
      过滤）、但其下节点行仍为 ``RUNNING`` / ``PENDING`` 的僵尸节点，一并收尾为
      FAILED（口径同上）。这类残留通常源于历史 bug：run 收尾逻辑漏掉节点行；不处理
      会一直阻塞唯一索引、产生永远推进的孤儿。
      ``PAUSED`` run 的 ``PENDING`` 节点行是合法的人工审阅等待状态，绝不动；
      ``COMPLETED`` run 的 ``RUNNING`` 节点行视为矛盾数据，本次也不扫。
    - PAUSED / COMPLETED run 本身不动。

    返回受影响 run_id 列表（便于日志）；无受影响返回 ``[]``；任何异常
    ``log.warning`` 不抛——启动不能被它阻断。
    """
    db_path = str(Path(db_path).resolve()) if not str(db_path).startswith(":memory:") else str(db_path)
    conn = get_connection(db_path)
    try:
        # 归属范围：本实例的 run + 0026 前的 NULL 旧行（instance_id = NULL 在 SQL 中
        # 恒为 UNKNOWN，故 NULL 入参只命中 IS NULL 分支）。
        scope_sql = "(instance_id = ? OR instance_id IS NULL)"

        # 1) 找出范围内所有 RUNNING run_id（用于更新节点行 + 返回）
        rows = conn.execute(
            f"SELECT run_id FROM workflow_runs WHERE status = 'RUNNING' AND {scope_sql}",
            (instance_id,),
        ).fetchall()
        run_ids: list[str] = [row["run_id"] for row in rows]
        now = now_iso()

        # 2) 收尾 RUNNING run 行（若有范围内 RUNNING run）
        if run_ids:
            conn.execute(
                f"""
                UPDATE workflow_runs
                SET status = 'FAILED',
                    error = 'interrupted: service restart killed worker thread',
                    ended_at = ?
                WHERE status = 'RUNNING' AND {scope_sql}
                """,
                (now, instance_id),
            )
            # 3) 收尾这些 run 下仍处于 RUNNING/PENDING 的节点行
            placeholders = ",".join("?" for _ in run_ids)
            conn.execute(
                f"""
                UPDATE workflow_run_nodes
                SET status = 'FAILED',
                    error = 'interrupted by restart',
                    ended_at = ?
                WHERE run_id IN ({placeholders})
                  AND status IN ('RUNNING', 'PENDING')
                """,
                (now, *run_ids),
            )
            # 3b) C-13：这些 run 已被收尾为 FAILED、不再可能走 chapter_commit ⇒
            # 遗留的 proposed/validated delta 归 superseded（不 DELETE，保留审计/FK；
            # applied / rejected / superseded 不动）。与上面同一连接同一事务。
            delta_cur = conn.execute(
                f"""
                UPDATE state_deltas
                SET status = 'superseded'
                WHERE workflow_run_id IN ({placeholders})
                  AND status IN ('proposed', 'validated')
                """,
                (*run_ids,),
            )
            if delta_cur.rowcount:
                log.info(
                    "recover_interrupted_runs: 收尾 %d 条遗留 pending state_deltas",
                    delta_cur.rowcount,
                )

        # 4) 孤儿节点清扫：run 已 FAILED/CANCELLED 终态、但节点行仍
        # RUNNING/PENDING 的僵尸节点一并收尾。典型产物是历史已 FAILED 但
        # 当时漏掉节点行的 run（生产库中那条 scene_planner 永远 RUNNING 的
        # wfrn_fbc58dda2a70）。当前范围内 RUNNING run 收尾后其下节点由步骤 3
        # 处理，步骤 4 对那些行是幂等空操作；放在最末确保即使无 RUNNING
        # run（启动时只有终态残留）也照样执行。PAUSED 不扫，COMPLETED 不扫；
        # 归属范围同上（他实例的终态 run 下的节点行同样不动）。
        cur = conn.execute(
            f"""
            UPDATE workflow_run_nodes
            SET status = 'FAILED',
                error = 'interrupted by restart',
                ended_at = ?
            WHERE status IN ('RUNNING', 'PENDING')
              AND run_id IN (
                SELECT run_id FROM workflow_runs
                WHERE status IN ('FAILED', 'CANCELLED')
                  AND {scope_sql}
              )
            """,
            (now, instance_id),
        )
        swept = cur.rowcount
        if swept:
            log.info(
                "recover_interrupted_runs: 孤儿节点清扫收尾 %d 条残留 RUNNING/PENDING 节点行",
                swept,
            )
        conn.commit()
        return run_ids
    except Exception as exc:  # noqa: BLE001 —— 启动不能被自愈阻断
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        log.warning("recover_interrupted_runs failed (non-fatal): %s", exc)
        return []
    finally:
        conn.close()


__all__ = [
    "_fetch_run_status",
    "_find_active_run_for_chapter",
    "_active_run_conflict_message",
    "recover_interrupted_runs",
]
