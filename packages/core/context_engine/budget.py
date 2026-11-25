"""条目化上下文预算（2026-11-25 · 竞品对标 Wave 3 · A2）。

与 ``_attach_assembly_meta`` 的「整包估算 + 超预算只告警」不同，本模块把装配输入
切成**可寻址的条目**（``ContextEntry``），按 ``(priority, render_order)`` 贪心分配预算，
产出：

* ``activated``：被激活的条目（**最终按 ``render_order`` 排序**——保证 KV-cache 前缀
  稳定，同输入同输出）；
* ``dropped``：装不下的条目（``reason='budget_exceeded'``），可被 reveal policy 展示
  为「已隐藏」而不是静默消失。

⚠️ **不改写 payload**：分配结果只进 ``_assembly_meta.budget`` 留痕。真裁剪仍由各字段
cap / 摘要链预算负责——一刀切会破坏 JSON 契约（与既有 ``token_budget_exceeded``
「只告警不阻断」语义一致，见 ``builders_common/common.py``）。

条目化 = 可复算：``content_hash`` 对条目内容取 sha1[:12]，同内容不同装配位置可对照；
``tokens`` 由调用方用同一估算口径（``_estimate_tokens``）传入，本模块不再自算一套。
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import Any

#: 预算关闭时的判定：None / <=0 一律视为「不限额」。
BUDGET_DISABLED_VALUE = 0

DROPPED_REASON_BUDGET = "budget_exceeded"

#: 真裁剪开关（2026-11-25 用户裁决「按实际情况处理」）。
#: 默认 **关**：只留痕、payload 零改写（8000 预算下常规章普遍超 ⇒ 默认真裁会改变
#: 每一章的 writer/director 输入，属行为突变）。置 ``1``/``true`` 时按分配结果删除
#: dropped 的顶层键（方案 §5.1 验收 2 的「不在 payload 中」）。
BUDGET_ENFORCE_ENV = "NOVELOS_CONTEXT_BUDGET_ENFORCE"


def enforcement_enabled() -> bool:
    """真裁剪是否开启（环境变量显式打开；非法/空值一律关）。"""
    return os.environ.get(BUDGET_ENFORCE_ENV, "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def content_hash(value: Any) -> str:
    """条目内容指纹：``sha1(json)[:12]``；不可序列化退回 ``str``（不抛错）。"""
    try:
        serialized = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        serialized = str(value)
    return hashlib.sha1(serialized.encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class ContextEntry:
    """一个可寻址的装配条目。

    * ``entry_id``：装配内的稳定标识（本仓用 payload 顶层键名，如 ``story_state_snapshot``）；
    * ``kind``：语义类别（chapter/project/character_summary/…，供 reveal policy 分组）；
    * ``priority``：0（最高）~3（最低）；
    * ``render_order``：在 payload 里的原始出现次序（同优先级按它先到先得）；
    * ``tokens``：该条目估算 token；
    * ``payload``：原值（不参与比较，便于调用方回填）。
    """

    entry_id: str
    kind: str
    content_hash: str
    priority: int
    render_order: int
    tokens: int
    payload: Any = field(default=None, compare=False, repr=False)


@dataclass
class BudgetAllocation:
    activated: list[ContextEntry]
    dropped: list[dict[str, Any]]
    budget_tokens: int
    total_tokens: int

    @property
    def within_budget(self) -> bool:
        return not self.dropped

    def activated_ids(self) -> list[str]:
        return [e.entry_id for e in self.activated]


def make_entry(
    entry_id: str,
    kind: str,
    value: Any,
    *,
    priority: int,
    render_order: int,
    tokens: int,
) -> ContextEntry:
    return ContextEntry(
        entry_id=entry_id,
        kind=kind,
        content_hash=content_hash(value),
        priority=max(0, min(3, int(priority))),
        render_order=int(render_order),
        tokens=max(0, int(tokens)),
        payload=value,
    )


def allocate_entries(
    entries: list[ContextEntry], budget_tokens: int | None
) -> BudgetAllocation:
    """按预算分配条目。

    规则（方案 §5.2）：

    1. 总额 ≤ 预算（或预算关闭）⇒ **零裁剪零重排**：activated 按 ``render_order`` 返回，
       dropped 为空；
    2. 超预算 ⇒ 按 ``(priority ASC, render_order ASC)`` 贪心装填；装不下的进 dropped；
    3. activated 最终一律按 ``render_order`` 排序（KV-cache 前缀稳定）。
    """
    total = sum(e.tokens for e in entries)
    disabled = budget_tokens is None or int(budget_tokens) <= BUDGET_DISABLED_VALUE
    ordered = sorted(entries, key=lambda e: e.render_order)
    if disabled or total <= int(budget_tokens):
        return BudgetAllocation(
            activated=list(ordered),
            dropped=[],
            budget_tokens=int(budget_tokens or 0),
            total_tokens=total,
        )

    remaining = int(budget_tokens)
    chosen: list[ContextEntry] = []
    dropped: list[dict[str, Any]] = []
    for entry in sorted(entries, key=lambda e: (e.priority, e.render_order)):
        if entry.tokens <= remaining:
            remaining -= entry.tokens
            chosen.append(entry)
        else:
            dropped.append(
                {
                    "entry_id": entry.entry_id,
                    "kind": entry.kind,
                    "tokens": entry.tokens,
                    "priority": entry.priority,
                    "reason": DROPPED_REASON_BUDGET,
                }
            )
    return BudgetAllocation(
        activated=sorted(chosen, key=lambda e: e.render_order),
        dropped=dropped,
        budget_tokens=int(budget_tokens),
        total_tokens=total,
    )


#: 装配 payload 顶层字段 → 预算优先级（0 最高）。口径：先保任务身份与硬约束，
#: 再保业务摘要（角色/伏笔/债务/摘要链），最后才是可压缩的展示性内容。
PAYLOAD_FIELD_PRIORITY: dict[str, int] = {
    "agent": 0,
    "chapter": 0,
    "project": 0,
    "constraints": 0,
    "knowledge_permissions": 0,
    "author_intent": 0,
    "story_state_time_point": 0,
    "character_state_excerpts": 1,
    "world_state_excerpts": 1,
    "hook_ledger_excerpt": 1,
    "narrative_debt_excerpt": 1,
    "plot_graph_excerpt": 1,
    "open_foreshadow_list": 1,
    "recent_chapter_summaries": 1,
    "previous_chapter_tail": 1,
    "director_plan": 2,
    "scene_plan": 2,
    "recent_prose": 2,
    "author_style_samples": 2,
    "style_constraints": 2,
    "recalled_passages": 2,
    "genre_pack": 2,
    "reference_canon": 2,
    "story_state_snapshot": 2,
}


def payload_priority(key: str) -> int:
    """未登记的键一律 3（最低）。"""
    return PAYLOAD_FIELD_PRIORITY.get(key, 3)


def build_payload_entries(
    body: dict[str, Any],
    *,
    tokens_fn: Any,
) -> list[ContextEntry]:
    """把 payload 顶层字段条目化：entry_id/kind = 键名，tokens 由调用方同一口径计算。"""
    return [
        make_entry(
            key,
            key,
            value,
            priority=payload_priority(key),
            render_order=order,
            tokens=tokens_fn(value),
        )
        for order, (key, value) in enumerate(body.items())
    ]


def allocation_meta(allocation: BudgetAllocation) -> dict[str, Any]:
    """把分配结果压成可落进 ``_assembly_meta.budget`` 的 JSON 形态。"""
    return {
        "budget_tokens": allocation.budget_tokens,
        "total_tokens": allocation.total_tokens,
        "within_budget": allocation.within_budget,
        "activated": [
            {
                "entry_id": e.entry_id,
                "kind": e.kind,
                "content_hash": e.content_hash,
                "tokens": e.tokens,
                "priority": e.priority,
                "render_order": e.render_order,
            }
            for e in allocation.activated
        ],
        "dropped": list(allocation.dropped),
    }


__all__ = [
    "BUDGET_DISABLED_VALUE",
    "BUDGET_ENFORCE_ENV",
    "DROPPED_REASON_BUDGET",
    "PAYLOAD_FIELD_PRIORITY",
    "BudgetAllocation",
    "ContextEntry",
    "allocate_entries",
    "allocation_meta",
    "build_payload_entries",
    "content_hash",
    "enforcement_enabled",
    "make_entry",
    "payload_priority",
]
