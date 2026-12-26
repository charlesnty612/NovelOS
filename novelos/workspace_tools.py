"""Zero-LLM power tools: full-book search & replace, writing stats, and SQLite WAL backups."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .db import get_book, init_db, now_iso, save_chapter_content


def _compile_pattern(query: str, *, case_sensitive: bool, use_regex: bool) -> re.Pattern[str]:
    if not query:
        raise ValueError("搜索词不能为空")
    flags = 0 if case_sensitive else re.IGNORECASE
    expr = query if use_regex else re.escape(query)
    try:
        return re.compile(expr, flags)
    except re.error as exc:
        raise ValueError(f"无效的正则表达式: {exc}") from exc


def find_in_book_chapters(
    conn: sqlite3.Connection,
    book_id: str,
    query: str,
    *,
    case_sensitive: bool = True,
    use_regex: bool = False,
    include_titles: bool = False,
    max_matches_per_chapter: int = 20,
) -> dict[str, Any]:
    """Scan every chapter of a book for literal or regex matches with short context snippets."""
    get_book(conn, book_id)
    pattern = _compile_pattern(query, case_sensitive=case_sensitive, use_regex=use_regex)
    rows = conn.execute(
        "SELECT id, chapter_no, title, content FROM chapters WHERE book_id = ? ORDER BY chapter_no ASC",
        (book_id,),
    ).fetchall()

    chapter_hits: list[dict[str, Any]] = []
    total_matches = 0
    cap = max(1, min(int(max_matches_per_chapter or 20), 100))

    for r in rows:
        matches: list[dict[str, Any]] = []
        ch_count = 0
        fields: list[tuple[str, str]] = []
        if include_titles:
            fields.append(("title", str(r["title"] or "")))
        fields.append(("content", str(r["content"] or "")))
        for field_name, text in fields:
            if not text:
                continue
            for m in pattern.finditer(text):
                ch_count += 1
                if len(matches) < cap:
                    s, e = m.start(), m.end()
                    matches.append(
                        {
                            "field": field_name,
                            "start": s,
                            "end": e,
                            "match": m.group(0),
                            "before": text[max(0, s - 24) : s].replace("\n", " "),
                            "after": text[e : e + 24].replace("\n", " "),
                        }
                    )
        if ch_count > 0:
            total_matches += ch_count
            chapter_hits.append(
                {
                    "chapter_id": r["id"],
                    "chapter_no": int(r["chapter_no"]),
                    "title": str(r["title"] or ""),
                    "match_count": ch_count,
                    "matches": matches,
                }
            )

    return {
        "book_id": book_id,
        "query": query,
        "case_sensitive": bool(case_sensitive),
        "use_regex": bool(use_regex),
        "include_titles": bool(include_titles),
        "total_matches": total_matches,
        "matched_chapters": len(chapter_hits),
        "chapters": chapter_hits,
    }


def _sub_text(pattern: re.Pattern[str], replace_text: str, text: str, *, use_regex: bool) -> tuple[str, int]:
    try:
        if use_regex:
            return pattern.subn(replace_text, text)
        return pattern.subn(lambda _m: replace_text, text)
    except re.error as exc:
        raise ValueError(f"无效的替换表达式: {exc}") from exc


def replace_in_book_chapters(
    conn: sqlite3.Connection,
    book_id: str,
    find_text: str,
    replace_text: str,
    *,
    case_sensitive: bool = True,
    use_regex: bool = False,
    include_titles: bool = False,
    chapter_ids: list[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Atomically replace text across chapters with automatic per-chapter version snapshots."""
    get_book(conn, book_id)
    pattern = _compile_pattern(find_text, case_sensitive=case_sensitive, use_regex=use_regex)
    target_set = {str(cid).strip() for cid in (chapter_ids or []) if str(cid).strip()} or None

    rows = conn.execute(
        "SELECT id, chapter_no, title, content FROM chapters WHERE book_id = ? ORDER BY chapter_no ASC",
        (book_id,),
    ).fetchall()

    touched: list[dict[str, Any]] = []
    total_replacements = 0
    note = f"全书替换: {find_text[:30]} → {replace_text[:30]}"

    try:
        for r in rows:
            if target_set is not None and r["id"] not in target_set:
                continue
            old_title = str(r["title"] or "")
            old_content = str(r["content"] or "")

            new_title = old_title
            title_count = 0
            if include_titles and old_title:
                new_title, title_count = _sub_text(pattern, replace_text, old_title, use_regex=use_regex)

            new_content = old_content
            content_count = 0
            if old_content:
                new_content, content_count = _sub_text(pattern, replace_text, old_content, use_regex=use_regex)

            ch_repl = title_count + content_count
            if ch_repl <= 0:
                continue
            total_replacements += ch_repl
            if not dry_run:
                save_chapter_content(
                    conn,
                    r["id"],
                    new_content,
                    title=new_title if title_count > 0 else None,
                    source="batch_replace",
                    note=note,
                    snapshot_previous=True,
                    commit=False,
                )
            touched.append(
                {
                    "chapter_id": r["id"],
                    "chapter_no": int(r["chapter_no"]),
                    "title": new_title if title_count > 0 else old_title,
                    "replacements": ch_repl,
                }
            )
        if not dry_run and touched:
            conn.commit()
    except Exception:
        if not dry_run:
            conn.rollback()
        raise

    return {
        "book_id": book_id,
        "dry_run": bool(dry_run),
        "total_replacements": total_replacements,
        "updated_chapters": len(touched),
        "chapters": touched,
    }


def get_writing_stats(
    conn: sqlite3.Connection,
    book_id: str | None = None,
    *,
    days: int = 30,
) -> dict[str, Any]:
    """Aggregate daily writing activity, streak, and goal progress for one book or the library."""
    span = max(7, min(int(days or 30), 90))
    today = datetime.now().date()
    start_date = today - timedelta(days=span - 1)
    today_str = today.strftime("%Y-%m-%d")
    start_str = start_date.strftime("%Y-%m-%d")

    if book_id:
        book = get_book(conn, book_id)
        daily_goal = int(book.get("daily_word_goal") or 3000)
        ch_stats = conn.execute(
            """
            SELECT COUNT(*) AS ch_cnt,
                   COALESCE(SUM(word_count), 0) AS total_words,
                   COALESCE(SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END), 0) AS done_cnt
            FROM chapters WHERE book_id = ?
            """,
            (book_id,),
        ).fetchone()
        log_rows = conn.execute(
            """
            SELECT log_date,
                   SUM(words_added) AS words_added,
                   SUM(words_deleted) AS words_deleted,
                   SUM(net_words) AS net_words,
                   SUM(edits_count) AS edits_count
            FROM writing_logs
            WHERE book_id = ? AND log_date >= ?
            GROUP BY log_date
            """,
            (book_id, start_str),
        ).fetchall()
        active_dates_rows = conn.execute(
            """
            SELECT log_date FROM writing_logs
            WHERE book_id = ?
            GROUP BY log_date
            HAVING SUM(words_added) > 0
            ORDER BY log_date DESC
            """,
            (book_id,),
        ).fetchall()
    else:
        goal_row = conn.execute("SELECT COALESCE(MAX(daily_word_goal), 3000) AS g FROM books").fetchone()
        daily_goal = int(goal_row["g"] or 3000) if goal_row else 3000
        ch_stats = conn.execute(
            """
            SELECT COUNT(*) AS ch_cnt,
                   COALESCE(SUM(word_count), 0) AS total_words,
                   COALESCE(SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END), 0) AS done_cnt
            FROM chapters
            """
        ).fetchone()
        log_rows = conn.execute(
            """
            SELECT log_date,
                   SUM(words_added) AS words_added,
                   SUM(words_deleted) AS words_deleted,
                   SUM(net_words) AS net_words,
                   SUM(edits_count) AS edits_count
            FROM writing_logs
            WHERE log_date >= ?
            GROUP BY log_date
            """,
            (start_str,),
        ).fetchall()
        active_dates_rows = conn.execute(
            """
            SELECT log_date FROM writing_logs
            GROUP BY log_date
            HAVING SUM(words_added) > 0
            ORDER BY log_date DESC
            """
        ).fetchall()

    by_date = {
        str(r["log_date"]): {
            "words_added": int(r["words_added"] or 0),
            "words_deleted": int(r["words_deleted"] or 0),
            "net_words": int(r["net_words"] or 0),
            "edits_count": int(r["edits_count"] or 0),
        }
        for r in log_rows
    }

    daily: list[dict[str, Any]] = []
    period_words_added = 0
    for offset in range(span):
        d_str = (start_date + timedelta(days=offset)).strftime("%Y-%m-%d")
        entry = by_date.get(d_str) or {
            "words_added": 0,
            "words_deleted": 0,
            "net_words": 0,
            "edits_count": 0,
        }
        period_words_added += entry["words_added"]
        daily.append({"date": d_str, **entry})

    active_set = {str(r["log_date"]) for r in active_dates_rows}
    cursor = today if today_str in active_set else (today - timedelta(days=1))
    streak_days = 0
    while cursor.strftime("%Y-%m-%d") in active_set:
        streak_days += 1
        cursor -= timedelta(days=1)

    today_entry = by_date.get(today_str) or {
        "words_added": 0,
        "words_deleted": 0,
        "net_words": 0,
        "edits_count": 0,
    }
    today_progress_pct = round(min(today_entry["words_added"] / max(daily_goal, 1) * 100.0, 999.0), 1)

    return {
        "book_id": book_id,
        "days": span,
        "daily_word_goal": daily_goal,
        "total_words": int(ch_stats["total_words"] or 0) if ch_stats else 0,
        "chapter_count": int(ch_stats["ch_cnt"] or 0) if ch_stats else 0,
        "completed_chapters": int(ch_stats["done_cnt"] or 0) if ch_stats else 0,
        "today_words_added": today_entry["words_added"],
        "today_net_words": today_entry["net_words"],
        "today_edits": today_entry["edits_count"],
        "today_progress_pct": today_progress_pct,
        "period_words_added": period_words_added,
        "streak_days": streak_days,
        "daily": daily,
    }


def _backups_dir(db_path: str) -> Path:
    return Path(db_path).resolve().parent / "backups"


def _parse_backup_tag(stem: str, filename: str) -> str:
    prefix = f"{stem}_"
    base = filename[:-3] if filename.endswith(".db") else filename
    if not base.startswith(prefix):
        return "backup"
    rest = base[len(prefix) :]
    parts = rest.split("_")
    if len(parts) >= 3:
        return "_".join(parts[2:])
    return "backup"


def create_db_backup(db_path: str, *, tag: str = "manual", keep: int = 15) -> dict[str, Any]:
    """Create a consistent online SQLite WAL backup next to the active DB file."""
    if str(db_path) == ":memory:":
        raise ValueError("内存数据库不支持文件备份")
    clean_tag = re.sub(r"[^a-zA-Z0-9_-]+", "", tag or "manual")[:24] or "manual"
    src = Path(db_path).resolve()
    if not src.exists():
        init_db(str(src))
    bdir = _backups_dir(db_path)
    bdir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = bdir / f"{src.stem}_{stamp}_{clean_tag}.db"
    suffix = 1
    while dst.exists():
        dst = bdir / f"{src.stem}_{stamp}_{clean_tag}_{suffix}.db"
        suffix += 1

    src_conn = sqlite3.connect(str(src), timeout=10.0)
    dst_conn = sqlite3.connect(str(dst), timeout=10.0)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    pruned = 0
    keep_n = max(1, int(keep or 15))
    existing = sorted(
        bdir.glob(f"{src.stem}_*.db"),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    for old_file in existing[keep_n:]:
        try:
            old_file.unlink()
            pruned += 1
        except OSError:
            pass

    return {
        "filename": dst.name,
        "path": str(dst),
        "size_bytes": dst.stat().st_size,
        "tag": clean_tag,
        "created_at": now_iso(),
        "pruned": pruned,
    }


def list_db_backups(db_path: str) -> list[dict[str, Any]]:
    """List SQLite backups created for this DB file, newest first."""
    if str(db_path) == ":memory:":
        return []
    src = Path(db_path).resolve()
    bdir = _backups_dir(db_path)
    if not bdir.exists():
        return []
    files = sorted(
        bdir.glob(f"{src.stem}_*.db"),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    out: list[dict[str, Any]] = []
    for f in files:
        st = f.stat()
        created = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(timespec="seconds")
        out.append(
            {
                "filename": f.name,
                "path": str(f),
                "size_bytes": st.st_size,
                "tag": _parse_backup_tag(src.stem, f.name),
                "created_at": created,
            }
        )
    return out


def maybe_auto_daily_backup(db_path: str, *, keep: int = 15) -> dict[str, Any] | None:
    """Create at most one daily automatic backup when starting the server."""
    if str(db_path) == ":memory:":
        return None
    src = Path(db_path).resolve()
    if not src.exists() or src.stat().st_size == 0:
        return None
    bdir = _backups_dir(db_path)
    today_prefix = f"{src.stem}_{datetime.now().strftime('%Y%m%d')}_*_daily"
    if bdir.exists() and any(bdir.glob(f"{today_prefix}*.db")):
        return None
    return create_db_backup(db_path, tag="daily", keep=keep)
