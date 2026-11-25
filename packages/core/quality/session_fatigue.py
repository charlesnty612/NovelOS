"""会话疲劳只读告警（Wave 4 / B 级，2026-11-25）。

纯本地统计，**零 LLM、零写库**：读 ``drafts`` + ``chapters``，判断「最近连续 ≥8 章
在同一 4 小时窗口产出，且后半段首稿字数不足前半段 75%」⇒ 一条 ``info`` 级 advisory。

为什么只告警：首稿变短可能是作者主动调整节奏，不是缺陷；把它做成阻断会制造假阳性
（与门禁来源轴「LLM 语义判定永不 block」同理，这里连确定性判定都只到 info）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from packages.core.db import get_connection

WINDOW_HOURS = 4
MIN_SAMPLE_CHAPTERS = 8
DECAY_RATIO = 0.75
RULE_ID = "WRITE-SESSION-FATIGUE"
MESSAGE = "检测到连续写作首稿长度显著衰减，建议切新会话或复核细纲"


def _parse_dt(text: Any) -> datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def detect_session_fatigue(db_path: str, project_id: str) -> list[dict[str, Any]]:
    """返回 advisory 列表（命中一条或空列表）。章不足 8 或缺首稿 → 空。"""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT chapter_id, number FROM chapters WHERE project_id = ? "
            "ORDER BY number DESC LIMIT ?",
            (project_id, MIN_SAMPLE_CHAPTERS),
        ).fetchall()
        if len(rows) < MIN_SAMPLE_CHAPTERS:
            return []
        rows = list(reversed(rows))  # 升序：前半段 = 较早的章
        samples: list[dict[str, Any]] = []
        for row in rows:
            draft = conn.execute(
                "SELECT content, created_at FROM drafts WHERE chapter_id = ? "
                "ORDER BY version ASC LIMIT 1",
                (row["chapter_id"],),
            ).fetchone()
            created = _parse_dt(draft["created_at"]) if draft else None
            if draft is None or created is None:
                return []
            samples.append(
                {
                    "chapter_number": int(row["number"]),
                    "chars": len(draft["content"] or ""),
                    "created_at": created,
                }
            )
    finally:
        conn.close()

    span_hours = (
        max(s["created_at"] for s in samples) - min(s["created_at"] for s in samples)
    ).total_seconds() / 3600.0
    if span_hours > WINDOW_HOURS:
        return []

    half = len(samples) // 2
    first = samples[:half]
    second = samples[half:]
    first_avg = sum(s["chars"] for s in first) / len(first)
    second_avg = sum(s["chars"] for s in second) / len(second)
    if first_avg <= 0 or second_avg >= first_avg * DECAY_RATIO:
        return []
    return [
        {
            "rule_id": RULE_ID,
            "severity": "info",
            "source": "deterministic",
            "message": MESSAGE,
            "detail": {
                "chapters": [s["chapter_number"] for s in samples],
                "window_hours": round(span_hours, 2),
                "first_half_avg_chars": round(first_avg, 1),
                "second_half_avg_chars": round(second_avg, 1),
                "ratio": round(second_avg / first_avg, 3),
            },
        }
    ]


__all__ = [
    "DECAY_RATIO",
    "MIN_SAMPLE_CHAPTERS",
    "WINDOW_HOURS",
    "detect_session_fatigue",
]
