"""写前叙事预报（Wave 4 / A1，2026-11-25）。

边界铁律（吸收 InkOS v2 与 webnovel-opencode v3.0 共同收敛）：

1. 推演产物**绝不写 ``story_states``**、不改 ``state_version``、不写领域表；
2. 选中分支**只写 ``chapters.outline_json``**（策展面）——该列已有独立缓存键指纹
   （``_fingerprint_outline_json``），改它必然 miss 装配缓存，无需额外推 state_version；
3. 正史版本推进后旧预报自动 ``is_stale``（查询侧计算，不落库）。

隔离性：每条候选分支只依据生成时的 ``base_state_version`` 推演，分支之间不得互相引用
（prompt 契约第 2 节），因此选中任意一条都不依赖另一条是否成立。

LLM 调用可注入：``generate_forecast(..., llm=None)`` 缺省走
``run_agent('narrative_forecaster')``；测试注入 fake（零真实模型调用，AGENTS §一 硬约束 2）。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Callable

from packages.core.db import get_connection
from packages.core.ids import new_id, now_iso

FORECAST_BRANCH_DEFAULT = 3
FORECAST_BRANCH_MAX = 5
FORECAST_BRANCH_MIN = 2
FORECAST_AGENT = "narrative_forecaster"

BRANCH_KEYS = (
    "beats",
    "character_decisions",
    "expected_state_changes",
    "risks",
    "intent_alignment",
)

STATUS_OPEN = "open"
STATUS_SELECTED = "selected"


class ForecastNotFound(Exception):
    pass


class StaleForecastError(Exception):
    """预报基线已过期（正史 state_version 已推进）。router 映射 409。"""

    def __init__(self, base_state_version: int, current_state_version: int) -> None:
        super().__init__(
            f"forecast is stale: base={base_state_version} current={current_state_version}"
        )
        self.base_state_version = base_state_version
        self.current_state_version = current_state_version


def _latest_state_version(conn: sqlite3.Connection, project_id: str) -> int:
    from packages.core.story_state.snapshots import latest_snapshot_version

    version, _state = latest_snapshot_version(conn, project_id)
    return int(version)


def _parse_branches(raw: Any, branch_count: int) -> tuple[list[dict[str, Any]], list[str]]:
    """把 LLM 输出规范化为候选分支数组（5 维齐全，缺失补空并记 warning）。"""
    warnings: list[str] = []
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
            text = text.strip()
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"forecast output is not valid JSON: {exc}") from exc
    if isinstance(raw, dict):
        raw = raw.get("branches")
    if not isinstance(raw, list) or not raw:
        raise ValueError("forecast output must contain a non-empty 'branches' array")
    branches = raw[:branch_count]
    if len(raw) < branch_count:
        warnings.append(f"requested {branch_count} branches, model returned {len(raw)}")
    normalized: list[dict[str, Any]] = []
    for i, item in enumerate(branches):
        if not isinstance(item, dict):
            item = {"summary": str(item)}
        out: dict[str, Any] = {
            "title": str(item.get("title") or f"分支 {i + 1}"),
            "summary": str(item.get("summary") or ""),
        }
        for key in BRANCH_KEYS:
            if key not in item:
                warnings.append(f"branch[{i}] missing '{key}' (filled with empty value)")
            out[key] = item.get(key)
        out["beats"] = out["beats"] or []
        out["character_decisions"] = out["character_decisions"] or []
        out["expected_state_changes"] = out["expected_state_changes"] or []
        out["risks"] = out["risks"] or []
        if not isinstance(out["intent_alignment"], (int, float)):
            out["intent_alignment"] = None
        normalized.append(out)
    return normalized, warnings


def _default_llm(payload: dict[str, Any], db_path: str) -> Any:
    from packages.core.agent_runtime.runner import create_adhoc_run, run_agent

    run_id = create_adhoc_run(db_path, name="narrative-forecast")
    return run_agent(
        db_path,
        FORECAST_AGENT,
        payload,
        run_id,
        expected=FORECAST_AGENT,
    )


def generate_forecast(
    db_path: str,
    project_id: str,
    chapter_id: str,
    *,
    branch_count: int = FORECAST_BRANCH_DEFAULT,
    llm: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any] | None:
    """生成一条预报行（章不存在 → ``None``）。"""
    if not (FORECAST_BRANCH_MIN <= int(branch_count) <= FORECAST_BRANCH_MAX):
        raise ValueError(
            f"branch_count must be in [{FORECAST_BRANCH_MIN}, {FORECAST_BRANCH_MAX}]"
        )
    conn = get_connection(db_path)
    try:
        chapter = conn.execute(
            "SELECT chapter_id, number, title, outline_json, plan_json "
            "FROM chapters WHERE chapter_id = ? AND project_id = ?",
            (chapter_id, project_id),
        ).fetchone()
        if chapter is None:
            return None
        base_version = _latest_state_version(conn, project_id)
        payload: dict[str, Any] = {
            "chapter": {
                "chapter_id": chapter["chapter_id"],
                "number": chapter["number"],
                "title": chapter["title"],
                "outline": _load_json(chapter["outline_json"]) or {},
            },
            "state_version": base_version,
            "branch_count": int(branch_count),
        }
    finally:
        conn.close()

    raw = llm(payload) if llm is not None else _default_llm(payload, db_path)
    branches, warnings = _parse_branches(raw, int(branch_count))

    conn = get_connection(db_path)
    try:
        forecast_id = new_id("fc")
        now = now_iso()
        conn.execute(
            """
            INSERT INTO chapter_forecasts
                (forecast_id, project_id, chapter_id, base_state_version,
                 branches_json, selected_index, status, created_at)
            VALUES (?, ?, ?, ?, ?, NULL, 'open', ?)
            """,
            (
                forecast_id,
                project_id,
                chapter_id,
                base_version,
                json.dumps(branches, ensure_ascii=False),
                now,
            ),
        )
        # 同章旧预报标 superseded（新基线代表最新判断；旧行保留可审计）。
        conn.execute(
            "UPDATE chapter_forecasts SET status = 'superseded' "
            "WHERE project_id = ? AND chapter_id = ? AND status = 'open' AND forecast_id <> ?",
            (project_id, chapter_id, forecast_id),
        )
        conn.commit()
    finally:
        conn.close()

    out = get_forecast(db_path, forecast_id) or {}
    out["warnings"] = warnings
    return out


def _load_json(text: Any) -> Any:
    if isinstance(text, (dict, list)):
        return text
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return None


def get_forecast(db_path: str, forecast_id: str) -> dict[str, Any] | None:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM chapter_forecasts WHERE forecast_id = ?", (forecast_id,)
        ).fetchone()
        if row is None:
            return None
        current = _latest_state_version(conn, row["project_id"])
        out = dict(row)
        out["branches"] = _load_json(row["branches_json"]) or []
        del out["branches_json"]
        out["current_state_version"] = current
        out["is_stale"] = int(row["base_state_version"]) != current
        return out
    finally:
        conn.close()


def select_branch(
    db_path: str,
    project_id: str,
    forecast_id: str,
    branch_index: int,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """采纳一条分支：只写 ``chapters.outline_json``，**不动 story_states**。

    F13（2026-11-28）：stale 校验与写入必须在**同一个** ``BEGIN IMMEDIATE`` 事务内——
    旧实现先 ``get_forecast``（另一条连接）再开写事务 ⇒ 两条读之间正史可推进，
    校验通过后仍写入，``forced_stale`` 记的也是旧读数（TOCTOU）。
    """
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM chapter_forecasts WHERE forecast_id = ?", (forecast_id,)
        ).fetchone()
        if row is None or row["project_id"] != project_id:
            raise ForecastNotFound(forecast_id)
        base_version = int(row["base_state_version"])
        current_version = _latest_state_version(conn, row["project_id"])
        is_stale = base_version != current_version
        if is_stale and not force:
            raise StaleForecastError(base_version, current_version)

        branches = _load_json(row["branches_json"]) or []
        if not (0 <= int(branch_index) < len(branches)):
            raise ValueError(f"branch_index out of range: {branch_index}")
        branch = branches[int(branch_index)]

        chapter = conn.execute(
            "SELECT outline_json FROM chapters WHERE chapter_id = ? AND project_id = ?",
            (row["chapter_id"], project_id),
        ).fetchone()
        if chapter is None:
            raise ForecastNotFound(forecast_id)
        outline = _load_json(chapter["outline_json"]) or {}
        if not isinstance(outline, dict):
            outline = {"_previous": outline}
        outline["forecast"] = {
            "forecast_id": forecast_id,
            "branch_index": int(branch_index),
            "title": branch.get("title"),
            "summary": branch.get("summary"),
            "beats": branch.get("beats"),
            "base_state_version": base_version,
            "forced_stale": bool(is_stale),
        }
        conn.execute(
            "UPDATE chapters SET outline_json = ?, updated_at = ? WHERE chapter_id = ?",
            (json.dumps(outline, ensure_ascii=False), now_iso(), row["chapter_id"]),
        )
        conn.execute(
            "UPDATE chapter_forecasts SET selected_index = ?, status = 'selected' "
            "WHERE forecast_id = ?",
            (int(branch_index), forecast_id),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {
        "forecast_id": forecast_id,
        "chapter_id": row["chapter_id"],
        "branch_index": int(branch_index),
        "outline": outline,
        "is_stale": is_stale,
    }


def list_forecasts(
    db_path: str, project_id: str, chapter_id: str
) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT forecast_id FROM chapter_forecasts "
            "WHERE project_id = ? AND chapter_id = ? ORDER BY created_at DESC",
            (project_id, chapter_id),
        ).fetchall()
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = get_forecast(db_path, r["forecast_id"])
        if item:
            out.append(item)
    return out


__all__ = [
    "FORECAST_AGENT",
    "FORECAST_BRANCH_DEFAULT",
    "FORECAST_BRANCH_MAX",
    "FORECAST_BRANCH_MIN",
    "ForecastNotFound",
    "StaleForecastError",
    "generate_forecast",
    "get_forecast",
    "list_forecasts",
    "select_branch",
]
