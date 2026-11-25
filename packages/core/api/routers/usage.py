"""项目级 token 用量只读聚合（2026-11-25 · 竞品对标 Wave 2 · S4）。

端点：

* ``GET /api/projects/{project_id}/usage`` —— 按 chapter / agent / model 三个维度
  汇总该项目下所有**章级 run**（``workflow_runs.chapter_id`` 非空并经 chapters 归属）
的累计 token。非章级 run（project-init 等）不计入——它们没有章节归属，混进来会让
「本章烧了多少」这个数失去意义。

口径与 :mod:`packages.core.workflow_runtime.token_budget` 同源：
``effective = max(0, prompt - cached) + completion``。只读，不写库。
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from packages.core.db import get_connection
from packages.core.workflow_runtime.token_budget import effective_tokens

router = APIRouter(tags=["usage"])


class UsageTotals(BaseModel):
    calls: int = 0
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    effective_tokens: int = 0


class UsageBucket(BaseModel):
    """一个分组桶；``key`` 是 id（chapter_id / agent_id / model_id），``label`` 是人类可读名。"""

    key: str
    label: str | None = None
    calls: int = 0
    effective_tokens: int = 0


class ProjectUsage(BaseModel):
    project_id: str
    totals: UsageTotals
    by_chapter: list[UsageBucket]
    by_agent: list[UsageBucket]
    by_model: list[UsageBucket]
    default_budget_tokens: int


def _bucket_add(
    buckets: dict[str, dict[str, Any]], key: str, label: str | None, effective: int
) -> None:
    bucket = buckets.setdefault(key, {"calls": 0, "effective": 0, "label": label})
    bucket["calls"] += 1
    bucket["effective"] += effective
    if label and not bucket.get("label"):
        bucket["label"] = label


def _to_buckets(buckets: dict[str, dict[str, Any]]) -> list[UsageBucket]:
    items = [
        UsageBucket(
            key=key,
            label=value.get("label"),
            calls=value["calls"],
            effective_tokens=value["effective"],
        )
        for key, value in buckets.items()
    ]
    return sorted(items, key=lambda item: (-item.effective_tokens, item.key))


@router.get("/projects/{project_id}/usage", response_model=ProjectUsage)
def get_project_usage(
    project_id: str,
    request: Request,
    chapter_id: str | None = Query(default=None, description="只看某一章"),
) -> ProjectUsage:
    db_path = request.app.state.settings.db_path
    conn = get_connection(db_path)
    try:
        if conn.execute(
            "SELECT 1 FROM projects WHERE project_id = ?", (project_id,)
        ).fetchone() is None:
            raise HTTPException(status_code=404, detail=f"project {project_id!r} not found")
        rows = conn.execute(
            """
            SELECT l.token_usage_json AS usage,
                   r.chapter_id AS chapter_id,
                   c.number AS chapter_number,
                   l.agent_id AS agent_id,
                   a.name AS agent_name,
                   l.model_id AS model_id
            FROM ai_call_logs l
            JOIN workflow_runs r ON r.run_id = l.run_id
            JOIN chapters c ON c.chapter_id = r.chapter_id
            LEFT JOIN agents a ON a.agent_id = l.agent_id
            WHERE c.project_id = ?
              AND (? IS NULL OR r.chapter_id = ?)
            """,
            (project_id, chapter_id, chapter_id),
        ).fetchall()
    finally:
        conn.close()

    totals = UsageTotals()
    by_chapter: dict[str, dict[str, Any]] = {}
    by_agent: dict[str, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    for row in rows:
        raw = row["usage"]
        usage: dict[str, Any] | None = None
        if raw:
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                parsed = None
            usage = parsed if isinstance(parsed, dict) else None
        effective = effective_tokens(usage)
        prompt = int((usage or {}).get("prompt") or 0)
        cached = int((usage or {}).get("cached_tokens") or 0)
        completion = int((usage or {}).get("completion") or 0)
        totals.calls += 1
        totals.prompt_tokens += prompt
        totals.cached_tokens += cached
        totals.completion_tokens += completion
        totals.effective_tokens += effective

        chapter_key = row["chapter_id"] or "unknown"
        chapter_label = (
            f"第 {row['chapter_number']} 章" if row["chapter_number"] is not None else None
        )
        _bucket_add(by_chapter, chapter_key, chapter_label, effective)

        agent_key = row["agent_id"] or "unknown"
        _bucket_add(by_agent, agent_key, row["agent_name"], effective)

        model_key = row["model_id"] or "unknown"
        _bucket_add(by_model, model_key, None, effective)

    from packages.core.workflow_runtime.token_budget import DEFAULT_TOKEN_BUDGET

    return ProjectUsage(
        project_id=project_id,
        totals=totals,
        by_chapter=_to_buckets(by_chapter),
        by_agent=_to_buckets(by_agent),
        by_model=_to_buckets(by_model),
        default_budget_tokens=DEFAULT_TOKEN_BUDGET,
    )


__all__ = ["router", "ProjectUsage", "UsageBucket", "UsageTotals"]
