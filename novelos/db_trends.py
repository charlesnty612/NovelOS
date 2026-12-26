"""Topic & Trend Studio SQLite CRUD helpers (zero LLM calls)."""

from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

TREND_SOURCES = ("curated", "live_rss", "agent", "user")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _infer_gf_and_genre(title: str, category: str = "") -> tuple[str, str]:
    raw = str(title or "").strip()
    parts = re.split(r"\s*[+＋]\s*", raw, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[0].strip(), parts[1].strip()
    return "", str(category or "").strip()


def _normalize_trend_source(value: Any) -> str:
    src = str(value or "user").strip()
    return src if src in TREND_SOURCES else "user"


def _clamp_heat(value: Any) -> int:
    try:
        score = int(value)
    except (TypeError, ValueError):
        score = 80
    return max(1, min(100, score))


def list_trends(
    conn: sqlite3.Connection,
    *,
    platform: str = "",
    source: str = "",
    search: str = "",
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    plat = (platform or "").strip()
    src = (source or "").strip()
    q = (search or "").strip()
    if plat and plat != "全部":
        clauses.append("platform = ?")
        params.append(plat)
    if src and src != "all":
        clauses.append("source = ?")
        params.append(src)
    if q:
        like = f"%{q}%"
        clauses.append(
            "(title LIKE ? OR golden_finger LIKE ? OR genre LIKE ? OR category LIKE ? "
            "OR tags LIKE ? OR hook_formula LIKE ? OR sample_idea LIKE ?)"
        )
        params.extend([like] * 7)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM trend_topics {where} "
        "ORDER BY pinned DESC, CASE WHEN source = 'curated' THEN 1 ELSE 0 END ASC, updated_at DESC, heat_score DESC",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_trend(conn: sqlite3.Connection, trend_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM trend_topics WHERE id = ?", (trend_id,)).fetchone()
    if row is None:
        raise KeyError(f"Trend topic not found: {trend_id}")
    return dict(row)


def upsert_trend(conn: sqlite3.Connection, data: dict[str, Any], *, commit: bool = True) -> dict[str, Any]:
    trend_id = str(data.get("id") or "").strip() or None
    platform = str(data.get("platform") or "番茄男频").strip() or "番茄男频"
    gf_in = str(data.get("golden_finger") or "").strip()
    genre_in = str(data.get("genre") or "").strip()
    title = str(data.get("title") or "").strip()
    if not title and gf_in and genre_in:
        title = f"{gf_in} + {genre_in}"
    elif not title and (gf_in or genre_in):
        title = gf_in or genre_in

    existing = None
    if trend_id:
        existing = conn.execute("SELECT * FROM trend_topics WHERE id = ?", (trend_id,)).fetchone()
    if existing is None and title:
        existing = conn.execute(
            "SELECT * FROM trend_topics WHERE platform = ? AND title = ?",
            (platform, title),
        ).fetchone()

    ts = _now_iso()
    if existing is not None:
        target_id = existing["id"]
        sets: list[str] = []
        params: list[Any] = []
        text_fields = (
            "platform", "category", "title", "golden_finger", "genre", "tags", "hook_formula",
            "pitfalls", "sample_idea", "source_url", "published_at",
        )
        strip_fields = ("platform", "title", "golden_finger", "genre", "category", "source_url", "published_at")
        for f in text_fields:
            if f in data and data[f] is not None:
                val = str(data[f]).strip() if f in strip_fields else str(data[f])
                if f == "title" and not val:
                    raise ValueError("trend title cannot be empty")
                sets.append(f"{f} = ?")
                params.append(val)
        if "heat_score" in data and data["heat_score"] is not None:
            sets.append("heat_score = ?")
            params.append(_clamp_heat(data["heat_score"]))
        if "source" in data and data["source"] is not None:
            sets.append("source = ?")
            params.append(_normalize_trend_source(data["source"]))
        if "pinned" in data and data["pinned"] is not None:
            sets.append("pinned = ?")
            params.append(1 if data["pinned"] else 0)
        if sets:
            sets.append("updated_at = ?")
            params.extend([ts, target_id])
            conn.execute(f"UPDATE trend_topics SET {', '.join(sets)} WHERE id = ?", params)
            if commit:
                conn.commit()
        return get_trend(conn, target_id)

    if not title:
        raise ValueError("trend title is required")
    inferred_gf, inferred_genre = _infer_gf_and_genre(title, str(data.get("category") or ""))
    final_gf = gf_in or inferred_gf
    final_genre = genre_in or inferred_genre
    target_id = trend_id or _new_id("trd")
    tags_val = data.get("tags") or ""
    if isinstance(tags_val, list):
        tags_val = ",".join(str(x).strip() for x in tags_val if str(x).strip())
    conn.execute(
        """
        INSERT INTO trend_topics
            (id, platform, category, title, golden_finger, genre, tags, heat_score, hook_formula, pitfalls,
             sample_idea, source, source_url, published_at, pinned, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            target_id,
            platform,
            str(data.get("category") or "").strip(),
            title,
            final_gf,
            final_genre,
            str(tags_val).strip(),
            _clamp_heat(data.get("heat_score", 80)),
            str(data.get("hook_formula") or "").strip(),
            str(data.get("pitfalls") or "").strip(),
            str(data.get("sample_idea") or "").strip(),
            _normalize_trend_source(data.get("source")),
            str(data.get("source_url") or "").strip(),
            str(data.get("published_at") or "").strip(),
            1 if data.get("pinned") else 0,
            ts,
            ts,
        ),
    )
    if commit:
        conn.commit()
    return get_trend(conn, target_id)


def delete_trend(conn: sqlite3.Connection, trend_id: str) -> None:
    get_trend(conn, trend_id)
    conn.execute("DELETE FROM trend_topics WHERE id = ?", (trend_id,))
    conn.commit()


def clear_trends(conn: sqlite3.Connection, *, source: str = "live_rss", keep_pinned: bool = True) -> int:
    src = str(source or "live_rss").strip()
    if src not in ("live_rss", "user", "agent"):
        raise ValueError("clear_trends only supports source in ('live_rss', 'user', 'agent')")
    if keep_pinned:
        cur = conn.execute("DELETE FROM trend_topics WHERE source = ? AND pinned = 0", (src,))
    else:
        cur = conn.execute("DELETE FROM trend_topics WHERE source = ?", (src,))
    conn.commit()
    return int(cur.rowcount or 0)
