"""单 run / 单章累计 token 用量保护（2026-11-25 · 竞品对标 Wave 2 · S4）。

数据源**零新表**：``ai_call_logs.token_usage_json``（每次 LLM 调用一行，按 ``run_id``
归属，``node_run_id`` 可 join 到节点）。口径对齐竞品实证：

    effective_tokens = max(0, prompt - cached_tokens) + completion

没有 ``cached_tokens`` 时退回 ``prompt + completion``；只有 ``total`` 时用它。缓存命中
的输入不该算进预算，否则「同一份上下文反复调用」会被双重收费，阈值失去意义。

阈值解析优先级（``resolve_token_budget``）：

    ctx["token_budget_override"]（resume 提额） > ctx["token_budget"]（请求显式）
    > NOVELOS_CHAPTER_TOKEN_BUDGET 环境变量 > 默认 150_000

``0`` / 负数 / 非数字 ⇒ 显式关闭保护（返回 ``None``），但默认是**开启**的——本仓
此前没有任何累计用量看守，一次失控的长 run 会静默烧完额度。

暂停语义：**抛 ``PauseRequested`` 等价**——引擎在节点完成后构造 payload、落
``ctx["__pause_payload__"]``、run 置 PAUSED（不是 FAILED），作者可带
``token_budget_override`` resume，从下一节点继续，已完成节点不重跑。
"""

from __future__ import annotations

import json
import os
from typing import Any

from packages.core.logging_config import get_logger

log = get_logger("novelos.workflow_runtime.token_budget")

TOKEN_BUDGET_ENV = "NOVELOS_CHAPTER_TOKEN_BUDGET"
DEFAULT_TOKEN_BUDGET = 150_000
PAUSE_REASON = "token_budget_exceeded"
"""暂停原因枚举值（前端按它区分「等人工审批」与「用量超限」）。"""

PAUSE_PAYLOAD_KEY = "__pause_payload__"
"""引擎级暂停 payload 落在 ctx 顶层的键（与 Human 节点的节点内同名键区分层级）。"""


def effective_tokens(usage: dict[str, Any] | None) -> int:
    """把一次调用的 usage 折算成「有效 token」：缓存命中的输入不计费。"""
    if not isinstance(usage, dict):
        return 0

    def _int(key: str) -> int:
        value = usage.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0
        return max(0, int(value))

    prompt = _int("prompt") or _int("prompt_tokens")
    completion = _int("completion") or _int("completion_tokens")
    cached = _int("cached_tokens") or _int("cache_read_input_tokens")
    if prompt or completion:
        return max(0, prompt - min(cached, prompt)) + completion
    return _int("total") or _int("total_tokens")


def _parse_usage(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def summarize_run_usage(db_path: str, run_id: str) -> dict[str, Any]:
    """聚合单个 run 的用量；``breakdown`` 按 node 聚合（node_id 缺失时归 ``unknown``）。"""
    from packages.core.db import get_connection

    rows: list[Any] = []
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT l.run_id AS run_id, n.node_id AS node_id, l.token_usage_json AS usage
            FROM ai_call_logs l
            LEFT JOIN workflow_run_nodes n ON n.node_run_id = l.node_run_id
            WHERE l.run_id = ?
            """,
            (run_id,),
        ).fetchall()
    finally:
        conn.close()
    return _aggregate(rows, scope="run", scope_id=run_id)


def summarize_chapter_usage(db_path: str, chapter_id: str) -> dict[str, Any]:
    """聚合该章所有关联 run（plan / write / review / commit）的累计用量。"""
    from packages.core.db import get_connection

    conn = get_connection(db_path)
    try:
        run_ids = [
            row["run_id"]
            for row in conn.execute(
                "SELECT run_id FROM workflow_runs WHERE chapter_id = ?", (chapter_id,)
            ).fetchall()
        ]
        if not run_ids:
            return _empty_summary(scope="chapter", scope_id=chapter_id)
        placeholders = ",".join("?" for _ in run_ids)
        rows = conn.execute(
            f"""
            SELECT l.run_id AS run_id, n.node_id AS node_id, l.token_usage_json AS usage
            FROM ai_call_logs l
            LEFT JOIN workflow_run_nodes n ON n.node_run_id = l.node_run_id
            WHERE l.run_id IN ({placeholders})
            """,
            tuple(run_ids),
        ).fetchall()
    finally:
        conn.close()
    return _aggregate(rows, scope="chapter", scope_id=chapter_id)


def _empty_summary(*, scope: str, scope_id: str) -> dict[str, Any]:
    return {
        "scope": scope,
        "scope_id": scope_id,
        "calls": 0,
        "prompt_tokens": 0,
        "cached_tokens": 0,
        "completion_tokens": 0,
        "effective_tokens": 0,
        "breakdown": [],
    }


def _aggregate(rows: list[Any], *, scope: str, scope_id: str) -> dict[str, Any]:
    summary = _empty_summary(scope=scope, scope_id=scope_id)
    buckets: dict[tuple[str, str], dict[str, int]] = {}
    for row in rows:
        usage = _parse_usage(row["usage"])
        prompt = int((usage or {}).get("prompt") or 0)
        completion = int((usage or {}).get("completion") or 0)
        cached = int((usage or {}).get("cached_tokens") or 0)
        effective = effective_tokens(usage)
        summary["calls"] += 1
        summary["prompt_tokens"] += prompt
        summary["cached_tokens"] += cached
        summary["completion_tokens"] += completion
        summary["effective_tokens"] += effective
        key = (str(row["run_id"]), str(row["node_id"] or "unknown"))
        bucket = buckets.setdefault(key, {"calls": 0, "effective": 0})
        bucket["calls"] += 1
        bucket["effective"] += effective
    summary["breakdown"] = [
        {"run_id": run_id, "node_id": node_id, "calls": data["calls"], "effective": data["effective"]}
        for (run_id, node_id), data in sorted(
            buckets.items(), key=lambda kv: kv[1]["effective"], reverse=True
        )
    ]
    return summary


def resolve_token_budget(ctx: dict[str, Any]) -> int | None:
    """解析本次 run 的章节累计预算；``None`` = 显式关闭保护。"""
    for key in ("token_budget_override", "token_budget"):
        raw = ctx.get(key)
        if raw is None:
            continue
        value = _positive_int(raw)
        if value is None:
            return None
        return value
    env_raw = os.environ.get(TOKEN_BUDGET_ENV)
    if env_raw is not None:
        value = _positive_int(env_raw)
        return value if value is not None else None
    return DEFAULT_TOKEN_BUDGET


def _positive_int(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        value = int(raw)
    elif isinstance(raw, str) and raw.strip().isdigit():
        value = int(raw.strip())
    else:
        return None
    return value if value > 0 else None


def maybe_token_budget_pause(
    db_path: str,
    ctx: dict[str, Any],
    *,
    run_id: str,
    chapter_id: str | None,
    node: Any,
    next_node_id: str | None,
) -> dict[str, Any] | None:
    """节点完成后检查累计用量；超限返回暂停 payload，未超限返回 ``None``。

    只对 AI 节点生效（``node.agent_name`` 非空）：State / Transform 节点不烧 token，
    对它们检查只会让「四个节点跑完才超限」的章在无用节点上多停一次。
    """
    if not getattr(node, "agent_name", None):
        return None
    budget = resolve_token_budget(ctx)
    if budget is None:
        return None
    if chapter_id:
        summary = summarize_chapter_usage(db_path, chapter_id)
        scope = "chapter"
    else:
        summary = summarize_run_usage(db_path, run_id)
        scope = "run"
    used = int(summary["effective_tokens"])
    if used <= budget:
        return None
    suggested = max(budget * 2, used + budget // 2)
    payload = {
        "pause_reason": PAUSE_REASON,
        "scope": scope,
        "scope_id": summary["scope_id"],
        "used_effective_tokens": used,
        "budget_tokens": budget,
        "suggested_new_budget": suggested,
        "breakdown": summary["breakdown"][:20],
        "resume_node": next_node_id,
        "message": (
            f"本章累计有效 token 已用 {used}，超过预算 {budget}；"
            "可用 token_budget_override 提额后继续（已完成节点不会重跑）"
        ),
        "overridden_at": None,
    }
    log.warning(
        "token budget exceeded: run=%s scope=%s used=%d budget=%d",
        run_id, scope, used, budget,
    )
    return payload


def record_budget_override(
    ctx: dict[str, Any],
    *,
    new_budget: int,
    reason: str | None,
) -> None:
    """把本次 resume 的提额写入 ctx（``token_budget_override`` + 审计流水）。"""
    previous: Any = None
    pause_payload = ctx.get(PAUSE_PAYLOAD_KEY)
    if isinstance(pause_payload, dict):
        previous = pause_payload.get("budget_tokens")
    if previous is None:
        previous = ctx.get("token_budget_override") or ctx.get("token_budget")
    audit = ctx.get("budget_override_audit")
    if not isinstance(audit, list):
        audit = []
    from packages.core.ids import now_iso

    audit.append(
        {
            "previous_budget": previous,
            "new_budget": new_budget,
            "reason": (reason or "").strip(),
            "overridden_at": now_iso(),
        }
    )
    ctx["budget_override_audit"] = audit
    ctx["token_budget_override"] = new_budget


__all__ = [
    "TOKEN_BUDGET_ENV",
    "DEFAULT_TOKEN_BUDGET",
    "PAUSE_REASON",
    "PAUSE_PAYLOAD_KEY",
    "effective_tokens",
    "summarize_run_usage",
    "summarize_chapter_usage",
    "resolve_token_budget",
    "maybe_token_budget_pause",
    "record_budget_override",
]
