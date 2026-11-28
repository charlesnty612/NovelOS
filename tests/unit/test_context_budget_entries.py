"""A2（2026-11-25 · 竞品对标 Wave 3）：条目化上下文预算。

方案 §5.2 验收：

1. 总额 ≤ 预算 ⇒ **零裁剪零重排**（activated 按 render_order，dropped 空）；
2. 超预算 ⇒ 按 (priority ASC, render_order ASC) 贪心，装不下的进 dropped 且
   ``reason='budget_exceeded'``；activated 最终仍按 render_order（KV-cache 前缀稳定）；
3. 预算关闭（None / 0）⇒ 全激活；
4. ``_attach_assembly_meta`` 把分配结果落进 ``_assembly_meta.budget`` 留痕，
   **payload 本体零改写**（旧字段 estimate_tokens / token_budget 不变）；
5. preview 汇总三个 agent 的 dropped（有展示通道，不再「算出来却看不见」）。
"""

from __future__ import annotations

from packages.core.context_engine.budget import (
    DROPPED_REASON_BUDGET,
    allocate_entries,
    content_hash,
    make_entry,
)
from packages.core.context_engine.builders_common import (
    _ASSEMBLY_TOKEN_BUDGET,
    _attach_assembly_meta,
    _estimate_tokens,
)
from packages.core.context_engine.preview import _collect_budget_dropped


def _entry(eid: str, tokens: int, priority: int, order: int):
    return make_entry(eid, eid, {"id": eid}, priority=priority, render_order=order, tokens=tokens)


def test_within_budget_keeps_everything_in_render_order():
    entries = [_entry("b", 10, 3, 1), _entry("a", 10, 0, 0), _entry("c", 10, 1, 2)]
    alloc = allocate_entries(entries, 1000)
    assert alloc.within_budget is True
    assert alloc.dropped == []
    assert alloc.activated_ids() == ["a", "b", "c"]
    assert alloc.total_tokens == 30


def test_over_budget_greedy_by_priority_then_order():
    entries = [
        _entry("low_first", 40, 3, 0),
        _entry("high_second", 40, 0, 1),
        _entry("high_third", 40, 0, 2),
    ]
    alloc = allocate_entries(entries, 80)
    # 先装 priority=0 的两条（40+40），低优先被丢弃
    assert [e.entry_id for e in alloc.activated] == ["high_second", "high_third"]
    assert [d["entry_id"] for d in alloc.dropped] == ["low_first"]
    assert alloc.dropped[0]["reason"] == DROPPED_REASON_BUDGET
    assert alloc.within_budget is False
    # activated 按 render_order（1,2），不是装填顺序
    assert [e.render_order for e in alloc.activated] == [1, 2]


def test_disabled_budget_activates_everything():
    entries = [_entry("a", 10, 3, 0), _entry("b", 10, 0, 1)]
    assert allocate_entries(entries, None).activated_ids() == ["a", "b"]
    assert allocate_entries(entries, 0).activated_ids() == ["a", "b"]
    assert allocate_entries(entries, 0).dropped == []


def test_attach_assembly_meta_records_budget_without_rewriting_payload():
    payload = {
        "agent": "director",
        "chapter": {"chapter_id": "ch_1"},
        "huge": ["x" * 28000],
        "huge2": ["y" * 50000],
    }
    before_keys = set(payload.keys())
    before_tokens = _estimate_tokens(payload)
    out = _attach_assembly_meta(payload)

    meta = out["_assembly_meta"]
    assert meta["estimate_tokens"] == before_tokens
    assert meta["token_budget"] == _ASSEMBLY_TOKEN_BUDGET
    budget = meta["budget"]
    assert budget["total_tokens"] > _ASSEMBLY_TOKEN_BUDGET
    activated_ids = [e["entry_id"] for e in budget["activated"]]
    assert "agent" in activated_ids and "chapter" in activated_ids
    assert [d["entry_id"] for d in budget["dropped"]] == ["huge2"]
    assert budget["dropped"][0]["reason"] == DROPPED_REASON_BUDGET
    # payload 本体零改写：键集合不变、内容原样保留
    assert set(out.keys()) == before_keys | {"_assembly_meta"}
    assert out["huge"] == payload["huge"]

    # 同内容 ⇒ content_hash 稳定（可复算）
    same = _attach_assembly_meta(dict(payload))["_assembly_meta"]["budget"]
    assert [e["content_hash"] for e in same["activated"]] == [
        e["content_hash"] for e in budget["activated"]
    ]
    assert content_hash({"a": 1}) == content_hash({"a": 1})


def test_enforce_env_removes_dropped_keys_from_payload(monkeypatch):
    """方案 §5.1 验收 2 的「不在 payload 中」：显式开关下真裁（默认关，零回归）。

    2026-11-25 用户裁决「按实际情况处理」：默认真裁会改变每一章输入 ⇒ 做成环境
    变量开关；开启时 dropped 的顶层键从 payload 删除并留 ``enforced`` 痕。
    """
    payload = {
        "agent": "director",
        "chapter": {"chapter_id": "ch_1"},
        "huge": ["x" * 28000],
        "huge2": ["y" * 50000],
    }
    monkeypatch.setenv("NOVELOS_CONTEXT_BUDGET_ENFORCE", "1")
    out = _attach_assembly_meta(payload)
    assert "huge2" not in out, "低优先级且装不下的键必须真被裁掉"
    assert "huge" in out and out["huge"] == payload["huge"]
    assert out["_assembly_meta"]["budget"]["enforced"] is True
    assert (
        out["_assembly_meta"]["estimate_tokens_enforced"]
        < out["_assembly_meta"]["estimate_tokens"]
    )

    # 默认（未设环境变量）⇒ 只留痕、payload 零改写
    monkeypatch.delenv("NOVELOS_CONTEXT_BUDGET_ENFORCE", raising=False)
    payload2 = {
        "agent": "director",
        "chapter": {"chapter_id": "ch_1"},
        "huge": ["x" * 28000],
        "huge2": ["y" * 50000],
    }
    out2 = _attach_assembly_meta(payload2)
    assert "huge2" in out2
    assert "enforced" not in out2["_assembly_meta"]["budget"]


def test_enforce_recomputes_budget_flags_on_actual_payload(monkeypatch):
    """F10（2026-11-28）：真裁后 ``token_budget_exceeded`` / ``within_budget`` 必须
    按**实际** payload 重算——旧实现保留裁剪前结论（payload 已在预算内却仍报超）。"""
    payload = {
        "agent": "director",
        "chapter": {"chapter_id": "ch_1"},
        "huge": ["x" * 28000],
        "huge2": ["y" * 50000],
    }
    monkeypatch.setenv("NOVELOS_CONTEXT_BUDGET_ENFORCE", "1")
    out = _attach_assembly_meta(payload)
    meta = out["_assembly_meta"]

    assert meta["estimate_tokens"] > _ASSEMBLY_TOKEN_BUDGET  # 裁剪前确实超
    assert meta["estimate_tokens_enforced"] <= _ASSEMBLY_TOKEN_BUDGET
    assert meta["token_budget_exceeded"] is False
    assert meta["budget"]["within_budget"] is True


def test_preview_collects_dropped_from_all_agents():
    director = {
        "_assembly_meta": {
            "budget": {
                "dropped": [{"entry_id": "recalled_passages", "kind": "recalled_passages", "tokens": 900, "priority": 2, "reason": "budget_exceeded"}]
            }
        }
    }
    writer = {}
    observer = {
        "_assembly_meta": {
            "budget": {
                "dropped": [{"entry_id": "chapter", "kind": "chapter", "tokens": 500, "priority": 0, "reason": "budget_exceeded"}]
            }
        }
    }
    dropped = _collect_budget_dropped([("director", director), ("writer", writer), ("observer", observer)])
    assert [(d["agent"], d["entry_id"]) for d in dropped] == [
        ("director", "recalled_passages"),
        ("observer", "chapter"),
    ]
