"""Long-form structure helpers: volumes, chapter reordering/insertion, temporal character state, and critiques."""

from __future__ import annotations

import json
import sqlite3
from typing import Any


def list_volumes(conn: sqlite3.Connection, book_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT v.*,
               (SELECT COUNT(*) FROM chapters c WHERE c.volume_id = v.id) AS chapter_count,
               (SELECT COALESCE(SUM(c.word_count), 0) FROM chapters c WHERE c.volume_id = v.id) AS word_count
        FROM volumes v
        WHERE v.book_id = ?
        ORDER BY v.volume_no ASC
        """,
        (book_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_volume(conn: sqlite3.Connection, volume_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT v.*,
               (SELECT COUNT(*) FROM chapters c WHERE c.volume_id = v.id) AS chapter_count,
               (SELECT COALESCE(SUM(c.word_count), 0) FROM chapters c WHERE c.volume_id = v.id) AS word_count
        FROM volumes v
        WHERE v.id = ?
        """,
        (volume_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"Volume not found: {volume_id}")
    return dict(row)


def _next_volume_no(conn: sqlite3.Connection, book_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(volume_no), 0) AS m FROM volumes WHERE book_id = ?",
        (book_id,),
    ).fetchone()
    return int(row["m"]) + 1 if row else 1


def upsert_volume(
    conn: sqlite3.Connection,
    book_id: str,
    data: dict[str, Any],
    *,
    commit: bool = True,
) -> dict[str, Any]:
    from .db import _touch_book, get_book, new_id, now_iso

    get_book(conn, book_id)
    vol_id = str(data.get("id") or "").strip() or None
    vol_no_raw = data.get("volume_no")
    vol_no = int(vol_no_raw) if vol_no_raw is not None and str(vol_no_raw).strip() != "" else None
    if vol_no is not None and vol_no < 1:
        raise ValueError("volume_no must be >= 1")

    existing = None
    if vol_id:
        existing = conn.execute(
            "SELECT * FROM volumes WHERE id = ? AND book_id = ?",
            (vol_id, book_id),
        ).fetchone()
    if existing is None and vol_no is not None:
        existing = conn.execute(
            "SELECT * FROM volumes WHERE book_id = ? AND volume_no = ?",
            (book_id, vol_no),
        ).fetchone()

    ts = now_iso()
    if existing is not None:
        target_id = existing["id"]
        sets: list[str] = []
        params: list[Any] = []
        if vol_no is not None and vol_no != int(existing["volume_no"]):
            conflict = conn.execute(
                "SELECT id FROM volumes WHERE book_id = ? AND volume_no = ? AND id != ?",
                (book_id, vol_no, target_id),
            ).fetchone()
            if conflict is not None:
                raise ValueError(f"Volume {vol_no} already exists in book {book_id}")
            sets.append("volume_no = ?")
            params.append(vol_no)
        for field in ("title", "summary", "goal"):
            if field in data and data[field] is not None:
                val = str(data[field]).strip() if field == "title" else str(data[field])
                sets.append(f"{field} = ?")
                params.append(val)
        if sets:
            sets.append("updated_at = ?")
            params.extend([ts, target_id])
            conn.execute(f"UPDATE volumes SET {', '.join(sets)} WHERE id = ?", params)
            _touch_book(conn, book_id)
            if commit:
                conn.commit()
        return get_volume(conn, target_id)

    final_no = vol_no if vol_no is not None else _next_volume_no(conn, book_id)
    target_id = vol_id or new_id("vol")
    title = str(data.get("title") or "").strip() or f"第{final_no}卷"
    try:
        conn.execute(
            """
            INSERT INTO volumes (id, book_id, volume_no, title, summary, goal, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                target_id,
                book_id,
                final_no,
                title,
                str(data.get("summary") or ""),
                str(data.get("goal") or ""),
                ts,
                ts,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"Volume {final_no} already exists in book {book_id}") from exc
    _touch_book(conn, book_id)
    if commit:
        conn.commit()
    return get_volume(conn, target_id)


def delete_volume(conn: sqlite3.Connection, volume_id: str) -> None:
    from .db import _touch_book

    vol = get_volume(conn, volume_id)
    conn.execute("UPDATE chapters SET volume_id = NULL WHERE volume_id = ?", (volume_id,))
    conn.execute("DELETE FROM volumes WHERE id = ?", (volume_id,))
    _touch_book(conn, vol["book_id"])
    conn.commit()


def reorder_chapters(
    conn: sqlite3.Connection,
    book_id: str,
    chapter_ids: list[str],
) -> list[dict[str, Any]]:
    """Reorder all chapters of a book in one transaction and remap chapter_no references."""
    from .db import _touch_book, get_book, list_chapters, now_iso

    get_book(conn, book_id)
    existing_rows = conn.execute(
        "SELECT id, chapter_no FROM chapters WHERE book_id = ? ORDER BY chapter_no ASC",
        (book_id,),
    ).fetchall()
    existing_ids = [str(r["id"]) for r in existing_rows]
    existing_set = set(existing_ids)

    ordered = [str(cid).strip() for cid in chapter_ids if str(cid).strip()]
    if len(ordered) != len(set(ordered)):
        raise ValueError("chapter_ids contains duplicates")
    if set(ordered) != existing_set:
        raise ValueError("chapter_ids must contain the exact set of chapters in this book")

    if not ordered:
        return []

    old_no_by_id = {str(r["id"]): int(r["chapter_no"]) for r in existing_rows}
    old_to_new: dict[int, int] = {
        old_no_by_id[cid]: idx for idx, cid in enumerate(ordered, start=1)
    }
    ts = now_iso()

    try:
        # Phase 1: move chapters to negative temp numbers to avoid UNIQUE(book_id, chapter_no) clashes.
        for idx, cid in enumerate(ordered, start=1):
            conn.execute(
                "UPDATE chapters SET chapter_no = ?, updated_at = ? WHERE id = ?",
                (-idx, ts, cid),
            )
        # Phase 2: assign final sequential chapter numbers 1..N.
        for idx, cid in enumerate(ordered, start=1):
            conn.execute(
                "UPDATE chapters SET chapter_no = ? WHERE id = ?",
                (idx, cid),
            )

        # Remap character_state_history.chapter_no (2-phase to avoid UNIQUE(character_id, chapter_no) clashes).
        hist_rows = conn.execute(
            "SELECT id, chapter_no FROM character_state_history WHERE book_id = ?",
            (book_id,),
        ).fetchall()
        moved_hist = [
            (str(r["id"]), old_to_new[int(r["chapter_no"])])
            for r in hist_rows
            if int(r["chapter_no"]) in old_to_new and old_to_new[int(r["chapter_no"])] != int(r["chapter_no"])
        ]
        if moved_hist:
            for i, (hid, _new_no) in enumerate(moved_hist, start=1):
                conn.execute(
                    "UPDATE character_state_history SET chapter_no = ? WHERE id = ?",
                    (-i, hid),
                )
            for hid, new_no in moved_hist:
                conn.execute(
                    "UPDATE character_state_history SET chapter_no = ? WHERE id = ?",
                    (new_no, hid),
                )

        # Remap plot_threads.introduced_chapter for moved chapters.
        thread_rows = conn.execute(
            "SELECT id, introduced_chapter FROM plot_threads WHERE book_id = ? AND introduced_chapter IS NOT NULL",
            (book_id,),
        ).fetchall()
        for r in thread_rows:
            old_intro = int(r["introduced_chapter"])
            if old_intro in old_to_new and old_to_new[old_intro] != old_intro:
                conn.execute(
                    "UPDATE plot_threads SET introduced_chapter = ?, updated_at = ? WHERE id = ?",
                    (old_to_new[old_intro], ts, r["id"]),
                )

        _touch_book(conn, book_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return list_chapters(conn, book_id, include_content=False)


def insert_chapter_at(
    conn: sqlite3.Connection,
    book_id: str,
    *,
    after_chapter_no: int = 0,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Insert a new chapter right after `after_chapter_no`, shifting subsequent chapters up by 1."""
    from .db import _touch_book, create_chapter, get_book, now_iso

    get_book(conn, book_id)
    max_row = conn.execute(
        "SELECT COALESCE(MAX(chapter_no), 0) AS m FROM chapters WHERE book_id = ?",
        (book_id,),
    ).fetchone()
    max_no = int(max_row["m"]) if max_row else 0
    target_no = max(1, min(max_no + 1, int(after_chapter_no) + 1))
    ts = now_iso()

    try:
        to_shift = conn.execute(
            "SELECT id, chapter_no FROM chapters WHERE book_id = ? AND chapter_no >= ? ORDER BY chapter_no DESC",
            (book_id, target_no),
        ).fetchall()
        if to_shift:
            # 2-phase shift avoids UNIQUE(book_id, chapter_no) conflicts.
            for r in to_shift:
                conn.execute(
                    "UPDATE chapters SET chapter_no = ?, updated_at = ? WHERE id = ?",
                    (-(int(r["chapter_no"]) + 1), ts, r["id"]),
                )
            for r in to_shift:
                conn.execute(
                    "UPDATE chapters SET chapter_no = ? WHERE id = ?",
                    (int(r["chapter_no"]) + 1, r["id"]),
                )

        hist_shift = conn.execute(
            """
            SELECT id, chapter_no FROM character_state_history
            WHERE book_id = ? AND chapter_no >= ?
            ORDER BY chapter_no DESC
            """,
            (book_id, target_no),
        ).fetchall()
        if hist_shift:
            for r in hist_shift:
                conn.execute(
                    "UPDATE character_state_history SET chapter_no = ? WHERE id = ?",
                    (-(int(r["chapter_no"]) + 1), r["id"]),
                )
            for r in hist_shift:
                conn.execute(
                    "UPDATE character_state_history SET chapter_no = ? WHERE id = ?",
                    (int(r["chapter_no"]) + 1, r["id"]),
                )

        conn.execute(
            """
            UPDATE plot_threads
            SET introduced_chapter = introduced_chapter + 1, updated_at = ?
            WHERE book_id = ? AND introduced_chapter IS NOT NULL AND introduced_chapter >= ?
            """,
            (ts, book_id, target_no),
        )

        payload = dict(data or {})
        payload["chapter_no"] = target_no
        created = create_chapter(conn, book_id, payload, commit=False)
        _touch_book(conn, book_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return created


def upsert_character_state_snapshot(
    conn: sqlite3.Connection,
    book_id: str,
    character_id: str,
    chapter_no: int,
    state: str,
    reason: str = "",
) -> bool:
    """Record a character's state at `chapter_no`.

    Returns True if `chapter_no` is the latest known snapshot (so caller should update
    `characters.current_state`), False if a newer chapter snapshot already exists.
    """
    from .db import new_id, now_iso

    cleaned_state = (state or "").strip()
    if not cleaned_state:
        return False
    conn.execute(
        """
        INSERT INTO character_state_history
            (id, book_id, character_id, chapter_no, state, reason, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(character_id, chapter_no) DO UPDATE SET
            state = excluded.state,
            reason = excluded.reason,
            created_at = excluded.created_at
        """,
        (new_id("csh"), book_id, character_id, int(chapter_no), cleaned_state, (reason or "").strip(), now_iso()),
    )
    later = conn.execute(
        "SELECT 1 FROM character_state_history WHERE character_id = ? AND chapter_no > ? LIMIT 1",
        (character_id, int(chapter_no)),
    ).fetchone()
    return later is None


def get_character_states_before_chapter(
    conn: sqlite3.Connection,
    book_id: str,
    current_chapter_no: int,
) -> dict[str, str]:
    """Return point-in-time state overrides keyed by character_id.

    Characters with NO history rows are omitted so callers fall back to `characters.current_state`.
    Characters with history rows exclusively at chapter_no >= current_chapter_no map to ''
    so future spoiler states do not leak into earlier chapter briefs.
    """
    rows = conn.execute(
        """
        SELECT character_id, chapter_no, state
        FROM character_state_history
        WHERE book_id = ?
        ORDER BY character_id ASC, chapter_no ASC
        """,
        (book_id,),
    ).fetchall()
    if not rows:
        return {}

    overrides: dict[str, str] = {}
    for r in rows:
        cid = str(r["character_id"])
        cno = int(r["chapter_no"])
        overrides.setdefault(cid, "")
        if cno < int(current_chapter_no):
            overrides[cid] = str(r["state"] or "")
    return overrides


def save_chapter_critique(
    conn: sqlite3.Connection,
    book_id: str,
    chapter_id: str,
    focus: str,
    result_dict: dict[str, Any],
    model: str = "",
    *,
    commit: bool = True,
) -> dict[str, Any]:
    from .db import new_id, now_iso

    cid = new_id("crt")
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO chapter_critiques (id, book_id, chapter_id, focus, result_json, model, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (cid, book_id, chapter_id, (focus or "").strip(), json.dumps(result_dict, ensure_ascii=False), model or "", ts),
    )
    if commit:
        conn.commit()
    row = conn.execute("SELECT * FROM chapter_critiques WHERE id = ?", (cid,)).fetchone()
    return _deserialize_critique(row)


def _deserialize_critique(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        parsed = json.loads(d.get("result_json") or "{}")
        d["critique"] = parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        d["critique"] = {}
    return d


def list_chapter_critiques(
    conn: sqlite3.Connection,
    chapter_id: str,
    *,
    limit: int = 10,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM chapter_critiques
        WHERE chapter_id = ?
        ORDER BY created_at DESC
        LIMIT ?
        """,
        (chapter_id, max(1, min(50, int(limit)))),
    ).fetchall()
    return [_deserialize_critique(r) for r in rows]
