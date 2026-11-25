"""Checkpoint 序列化 / 脱敏 / 体积软上限（2026-11-25 从 ``engine.py`` 拆出）。

本模块只做**纯函数**搬运，零行为变更；``engine.py`` 以门面 re-export（``__all__`` 保留），
历史 import 路径与 ``monkeypatch.setattr(engine_mod, ...)`` 打点契约不变。

职责边界：

* :func:`_dump_json` / :func:`_dump_json_safe` —— 序列化与不可序列化兜底（C-4）；
* :func:`_repr_truncated` —— ``repr`` 兜底内容截断（含 surrogate 规范化）；
* :func:`_merge_error` —— 节点错误串拼接；
* :func:`_scrub_ctx_for_checkpoint` —— 落盘前剔除 ``checkpoint_exclude`` 顶层键；
* :func:`_cap_checkpoint_payload` —— 512KB 软上限，按顶层键体积从大到小截断；
* :func:`_resolve_checkpoint_exclude` —— 按 run 反查 workflow 定义取排除清单（M3）。

**为什么不把这些搬进 ``WorkflowEngine``**：它们是节点循环与 resume 两条路径共用的
无状态工具，迁出后引擎只保留状态机；同时保持「同一条序列化口径」只有一处实现。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from packages.core.logging_config import get_logger

log = get_logger("novelos.workflow_runtime")

# ---------------------------------------------------------------------------
# JSON 序列化（含不可序列化兜底）
# ---------------------------------------------------------------------------


def _dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


_UNSERIALIZABLE_REPR_LIMIT = 2000
"""节点产出 / checkpoint 不可序列化时，``repr`` 兜底内容的截断上限（字符）。"""


def _repr_truncated(value: Any) -> str:
    """``repr(value)`` 的截断版；``repr`` 自身抛错时也给出可读替代。

    ``repr`` 的返回值再做一次 ``backslashreplace`` 规范化——孤立代理字符
    （surrogate）直接写进 SQLite 会抛 ``UnicodeEncodeError``，兜底路径本身
    不能再抛。
    """
    try:
        text = repr(value)
    except Exception:  # noqa: BLE001 —— 兜底路径自身不得抛
        text = f"<unreprable {type(value).__name__}>"
    text = text.encode("utf-8", "backslashreplace").decode("utf-8")
    if len(text) > _UNSERIALIZABLE_REPR_LIMIT:
        text = text[:_UNSERIALIZABLE_REPR_LIMIT] + f"...(truncated, {len(text)} chars)"
    return text


def _dump_json_safe(value: Any) -> tuple[str | None, str | None]:
    """序列化 ``value``；不可序列化时返回 ``(repr 兜底 JSON, 错误描述)``。

    返回 ``(json_text, error_text)``：
    - ``error_text is None`` ⇒ 正常序列化；
    - ``error_text`` 非空 ⇒ **调用方必须按失败处理**（节点标 FAILED / run 走终态），
      不能把兜底内容当成节点成功产出（C-4：否则 run 永远 RUNNING）。

    兜底 JSON 形如 ``{"__unserializable__": true, "repr": "...", "error": "..."}``，
    保证落库不抛、审计可读。``None`` 输入按旧语义返回 ``(None, None)``。
    """
    if value is None:
        return None, None
    try:
        return _dump_json(value), None
    except (TypeError, ValueError, RecursionError) as exc:
        snippet = _repr_truncated(value)
        message = f"{type(exc).__name__}: {exc}; repr={snippet}"
        fallback = _dump_json(
            {
                "__unserializable__": True,
                "repr": snippet,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        return fallback, message


def _merge_error(existing: str | None, extra: str | None) -> str | None:
    """把 ``extra`` 追加到 ``existing``（分号分隔）；两者都空 → None。"""
    if not extra:
        return existing
    return f"{existing}; {extra}" if existing else extra


# ---------------------------------------------------------------------------
# 落盘前脱敏
# ---------------------------------------------------------------------------


def _scrub_ctx_for_checkpoint(
    ctx: dict[str, Any], exclude: list[str] | None
) -> dict[str, Any]:
    """对 ctx 做浅拷贝并剔除 ``exclude`` 顶层键；用于落盘，避免敏感数据进
    ``workflow_runs.checkpoint_json``。

    非 dict ctx / ``exclude`` 为空/None → 原样返回（调用方兼容性）。
    """
    if not exclude or not isinstance(ctx, dict):
        return ctx
    scrubbed = {k: v for k, v in ctx.items() if k not in exclude}
    return scrubbed


# ---------------------------------------------------------------------------
# checkpoint 体积软上限（2026-09-06 审查批次二）
# ---------------------------------------------------------------------------

_CHECKPOINT_MAX_BYTES = 512 * 1024
"""checkpoint_json 序列化后的软上限（512KB）。超出时按顶层键体积从大到小
逐个替换为截断标记，直到回到上限内。

取舍：checkpoint 的恢复语义只服务「PAUSED 后 resume」与崩溃审计；PAUSED
落盘路径（``_finalize_run`` PAUSED 分支）**不做截断**，保证人工审阅 resume
拿到全量 ctx；崩溃恢复在单进程部署下由 ``recover_interrupted_runs`` 收尾为
FAILED（不可 resume），故每节点 checkpoint / 终态落盘可以安全截断。
"""

_CHECKPOINT_TRUNCATED_KEY = "__checkpoint_truncated__"
"""截断标记键；值携带 original_bytes 供审计估算被截掉的体积。"""

_CHECKPOINT_MIN_TRUNCATE_BYTES = 4096
"""小于该体积的顶层值不截断（控制流信号 / 小 payload 保真优先）。"""


def _cap_checkpoint_payload(
    scrubbed: Any, max_bytes: int = _CHECKPOINT_MAX_BYTES
) -> tuple[Any, int]:
    """对 scrub 后的 checkpoint 载荷做体积软上限，返回 ``(capped, truncated_n)``。

    - 序列化后 ≤ ``max_bytes`` → 原样返回（零拷贝，热路径零开销）。
    - 超出 → 顶层键按各自 JSON 体积从大到小逐个替换为
      ``{"__checkpoint_truncated__": True, "original_bytes": n}``，直到回到
      上限内；体积 ≤ ``_CHECKPOINT_MIN_TRUNCATE_BYTES`` 的小值不截。
    - 序列化失败（不可 JSON 值）→ 原样返回，不抛（checkpoint 落盘不能被
      软上限逻辑打断）。
    """
    if not isinstance(scrubbed, dict) or not scrubbed:
        return scrubbed, 0
    try:
        total = len(_dump_json(scrubbed).encode("utf-8"))
        if total <= max_bytes:
            return scrubbed, 0
        sized: list[tuple[str, int]] = []
        for k, v in scrubbed.items():
            try:
                n = len(_dump_json(v).encode("utf-8"))
            except (TypeError, ValueError):
                n = 0
            sized.append((k, n))
        capped = dict(scrubbed)
        truncated = 0
        for k, n in sorted(sized, key=lambda kv: kv[1], reverse=True):
            if total <= max_bytes or n <= _CHECKPOINT_MIN_TRUNCATE_BYTES:
                break
            marker = {_CHECKPOINT_TRUNCATED_KEY: True, "original_bytes": n}
            capped[k] = marker
            total = total - n + len(_dump_json(marker).encode("utf-8"))
            truncated += 1
        return capped, truncated
    except Exception:  # noqa: BLE001 —— 软上限失败不阻断 checkpoint 落盘
        return scrubbed, 0


# ---------------------------------------------------------------------------
# checkpoint_exclude 反查（M3）
# ---------------------------------------------------------------------------


def _resolve_checkpoint_exclude(db_path: str | Path, run_id: str) -> list[str]:
    """按 run 反查 workflow 名 → 注册表取回 ``checkpoint_exclude``（M3）。

    注册表是 core 侧 ``packages.core.workflow_registry``（业务流程包在自身 ``__init__``
    写入 builder）——core 模块不反向 import 业务流程包，依赖方向不变。
    反查不到 workflow / 未注册 / 未声明 → ``[]``。

    C-34：**未注册 / 反查不到** 是「scrub 静默失效」，必须留 WARNING 可观测；
    未声明清单（定义存在但没这个键）是合法常态，不警告。不阻断 resume。
    """
    from packages.core.workflow_registry import get_workflow
    from packages.core.workflow_runtime.runs import get_workflow_name_for_run

    name = get_workflow_name_for_run(db_path, run_id)
    if not name:
        log.warning(
            "checkpoint_exclude unresolved for run %s: workflow row not found; "
            "resume will not scrub checkpoint keys",
            run_id,
        )
        return []
    definition = get_workflow(name)
    if not definition:
        log.warning(
            "checkpoint_exclude unresolved for run %s: workflow %r is not registered; "
            "resume will not scrub checkpoint keys",
            run_id,
            name,
        )
        return []
    return list(definition.get("checkpoint_exclude") or [])


__all__ = [
    "_dump_json",
    "_dump_json_safe",
    "_repr_truncated",
    "_merge_error",
    "_scrub_ctx_for_checkpoint",
    "_cap_checkpoint_payload",
    "_resolve_checkpoint_exclude",
    "_UNSERIALIZABLE_REPR_LIMIT",
    "_CHECKPOINT_MAX_BYTES",
    "_CHECKPOINT_TRUNCATED_KEY",
    "_CHECKPOINT_MIN_TRUNCATE_BYTES",
]
