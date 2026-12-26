"""SQLite schema, CRUD, versioning, FTS5 search, and atomic memory commit."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DEFAULT_MINIMAX_MODELS, DEFAULT_MODEL_SETTINGS, DEFAULT_SEARCH_SETTINGS
from .db_settings import (
    SEARCH_PROVIDERS,
    activate_llm_profile,
    create_llm_profile,
    delete_llm_profile,
    get_book_usage_summary,
    get_global_usage_summary,
    get_llm_profile,
    get_llm_settings,
    get_search_settings,
    list_llm_profiles,
    log_usage,
    resolve_search_credentials,
    update_llm_profile,
    update_llm_settings,
    update_search_settings,
)
from .db_trends import (
    TREND_SOURCES,
    _clamp_heat,
    _infer_gf_and_genre,
    _normalize_trend_source,
    clear_trends,
    delete_trend,
    get_trend,
    list_trends,
    upsert_trend,
)

LORE_CATEGORIES = ("world_rule", "location", "faction", "item", "timeline")
THREAD_KINDS = ("foreshadow", "main_plot", "subplot", "debt")
THREAD_STATUSES = ("open", "escalated", "resolved", "dropped")
CHAPTER_STATUSES = ("outline", "draft", "revised", "done")
VERSION_SOURCES = (
    "manual", "ai_draft", "ai_revise", "ai_rewrite", "agent_write", "agent_patch", "batch_replace", "restore"
)
PROPOSAL_STATUSES = ("pending", "applied", "dismissed")

__all__ = [
    "LORE_CATEGORIES",
    "THREAD_KINDS",
    "THREAD_STATUSES",
    "CHAPTER_STATUSES",
    "VERSION_SOURCES",
    "PROPOSAL_STATUSES",
    "TREND_SOURCES",
    "SEARCH_PROVIDERS",
    "get_llm_settings",
    "update_llm_settings",
    "list_llm_profiles",
    "get_llm_profile",
    "create_llm_profile",
    "update_llm_profile",
    "activate_llm_profile",
    "delete_llm_profile",
    "get_search_settings",
    "update_search_settings",
    "resolve_search_credentials",
    "log_usage",
    "get_book_usage_summary",
    "get_global_usage_summary",
    "list_trends",
    "get_trend",
    "upsert_trend",
    "delete_trend",
    "clear_trends",
    "_clamp_heat",
    "_infer_gf_and_genre",
    "_normalize_trend_source",
]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS books (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    genre TEXT NOT NULL DEFAULT '',
    premise TEXT NOT NULL DEFAULT '',
    writing_rules TEXT NOT NULL DEFAULT '',
    style_sample TEXT NOT NULL DEFAULT '',
    pov TEXT NOT NULL DEFAULT '第三人称限知',
    target_chapter_words INTEGER NOT NULL DEFAULT 2800,
    daily_word_goal INTEGER NOT NULL DEFAULT 3000,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS writing_logs (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    log_date TEXT NOT NULL,
    words_added INTEGER NOT NULL DEFAULT 0,
    words_deleted INTEGER NOT NULL DEFAULT 0,
    net_words INTEGER NOT NULL DEFAULT 0,
    edits_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE(book_id, log_date)
);
CREATE INDEX IF NOT EXISTS idx_writing_logs_book_date ON writing_logs(book_id, log_date DESC);

CREATE TABLE IF NOT EXISTS characters (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '配角',
    profile TEXT NOT NULL DEFAULT '',
    voice TEXT NOT NULL DEFAULT '',
    secrets TEXT NOT NULL DEFAULT '',
    relationships TEXT NOT NULL DEFAULT '',
    current_state TEXT NOT NULL DEFAULT '',
    always_include INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_characters_book ON characters(book_id);

CREATE TABLE IF NOT EXISTS lore_entries (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    category TEXT NOT NULL DEFAULT 'world_rule',
    title TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    keywords TEXT NOT NULL DEFAULT '',
    always_include INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lore_book ON lore_entries(book_id);

CREATE TABLE IF NOT EXISTS plot_threads (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'foreshadow',
    status TEXT NOT NULL DEFAULT 'open',
    description TEXT NOT NULL DEFAULT '',
    introduced_chapter INTEGER,
    payoff_plan TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_threads_book ON plot_threads(book_id);

CREATE TABLE IF NOT EXISTS volumes (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    volume_no INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    goal TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(book_id, volume_no)
);
CREATE INDEX IF NOT EXISTS idx_volumes_book_no ON volumes(book_id, volume_no);

CREATE TABLE IF NOT EXISTS character_state_history (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    chapter_no INTEGER NOT NULL,
    state TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(character_id, chapter_no)
);
CREATE INDEX IF NOT EXISTS idx_char_state_hist_char ON character_state_history(book_id, character_id, chapter_no);

CREATE TABLE IF NOT EXISTS chapter_critiques (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chapter_id TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    focus TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_critiques_chapter ON chapter_critiques(chapter_id, created_at DESC);

CREATE TABLE IF NOT EXISTS chapters (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    volume_id TEXT REFERENCES volumes(id) ON DELETE SET NULL,
    chapter_no INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    outline TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    timeline_marker TEXT NOT NULL DEFAULT '',
    word_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'outline',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(book_id, chapter_no)
);
CREATE INDEX IF NOT EXISTS idx_chapters_book_no ON chapters(book_id, chapter_no);

CREATE TABLE IF NOT EXISTS chapter_versions (
    id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    word_count INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'manual',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_versions_chapter ON chapter_versions(chapter_id, created_at DESC);

CREATE TABLE IF NOT EXISTS memory_proposals (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chapter_id TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    applied_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_proposals_chapter ON memory_proposals(chapter_id, created_at DESC);

CREATE TABLE IF NOT EXISTS llm_settings (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL DEFAULT 'openai_compatible',
    base_url TEXT NOT NULL,
    model TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT '',
    temperature REAL NOT NULL DEFAULT 0.85,
    max_tokens INTEGER NOT NULL DEFAULT 16384,
    timeout_s INTEGER NOT NULL DEFAULT 300,
    reasoning_effort TEXT NOT NULL DEFAULT 'low',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_profiles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'openai_compatible',
    base_url TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL,
    models_json TEXT NOT NULL DEFAULT '[]',
    temperature REAL NOT NULL DEFAULT 0.85,
    max_tokens INTEGER NOT NULL DEFAULT 16384,
    timeout_s INTEGER NOT NULL DEFAULT 300,
    reasoning_effort TEXT NOT NULL DEFAULT 'low',
    is_active INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS search_settings (
    id TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 1,
    provider TEXT NOT NULL DEFAULT 'minimax',
    base_url TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT '',
    max_results INTEGER NOT NULL DEFAULT 6,
    timeout_s INTEGER NOT NULL DEFAULT 15,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_logs (
    id TEXT PRIMARY KEY,
    book_id TEXT,
    chapter_id TEXT,
    task TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    ttft_ms INTEGER NOT NULL DEFAULT 0,
    tokens_per_sec REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_book ON usage_logs(book_id, created_at DESC);

CREATE TABLE IF NOT EXISTS trend_topics (
    id TEXT PRIMARY KEY,
    platform TEXT NOT NULL DEFAULT '番茄男频',
    category TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    golden_finger TEXT NOT NULL DEFAULT '',
    genre TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    heat_score INTEGER NOT NULL DEFAULT 80,
    hook_formula TEXT NOT NULL DEFAULT '',
    pitfalls TEXT NOT NULL DEFAULT '',
    sample_idea TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'curated',
    source_url TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trends_platform ON trend_topics(platform, pinned DESC, heat_score DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS chapters_fts USING fts5(
    chapter_id UNINDEXED,
    book_id UNINDEXED,
    title,
    content,
    tokenize='unicode61'
);
"""


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def count_words(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def get_conn(db_path: str) -> sqlite3.Connection:
    path = Path(db_path)
    if str(db_path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(db_path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(db_path: str) -> None:
    conn = get_conn(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        bcols = {r["name"] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
        if "daily_word_goal" not in bcols:
            conn.execute("ALTER TABLE books ADD COLUMN daily_word_goal INTEGER NOT NULL DEFAULT 3000")
        ccols = {r["name"] for r in conn.execute("PRAGMA table_info(chapters)").fetchall()}
        if "volume_id" not in ccols:
            conn.execute("ALTER TABLE chapters ADD COLUMN volume_id TEXT REFERENCES volumes(id) ON DELETE SET NULL")

        cols = {r["name"] for r in conn.execute("PRAGMA table_info(llm_settings)").fetchall()}
        if "reasoning_effort" not in cols:
            conn.execute("ALTER TABLE llm_settings ADD COLUMN reasoning_effort TEXT NOT NULL DEFAULT 'low'")
        ucols = {r["name"] for r in conn.execute("PRAGMA table_info(usage_logs)").fetchall()}
        for cname, cdef in (
            ("reasoning_tokens", "INTEGER NOT NULL DEFAULT 0"),
            ("ttft_ms", "INTEGER NOT NULL DEFAULT 0"),
            ("tokens_per_sec", "REAL NOT NULL DEFAULT 0.0"),
        ):
            if cname not in ucols:
                conn.execute(f"ALTER TABLE usage_logs ADD COLUMN {cname} {cdef}")
        row = conn.execute("SELECT id FROM llm_settings WHERE id = 'default'").fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO llm_settings
                    (id, provider, base_url, model, api_key, temperature, max_tokens, timeout_s,
                     reasoning_effort, updated_at)
                VALUES ('default', ?, ?, ?, '', ?, ?, ?, ?, ?)
                """,
                (
                    DEFAULT_MODEL_SETTINGS["provider"],
                    DEFAULT_MODEL_SETTINGS["base_url"],
                    DEFAULT_MODEL_SETTINGS["model"],
                    DEFAULT_MODEL_SETTINGS["temperature"],
                    DEFAULT_MODEL_SETTINGS["max_tokens"],
                    DEFAULT_MODEL_SETTINGS["timeout_s"],
                    DEFAULT_MODEL_SETTINGS["reasoning_effort"],
                    now_iso(),
                ),
            )
        tcols = {r["name"] for r in conn.execute("PRAGMA table_info(trend_topics)").fetchall()}
        for cname, cdef in (
            ("golden_finger", "TEXT NOT NULL DEFAULT ''"),
            ("genre", "TEXT NOT NULL DEFAULT ''"),
        ):
            if cname not in tcols:
                conn.execute(f"ALTER TABLE trend_topics ADD COLUMN {cname} {cdef}")

        # Backfill non-curated legacy rows missing golden_finger / genre
        legacy_rows = conn.execute(
            "SELECT id, title, category, genre FROM trend_topics WHERE source != 'curated' AND golden_finger = ''"
        ).fetchall()
        for lr in legacy_rows:
            gf, gn = _infer_gf_and_genre(lr["title"], lr["category"])
            eff_gn = str(lr["genre"] or "").strip() or gn
            if gf or (eff_gn and not lr["genre"]):
                conn.execute(
                    "UPDATE trend_topics SET golden_finger = ?, genre = ? WHERE id = ?",
                    (gf, eff_gn, lr["id"]),
                )

        from .trends import seed_curated_trends

        seed_curated_trends(conn)

        prof_count = int(conn.execute("SELECT COUNT(*) FROM llm_profiles").fetchone()[0])
        if prof_count == 0:
            cur = get_llm_settings(conn)
            ts = now_iso()
            default_models = DEFAULT_MINIMAX_MODELS if "minimax" in cur["base_url"].lower() else [cur["model"]]
            if cur["model"] and cur["model"] not in default_models:
                default_models = [cur["model"], *default_models]
            prof_name = "MiniMax" if "minimax" in cur["base_url"].lower() else "默认厂商"
            conn.execute(
                """
                INSERT INTO llm_profiles
                    (id, name, provider, base_url, api_key, model, models_json,
                     temperature, max_tokens, timeout_s, reasoning_effort, is_active, created_at, updated_at)
                VALUES ('prof_minimax', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    prof_name,
                    cur["provider"],
                    cur["base_url"],
                    cur["api_key"],
                    cur["model"],
                    json.dumps(default_models, ensure_ascii=False),
                    cur["temperature"],
                    cur["max_tokens"],
                    cur["timeout_s"],
                    cur["reasoning_effort"],
                    ts,
                    ts,
                ),
            )

        srow = conn.execute("SELECT id FROM search_settings WHERE id = 'default'").fetchone()
        if srow is None:
            conn.execute(
                """
                INSERT INTO search_settings
                    (id, enabled, provider, base_url, api_key, max_results, timeout_s, updated_at)
                VALUES ('default', ?, ?, ?, '', ?, ?, ?)
                """,
                (
                    DEFAULT_SEARCH_SETTINGS["enabled"],
                    DEFAULT_SEARCH_SETTINGS["provider"],
                    DEFAULT_SEARCH_SETTINGS["base_url"],
                    DEFAULT_SEARCH_SETTINGS["max_results"],
                    DEFAULT_SEARCH_SETTINGS["timeout_s"],
                    now_iso(),
                ),
            )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# FTS5 helpers (explicit sync inside caller transaction)
# ---------------------------------------------------------------------------


def sync_chapter_fts(conn: sqlite3.Connection, chapter_id: str, book_id: str, title: str, content: str) -> None:
    conn.execute("DELETE FROM chapters_fts WHERE chapter_id = ?", (chapter_id,))
    if (title or "").strip() or (content or "").strip():
        conn.execute(
            "INSERT INTO chapters_fts (chapter_id, book_id, title, content) VALUES (?, ?, ?, ?)",
            (chapter_id, book_id, title or "", content or ""),
        )


def delete_chapter_fts(conn: sqlite3.Connection, chapter_id: str) -> None:
    conn.execute("DELETE FROM chapters_fts WHERE chapter_id = ?", (chapter_id,))


def _fts_query_terms(raw: str) -> list[str]:
    """Extract safe FTS5 terms from Chinese/English text (with bigrams for long CJK phrases)."""
    tokens = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]{2,}", raw or "")
    seen: set[str] = set()
    terms: list[str] = []

    def _add(tok: str) -> None:
        key = tok.lower()
        if key not in seen and tok:
            seen.add(key)
            terms.append(tok)

    for tok in tokens:
        if len(tok) <= 6 or not re.fullmatch(r"[\u4e00-\u9fff]+", tok):
            _add(tok)
        if re.fullmatch(r"[\u4e00-\u9fff]+", tok) and len(tok) > 4:
            # Overlapping 2-char shingles let Chinese substring recall match nouns inside long clauses.
            for i in range(0, len(tok) - 1):
                bi = tok[i : i + 2]
                stop_bi = {
                    "上的", "下的", "中的", "里的", "他的", "她的",
                    "这个", "那个", "什么", "如何", "怎么", "逼问", "发现",
                }
                if bi in stop_bi:
                    continue
                _add(bi)
                if len(terms) >= 16:
                    return terms
        if len(terms) >= 16:
            break
    return terms


def _search_fts_chapters(
    conn: sqlite3.Connection,
    book_id: str,
    query: str,
    *,
    max_chapter_no: int | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    terms = _fts_query_terms(query)
    if not terms:
        return []
    match_expr = " OR ".join(f'"{t}"' for t in terms)
    hits: list[dict[str, Any]] = []
    try:
        rows = conn.execute(
            """
            SELECT c.id AS chapter_id, c.chapter_no, c.title, c.content,
                   bm25(chapters_fts) AS rank
            FROM chapters_fts
            JOIN chapters c ON c.id = chapters_fts.chapter_id
            WHERE chapters_fts.book_id = ? AND chapters_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (book_id, match_expr, limit * 3),
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []

    for r in rows:
        if max_chapter_no is not None and r["chapter_no"] >= max_chapter_no:
            continue
        snippet = _extract_snippet(r["content"] or "", terms, width=220)
        hits.append(
            {
                "chapter_id": r["chapter_id"],
                "chapter_no": r["chapter_no"],
                "title": r["title"],
                "snippet": snippet,
            }
        )
        if len(hits) >= limit:
            break

    if hits:
        return hits

    # Fallback for Chinese unsegmented substrings (unicode61 treats whole phrases as 1 token).
    sub_terms = terms[:12]
    clause = " OR ".join("content LIKE ? OR title LIKE ?" for _ in sub_terms)
    params: list[Any] = [book_id]
    for t in sub_terms:
        like = f"%{t}%"
        params.extend([like, like])
    cond_no = "AND chapter_no < ?" if max_chapter_no is not None else ""
    if max_chapter_no is not None:
        params.append(max_chapter_no)
    rows = conn.execute(
        f"""
        SELECT id AS chapter_id, chapter_no, title, content
        FROM chapters
        WHERE book_id = ? AND ({clause}) {cond_no}
        ORDER BY chapter_no DESC
        """,
        params,
    ).fetchall()
    scored: list[tuple[int, int, sqlite3.Row]] = []
    for r in rows:
        blob = f"{r['title'] or ''}\n{r['content'] or ''}"
        score = sum(1 for t in sub_terms if t in blob)
        scored.append((score, int(r["chapter_no"]), r))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    for _score, _cno, r in scored[:limit]:
        matched = [t for t in sub_terms if t in (r["content"] or "")] or sub_terms
        hits.append(
            {
                "chapter_id": r["chapter_id"],
                "chapter_no": r["chapter_no"],
                "title": r["title"],
                "snippet": _extract_snippet(r["content"] or "", matched, width=220),
            }
        )
    return hits


def _extract_snippet(text: str, terms: list[str], width: int = 220) -> str:
    if not text:
        return ""
    pos = -1
    for t in terms:
        idx = text.find(t)
        if idx >= 0:
            pos = idx
            break
    if pos < 0:
        return text[:width].strip()
    half = width // 2
    start = max(0, pos - half)
    end = min(len(text), start + width)
    snippet = text[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(text):
        snippet = snippet + "…"
    return snippet


# ---------------------------------------------------------------------------
# Books
# ---------------------------------------------------------------------------


def list_books(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT b.*,
               (SELECT COUNT(*) FROM chapters c WHERE c.book_id = b.id) AS chapter_count,
               (SELECT COALESCE(SUM(c.word_count), 0) FROM chapters c WHERE c.book_id = b.id) AS total_words
        FROM books b
        ORDER BY b.updated_at DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_book(conn: sqlite3.Connection, book_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT b.*,
               (SELECT COUNT(*) FROM chapters c WHERE c.book_id = b.id) AS chapter_count,
               (SELECT COALESCE(SUM(c.word_count), 0) FROM chapters c WHERE c.book_id = b.id) AS total_words
        FROM books b WHERE b.id = ?
        """,
        (book_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"Book not found: {book_id}")
    return dict(row)


def create_book(conn: sqlite3.Connection, data: dict[str, Any], *, commit: bool = True) -> dict[str, Any]:
    title = str(data.get("title") or "").strip()
    if not title:
        raise ValueError("book title is required")
    book_id = new_id("book")
    ts = now_iso()
    target = int(data.get("target_chapter_words") or 2800)
    if target < 200:
        raise ValueError("target_chapter_words must be >= 200")
    daily_goal = int(data.get("daily_word_goal") or 3000)
    if daily_goal < 100 or daily_goal > 100000:
        raise ValueError("daily_word_goal must be between 100 and 100000")
    conn.execute(
        """
        INSERT INTO books
            (id, title, genre, premise, writing_rules, style_sample, pov, target_chapter_words,
             daily_word_goal, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            book_id,
            title,
            str(data.get("genre") or "").strip(),
            str(data.get("premise") or "").strip(),
            str(data.get("writing_rules") or "").strip(),
            str(data.get("style_sample") or "").strip(),
            str(data.get("pov") or "第三人称限知").strip() or "第三人称限知",
            target,
            daily_goal,
            ts,
            ts,
        ),
    )
    if commit:
        conn.commit()
    return get_book(conn, book_id)


def update_book(conn: sqlite3.Connection, book_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    get_book(conn, book_id)
    allowed = (
        "title", "genre", "premise", "writing_rules", "style_sample",
        "pov", "target_chapter_words", "daily_word_goal",
    )
    sets: list[str] = []
    params: list[Any] = []
    for k in allowed:
        if k in patch and patch[k] is not None:
            if k == "title":
                val = str(patch[k]).strip()
                if not val:
                    raise ValueError("book title cannot be empty")
                params.append(val)
            elif k == "target_chapter_words":
                val = int(patch[k])
                if val < 200:
                    raise ValueError("target_chapter_words must be >= 200")
                params.append(val)
            elif k == "daily_word_goal":
                val = int(patch[k])
                if val < 100 or val > 100000:
                    raise ValueError("daily_word_goal must be between 100 and 100000")
                params.append(val)
            else:
                params.append(str(patch[k]))
            sets.append(f"{k} = ?")
    if sets:
        sets.append("updated_at = ?")
        params.extend([now_iso(), book_id])
        conn.execute(f"UPDATE books SET {', '.join(sets)} WHERE id = ?", params)
        conn.commit()
    return get_book(conn, book_id)


def delete_book(conn: sqlite3.Connection, book_id: str) -> None:
    get_book(conn, book_id)
    conn.execute("DELETE FROM chapters_fts WHERE book_id = ?", (book_id,))
    conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
    conn.commit()


def _touch_book(conn: sqlite3.Connection, book_id: str) -> None:
    conn.execute("UPDATE books SET updated_at = ? WHERE id = ?", (now_iso(), book_id))


def init_book_bundle(conn: sqlite3.Connection, spec: dict[str, Any]) -> dict[str, Any]:
    """Atomically create a book with initial characters, lore, plot threads, and chapters."""
    try:
        book = create_book(conn, spec, commit=False)
        book_id = book["id"]
        characters = [
            upsert_character(conn, book_id, item, commit=False)
            for item in (spec.get("characters") or [])
            if isinstance(item, dict) and str(item.get("name") or "").strip()
        ]
        lore = [
            upsert_lore(conn, book_id, item, commit=False)
            for item in (spec.get("lore") or [])
            if isinstance(item, dict) and str(item.get("title") or "").strip()
        ]
        threads = [
            upsert_thread(conn, book_id, item, commit=False)
            for item in (spec.get("threads") or [])
            if isinstance(item, dict) and str(item.get("title") or "").strip()
        ]
        chapters = []
        for idx, item in enumerate(spec.get("chapters") or [], start=1):
            if not isinstance(item, dict):
                continue
            ch_data = dict(item)
            ch_data.setdefault("chapter_no", idx)
            chapters.append(create_chapter(conn, book_id, ch_data, commit=False))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {
        "book": get_book(conn, book_id),
        "characters": characters,
        "lore": lore,
        "threads": threads,
        "chapters": chapters,
    }


def get_book_overview(conn: sqlite3.Connection, book_id: str) -> dict[str, Any]:
    from .longform import list_volumes

    book = get_book(conn, book_id)
    return {
        "book": book,
        "volumes": list_volumes(conn, book_id),
        "characters": list_characters(conn, book_id),
        "lore": list_lore(conn, book_id),
        "threads": list_threads(conn, book_id),
        "chapters": list_chapters(conn, book_id, include_content=False),
    }


# ---------------------------------------------------------------------------
# Characters
# ---------------------------------------------------------------------------


def list_characters(conn: sqlite3.Connection, book_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM characters WHERE book_id = ? ORDER BY always_include DESC, created_at ASC",
        (book_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_character(conn: sqlite3.Connection, char_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM characters WHERE id = ?", (char_id,)).fetchone()
    if row is None:
        raise KeyError(f"Character not found: {char_id}")
    return dict(row)


def upsert_character(
    conn: sqlite3.Connection,
    book_id: str,
    data: dict[str, Any],
    *,
    commit: bool = True,
) -> dict[str, Any]:
    get_book(conn, book_id)
    char_id = str(data.get("id") or "").strip() or None
    name = str(data.get("name") or "").strip()
    existing = None
    if char_id:
        existing = conn.execute("SELECT * FROM characters WHERE id = ? AND book_id = ?", (char_id, book_id)).fetchone()
    if existing is None and name:
        existing = conn.execute(
            "SELECT * FROM characters WHERE book_id = ? AND name = ?", (book_id, name)
        ).fetchone()
    ts = now_iso()
    if existing is not None:
        target_id = existing["id"]
        fields = ("name", "role", "profile", "voice", "secrets", "relationships", "current_state")
        sets: list[str] = []
        params: list[Any] = []
        for f in fields:
            if f in data and data[f] is not None:
                val = str(data[f]).strip() if f == "name" else str(data[f])
                if f == "name" and not val:
                    raise ValueError("character name cannot be empty")
                sets.append(f"{f} = ?")
                params.append(val)
        if "always_include" in data and data["always_include"] is not None:
            sets.append("always_include = ?")
            params.append(1 if data["always_include"] else 0)
        if sets:
            sets.append("updated_at = ?")
            params.extend([ts, target_id])
            conn.execute(f"UPDATE characters SET {', '.join(sets)} WHERE id = ?", params)
            _touch_book(conn, book_id)
            if commit:
                conn.commit()
        return get_character(conn, target_id)

    if not name:
        raise ValueError("character name is required")
    target_id = char_id or new_id("chr")
    conn.execute(
        """
        INSERT INTO characters
            (id, book_id, name, role, profile, voice, secrets, relationships, current_state, always_include,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            target_id,
            book_id,
            name,
            str(data.get("role") or "配角"),
            str(data.get("profile") or ""),
            str(data.get("voice") or ""),
            str(data.get("secrets") or ""),
            str(data.get("relationships") or ""),
            str(data.get("current_state") or ""),
            1 if data.get("always_include") else 0,
            ts,
            ts,
        ),
    )
    _touch_book(conn, book_id)
    if commit:
        conn.commit()
    return get_character(conn, target_id)


def update_character(conn: sqlite3.Connection, char_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    row = get_character(conn, char_id)
    return upsert_character(conn, row["book_id"], {**patch, "id": char_id})


def delete_character(conn: sqlite3.Connection, char_id: str) -> None:
    row = get_character(conn, char_id)
    conn.execute("DELETE FROM characters WHERE id = ?", (char_id,))
    _touch_book(conn, row["book_id"])
    conn.commit()


# ---------------------------------------------------------------------------
# Lore Entries
# ---------------------------------------------------------------------------


def list_lore(conn: sqlite3.Connection, book_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM lore_entries WHERE book_id = ? ORDER BY always_include DESC, category ASC, created_at ASC",
        (book_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_lore(conn: sqlite3.Connection, lore_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM lore_entries WHERE id = ?", (lore_id,)).fetchone()
    if row is None:
        raise KeyError(f"Lore entry not found: {lore_id}")
    return dict(row)


def _normalize_category(value: Any) -> str:
    cat = str(value or "world_rule").strip()
    return cat if cat in LORE_CATEGORIES else "world_rule"


def upsert_lore(
    conn: sqlite3.Connection,
    book_id: str,
    data: dict[str, Any],
    *,
    commit: bool = True,
) -> dict[str, Any]:
    get_book(conn, book_id)
    lore_id = str(data.get("id") or "").strip() or None
    title = str(data.get("title") or "").strip()
    existing = None
    if lore_id:
        existing = conn.execute(
            "SELECT * FROM lore_entries WHERE id = ? AND book_id = ?", (lore_id, book_id)
        ).fetchone()
    if existing is None and title:
        existing = conn.execute(
            "SELECT * FROM lore_entries WHERE book_id = ? AND title = ?", (book_id, title)
        ).fetchone()
    ts = now_iso()
    if existing is not None:
        target_id = existing["id"]
        sets: list[str] = []
        params: list[Any] = []
        if "category" in data and data["category"] is not None:
            sets.append("category = ?")
            params.append(_normalize_category(data["category"]))
        for f in ("title", "content", "keywords"):
            if f in data and data[f] is not None:
                val = str(data[f]).strip() if f == "title" else str(data[f])
                if f == "title" and not val:
                    raise ValueError("lore title cannot be empty")
                sets.append(f"{f} = ?")
                params.append(val)
        if "always_include" in data and data["always_include"] is not None:
            sets.append("always_include = ?")
            params.append(1 if data["always_include"] else 0)
        if sets:
            sets.append("updated_at = ?")
            params.extend([ts, target_id])
            conn.execute(f"UPDATE lore_entries SET {', '.join(sets)} WHERE id = ?", params)
            _touch_book(conn, book_id)
            if commit:
                conn.commit()
        return get_lore(conn, target_id)

    if not title:
        raise ValueError("lore title is required")
    target_id = lore_id or new_id("lore")
    conn.execute(
        """
        INSERT INTO lore_entries
            (id, book_id, category, title, content, keywords, always_include, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            target_id,
            book_id,
            _normalize_category(data.get("category")),
            title,
            str(data.get("content") or ""),
            str(data.get("keywords") or ""),
            1 if data.get("always_include") else 0,
            ts,
            ts,
        ),
    )
    _touch_book(conn, book_id)
    if commit:
        conn.commit()
    return get_lore(conn, target_id)


def update_lore(conn: sqlite3.Connection, lore_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    row = get_lore(conn, lore_id)
    return upsert_lore(conn, row["book_id"], {**patch, "id": lore_id})


def delete_lore(conn: sqlite3.Connection, lore_id: str) -> None:
    row = get_lore(conn, lore_id)
    conn.execute("DELETE FROM lore_entries WHERE id = ?", (lore_id,))
    _touch_book(conn, row["book_id"])
    conn.commit()


# ---------------------------------------------------------------------------
# Plot Threads
# ---------------------------------------------------------------------------


def list_threads(conn: sqlite3.Connection, book_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM plot_threads
        WHERE book_id = ?
        ORDER BY CASE status WHEN 'escalated' THEN 0 WHEN 'open' THEN 1 WHEN 'resolved' THEN 2 ELSE 3 END,
                 created_at ASC
        """,
        (book_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_thread(conn: sqlite3.Connection, thread_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM plot_threads WHERE id = ?", (thread_id,)).fetchone()
    if row is None:
        raise KeyError(f"Plot thread not found: {thread_id}")
    return dict(row)


def _normalize_thread_kind(value: Any) -> str:
    kind = str(value or "foreshadow").strip()
    return kind if kind in THREAD_KINDS else "foreshadow"


def _normalize_thread_status(value: Any) -> str:
    status = str(value or "open").strip()
    return status if status in THREAD_STATUSES else "open"


def upsert_thread(
    conn: sqlite3.Connection,
    book_id: str,
    data: dict[str, Any],
    *,
    commit: bool = True,
) -> dict[str, Any]:
    get_book(conn, book_id)
    thread_id = str(data.get("id") or "").strip() or None
    title = str(data.get("title") or "").strip()
    existing = None
    if thread_id:
        existing = conn.execute(
            "SELECT * FROM plot_threads WHERE id = ? AND book_id = ?", (thread_id, book_id)
        ).fetchone()
    if existing is None and title:
        existing = conn.execute(
            "SELECT * FROM plot_threads WHERE book_id = ? AND title = ?", (book_id, title)
        ).fetchone()
    ts = now_iso()
    if existing is not None:
        target_id = existing["id"]
        sets: list[str] = []
        params: list[Any] = []
        if "title" in data and data["title"] is not None:
            val = str(data["title"]).strip()
            if not val:
                raise ValueError("thread title cannot be empty")
            sets.append("title = ?")
            params.append(val)
        if "kind" in data and data["kind"] is not None:
            sets.append("kind = ?")
            params.append(_normalize_thread_kind(data["kind"]))
        if "status" in data and data["status"] is not None:
            sets.append("status = ?")
            params.append(_normalize_thread_status(data["status"]))
        for f in ("description", "payoff_plan"):
            if f in data and data[f] is not None:
                sets.append(f"{f} = ?")
                params.append(str(data[f]))
        if "introduced_chapter" in data and data["introduced_chapter"] is not None:
            sets.append("introduced_chapter = ?")
            params.append(int(data["introduced_chapter"]))
        if sets:
            sets.append("updated_at = ?")
            params.extend([ts, target_id])
            conn.execute(f"UPDATE plot_threads SET {', '.join(sets)} WHERE id = ?", params)
            _touch_book(conn, book_id)
            if commit:
                conn.commit()
        return get_thread(conn, target_id)

    if not title:
        raise ValueError("thread title is required")
    target_id = thread_id or new_id("thd")
    intro = data.get("introduced_chapter")
    conn.execute(
        """
        INSERT INTO plot_threads
            (id, book_id, title, kind, status, description, introduced_chapter, payoff_plan, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            target_id,
            book_id,
            title,
            _normalize_thread_kind(data.get("kind")),
            _normalize_thread_status(data.get("status")),
            str(data.get("description") or ""),
            int(intro) if intro is not None else None,
            str(data.get("payoff_plan") or ""),
            ts,
            ts,
        ),
    )
    _touch_book(conn, book_id)
    if commit:
        conn.commit()
    return get_thread(conn, target_id)


def update_thread(conn: sqlite3.Connection, thread_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    row = get_thread(conn, thread_id)
    return upsert_thread(conn, row["book_id"], {**patch, "id": thread_id})


def delete_thread(conn: sqlite3.Connection, thread_id: str) -> None:
    row = get_thread(conn, thread_id)
    conn.execute("DELETE FROM plot_threads WHERE id = ?", (thread_id,))
    _touch_book(conn, row["book_id"])
    conn.commit()


# ---------------------------------------------------------------------------
# Chapters & Versions
# ---------------------------------------------------------------------------


def _validate_volume_id(conn: sqlite3.Connection, book_id: str, volume_id: Any) -> str | None:
    if volume_id is None:
        return None
    cleaned = str(volume_id).strip()
    if not cleaned:
        return None
    row = conn.execute(
        "SELECT id FROM volumes WHERE id = ? AND book_id = ?",
        (cleaned, book_id),
    ).fetchone()
    if row is None:
        raise ValueError(f"Volume not found in book {book_id}: {cleaned}")
    return str(row["id"])


def list_chapters(
    conn: sqlite3.Connection,
    book_id: str,
    *,
    include_content: bool = False,
) -> list[dict[str, Any]]:
    cols = (
        "*"
        if include_content
        else "id, book_id, volume_id, chapter_no, title, outline, summary, timeline_marker, "
        "word_count, status, created_at, updated_at"
    )
    rows = conn.execute(
        f"SELECT {cols} FROM chapters WHERE book_id = ? ORDER BY chapter_no ASC",
        (book_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_chapter(conn: sqlite3.Connection, chapter_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM chapters WHERE id = ?", (chapter_id,)).fetchone()
    if row is None:
        raise KeyError(f"Chapter not found: {chapter_id}")
    return dict(row)


def get_chapter_by_ref(conn: sqlite3.Connection, chapter_ref: str, book_id: str | None = None) -> dict[str, Any]:
    """Resolve chapter by chapter_id or integer chapter_no (when book_id is supplied)."""
    row = conn.execute("SELECT * FROM chapters WHERE id = ?", (chapter_ref,)).fetchone()
    if row is not None:
        return dict(row)
    if book_id and str(chapter_ref).isdigit():
        row = conn.execute(
            "SELECT * FROM chapters WHERE book_id = ? AND chapter_no = ?",
            (book_id, int(chapter_ref)),
        ).fetchone()
        if row is not None:
            return dict(row)
    raise KeyError(f"Chapter not found: {chapter_ref}")


def _next_chapter_no(conn: sqlite3.Connection, book_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(chapter_no), 0) AS m FROM chapters WHERE book_id = ?", (book_id,)
    ).fetchone()
    return int(row["m"]) + 1 if row else 1


def create_chapter(
    conn: sqlite3.Connection,
    book_id: str,
    data: dict[str, Any] | None = None,
    *,
    commit: bool = True,
) -> dict[str, Any]:
    get_book(conn, book_id)
    d = data or {}
    chapter_no = int(d["chapter_no"]) if d.get("chapter_no") is not None else _next_chapter_no(conn, book_id)
    if chapter_no < 1:
        raise ValueError("chapter_no must be >= 1")
    title = str(d.get("title") or "").strip()
    outline = str(d.get("outline") or "")
    content = str(d.get("content") or "")
    summary = str(d.get("summary") or "")
    timeline_marker = str(d.get("timeline_marker") or "")
    volume_id = _validate_volume_id(conn, book_id, d.get("volume_id")) if "volume_id" in d else None
    wc = count_words(content)
    status = str(d.get("status") or ("draft" if content.strip() else "outline")).strip()
    if status not in CHAPTER_STATUSES:
        status = "draft" if content.strip() else "outline"
    ch_id = new_id("ch")
    ts = now_iso()
    try:
        conn.execute(
            """
            INSERT INTO chapters
                (id, book_id, volume_id, chapter_no, title, outline, content, summary, timeline_marker,
                 word_count, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ch_id, book_id, volume_id, chapter_no, title, outline, content,
                summary, timeline_marker, wc, status, ts, ts,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"Chapter {chapter_no} already exists in book {book_id}") from exc
    sync_chapter_fts(conn, ch_id, book_id, title, content)
    _touch_book(conn, book_id)
    if commit:
        conn.commit()
    return get_chapter(conn, ch_id)


def _snapshot_version(conn: sqlite3.Connection, chapter_id: str, content: str, source: str, note: str = "") -> None:
    if not (content or "").strip():
        return
    src = source if source in VERSION_SOURCES else "manual"
    conn.execute(
        """
        INSERT INTO chapter_versions (id, chapter_id, content, word_count, source, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (new_id("ver"), chapter_id, content, count_words(content), src, note, now_iso()),
    )


def _record_writing_activity(conn: sqlite3.Connection, book_id: str, old_wc: int, new_wc: int) -> None:
    delta = int(new_wc) - int(old_wc)
    if delta == 0:
        return
    log_date = datetime.now().strftime("%Y-%m-%d")
    added = max(delta, 0)
    deleted = max(-delta, 0)
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO writing_logs (id, book_id, log_date, words_added, words_deleted, net_words, edits_count, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 1, ?)
        ON CONFLICT(book_id, log_date) DO UPDATE SET
            words_added = words_added + excluded.words_added,
            words_deleted = words_deleted + excluded.words_deleted,
            net_words = net_words + excluded.net_words,
            edits_count = edits_count + 1,
            updated_at = excluded.updated_at
        """,
        (new_id("wlog"), book_id, log_date, added, deleted, delta, ts),
    )


def save_chapter_content(
    conn: sqlite3.Connection,
    chapter_id: str,
    content: str,
    *,
    title: str | None = None,
    outline: str | None = None,
    timeline_marker: str | None = None,
    summary: str | None = None,
    status: str | None = None,
    volume_id: Any = ...,
    source: str = "manual",
    note: str = "",
    snapshot_previous: bool = True,
    commit: bool = True,
) -> dict[str, Any]:
    ch = get_chapter(conn, chapter_id)
    if snapshot_previous and ch["content"] != content:
        _snapshot_version(conn, chapter_id, ch["content"], source, note)
    new_title = title.strip() if title is not None else ch["title"]
    new_outline = outline if outline is not None else ch["outline"]
    new_timeline = timeline_marker if timeline_marker is not None else ch["timeline_marker"]
    new_summary = summary if summary is not None else ch["summary"]
    new_volume_id = (
        ch.get("volume_id")
        if volume_id is ...
        else _validate_volume_id(conn, ch["book_id"], volume_id)
    )
    new_status = status if (status in CHAPTER_STATUSES) else (
        "draft" if ch["status"] == "outline" and content.strip() else ch["status"]
    )
    wc = count_words(content)
    conn.execute(
        """
        UPDATE chapters
        SET title = ?, outline = ?, content = ?, summary = ?, timeline_marker = ?,
            volume_id = ?, word_count = ?, status = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            new_title, new_outline, content, new_summary, new_timeline,
            new_volume_id, wc, new_status, now_iso(), chapter_id,
        ),
    )
    if source != "import":
        _record_writing_activity(conn, ch["book_id"], int(ch["word_count"] or 0), wc)
    sync_chapter_fts(conn, chapter_id, ch["book_id"], new_title, content)
    _touch_book(conn, ch["book_id"])
    if commit:
        conn.commit()
    return get_chapter(conn, chapter_id)


def update_chapter(conn: sqlite3.Connection, chapter_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    ch = get_chapter(conn, chapter_id)
    if "content" in patch and patch["content"] is not None:
        return save_chapter_content(
            conn,
            chapter_id,
            str(patch["content"]),
            title=str(patch["title"]) if patch.get("title") is not None else None,
            outline=str(patch["outline"]) if patch.get("outline") is not None else None,
            timeline_marker=str(patch["timeline_marker"]) if patch.get("timeline_marker") is not None else None,
            summary=str(patch["summary"]) if patch.get("summary") is not None else None,
            status=str(patch["status"]) if patch.get("status") is not None else None,
            volume_id=patch["volume_id"] if "volume_id" in patch else ...,
            source=str(patch.get("source") or "manual"),
            note=str(patch.get("note") or ""),
            snapshot_previous=bool(patch.get("snapshot_previous", False)),
        )
    sets: list[str] = []
    params: list[Any] = []
    for f in ("title", "outline", "summary", "timeline_marker", "status"):
        if f in patch and patch[f] is not None:
            val = str(patch[f]).strip() if f in ("title", "status") else str(patch[f])
            if f == "status" and val not in CHAPTER_STATUSES:
                raise ValueError(f"invalid status: {val}")
            sets.append(f"{f} = ?")
            params.append(val)
    if "volume_id" in patch:
        sets.append("volume_id = ?")
        params.append(_validate_volume_id(conn, ch["book_id"], patch["volume_id"]))
    if sets:
        sets.append("updated_at = ?")
        params.extend([now_iso(), chapter_id])
        conn.execute(f"UPDATE chapters SET {', '.join(sets)} WHERE id = ?", params)
        new_title = str(patch["title"]).strip() if patch.get("title") is not None else ch["title"]
        sync_chapter_fts(conn, chapter_id, ch["book_id"], new_title, ch["content"])
        _touch_book(conn, ch["book_id"])
        conn.commit()
    return get_chapter(conn, chapter_id)


def patch_chapter_content(
    conn: sqlite3.Connection,
    chapter_id: str,
    find_text: str,
    replace_text: str,
    *,
    replace_all: bool = False,
    source: str = "agent_patch",
    note: str = "",
) -> dict[str, Any]:
    if not find_text:
        raise ValueError("find_text cannot be empty")
    ch = get_chapter(conn, chapter_id)
    content = ch["content"] or ""
    occurrences = content.count(find_text)
    if occurrences == 0:
        raise ValueError("find_text not found in chapter content")
    if occurrences > 1 and not replace_all:
        raise ValueError(f"find_text matched {occurrences} times; provide a longer snippet or set replace_all=true")
    updated = content.replace(find_text, replace_text) if replace_all else content.replace(find_text, replace_text, 1)
    return save_chapter_content(conn, chapter_id, updated, source=source, note=note, snapshot_previous=True)


def delete_chapter(conn: sqlite3.Connection, chapter_id: str) -> None:
    ch = get_chapter(conn, chapter_id)
    delete_chapter_fts(conn, chapter_id)
    conn.execute("DELETE FROM chapters WHERE id = ?", (chapter_id,))
    _touch_book(conn, ch["book_id"])
    conn.commit()


def list_chapter_versions(conn: sqlite3.Connection, chapter_id: str) -> list[dict[str, Any]]:
    get_chapter(conn, chapter_id)
    rows = conn.execute(
        "SELECT * FROM chapter_versions WHERE chapter_id = ? ORDER BY created_at DESC LIMIT 50",
        (chapter_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def restore_chapter_version(conn: sqlite3.Connection, chapter_id: str, version_id: str) -> dict[str, Any]:
    ver = conn.execute(
        "SELECT * FROM chapter_versions WHERE id = ? AND chapter_id = ?",
        (version_id, chapter_id),
    ).fetchone()
    if ver is None:
        raise KeyError(f"Version not found: {version_id}")
    return save_chapter_content(
        conn,
        chapter_id,
        ver["content"],
        source="restore",
        note=f"restore from {version_id}",
        snapshot_previous=True,
    )


# ---------------------------------------------------------------------------
# Memory Proposals & Atomic Commit
# ---------------------------------------------------------------------------


def _serialize_proposal(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["payload"] = json.loads(d["payload_json"])
    except (TypeError, ValueError):
        d["payload"] = {}
    return d


def list_memory_proposals(conn: sqlite3.Connection, chapter_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM memory_proposals WHERE chapter_id = ? ORDER BY created_at DESC",
        (chapter_id,),
    ).fetchall()
    return [_serialize_proposal(r) for r in rows]


def _pick_indices(items: list[Any], selected_indices: list[int] | None) -> list[Any]:
    if selected_indices is None:
        return items
    wanted = set(selected_indices)
    return [item for idx, item in enumerate(items) if idx in wanted]


def _apply_memory_payload(
    conn: sqlite3.Connection,
    chapter: dict[str, Any],
    payload: dict[str, Any],
    selection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    book_id = chapter["book_id"]
    chapter_no = chapter["chapter_no"]
    sel = selection or {}
    applied = {
        "summary_updated": False,
        "timeline_updated": False,
        "characters_updated": 0,
        "characters_created": 0,
        "threads_touched": 0,
        "lore_touched": 0,
    }

    summary = str(payload.get("summary") or "").strip()
    timeline = str(payload.get("timeline_marker") or "").strip()
    ch_patch: dict[str, Any] = {}
    if summary and sel.get("summary", True):
        ch_patch["summary"] = summary
        applied["summary_updated"] = True
    if timeline and sel.get("timeline_marker", True):
        ch_patch["timeline_marker"] = timeline
        applied["timeline_updated"] = True
    if ch_patch:
        sets = ", ".join(f"{k} = ?" for k in ch_patch)
        conn.execute(
            f"UPDATE chapters SET {sets}, updated_at = ? WHERE id = ?",
            [*ch_patch.values(), now_iso(), chapter["id"]],
        )

    from .longform import upsert_character_state_snapshot

    char_updates = _pick_indices(list(payload.get("character_updates") or []), sel.get("character_updates"))
    for upd in char_updates:
        if not isinstance(upd, dict):
            continue
        name = str(upd.get("name") or "").strip()
        new_state = str(upd.get("current_state") or "").strip()
        if not name or not new_state:
            continue
        existing = conn.execute(
            "SELECT id FROM characters WHERE book_id = ? AND name = ?",
            (book_id, name),
        ).fetchone()
        if existing is not None:
            is_latest = upsert_character_state_snapshot(
                conn,
                book_id,
                str(existing["id"]),
                int(chapter_no),
                new_state,
                str(upd.get("reason") or ""),
            )
            if is_latest:
                conn.execute(
                    "UPDATE characters SET current_state = ?, updated_at = ? WHERE id = ?",
                    (new_state, now_iso(), existing["id"]),
                )
            applied["characters_updated"] += 1

    new_chars = _pick_indices(list(payload.get("new_characters") or []), sel.get("new_characters"))
    for nc in new_chars:
        if not isinstance(nc, dict) or not str(nc.get("name") or "").strip():
            continue
        nc_name = str(nc["name"]).strip()
        existed = conn.execute(
            "SELECT id FROM characters WHERE book_id = ? AND name = ?",
            (book_id, nc_name),
        ).fetchone()
        nc_data = dict(nc)
        nc_state = str(nc_data.get("current_state") or "").strip()
        if existed is not None and nc_state:
            is_latest = upsert_character_state_snapshot(
                conn,
                book_id,
                str(existed["id"]),
                int(chapter_no),
                nc_state,
                str(nc_data.get("reason") or ""),
            )
            if not is_latest:
                nc_data.pop("current_state", None)
            saved_char = upsert_character(conn, book_id, nc_data, commit=False)
            applied["characters_updated"] += 1
        else:
            saved_char = upsert_character(conn, book_id, nc_data, commit=False)
            if nc_state:
                upsert_character_state_snapshot(
                    conn,
                    book_id,
                    str(saved_char["id"]),
                    int(chapter_no),
                    nc_state,
                    str(nc_data.get("reason") or "首次出场"),
                )
            if existed is None:
                applied["characters_created"] += 1
            else:
                applied["characters_updated"] += 1

    action_to_status = {
        "new": "open",
        "advance": "escalated",
        "resolve": "resolved",
        "drop": "dropped",
    }
    thread_updates = _pick_indices(list(payload.get("thread_updates") or []), sel.get("thread_updates"))
    for tu in thread_updates:
        if not isinstance(tu, dict):
            continue
        title = str(tu.get("title") or "").strip()
        if not title:
            continue
        action = str(tu.get("action") or "new").strip().lower()
        status = action_to_status.get(action, "open")
        t_data: dict[str, Any] = {
            "title": title,
            "status": status,
            "kind": tu.get("kind") or "foreshadow",
            "description": str(tu.get("description") or ""),
        }
        if action == "new":
            t_data["introduced_chapter"] = chapter_no
        if tu.get("payoff_plan"):
            t_data["payoff_plan"] = str(tu["payoff_plan"])
        upsert_thread(conn, book_id, t_data, commit=False)
        applied["threads_touched"] += 1

    lore_updates = _pick_indices(list(payload.get("lore_updates") or []), sel.get("lore_updates"))
    for lu in lore_updates:
        if not isinstance(lu, dict) or not str(lu.get("title") or "").strip():
            continue
        upsert_lore(conn, book_id, lu, commit=False)
        applied["lore_touched"] += 1

    _touch_book(conn, book_id)
    return applied


def commit_memory(
    conn: sqlite3.Connection,
    chapter_id: str,
    payload: dict[str, Any],
    *,
    mode: str = "direct",
    selection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Commit structured chapter memory either directly or as a pending proposal for Web UI review."""
    ch = get_chapter(conn, chapter_id)
    if mode not in ("direct", "propose"):
        raise ValueError("mode must be 'direct' or 'propose'")
    prop_id = new_id("mem")
    ts = now_iso()
    payload_json = json.dumps(payload, ensure_ascii=False)
    try:
        if mode == "propose":
            conn.execute(
                """
                INSERT INTO memory_proposals (id, book_id, chapter_id, payload_json, status, created_at)
                VALUES (?, ?, ?, ?, 'pending', ?)
                """,
                (prop_id, ch["book_id"], chapter_id, payload_json, ts),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM memory_proposals WHERE id = ?", (prop_id,)).fetchone()
            return {"mode": "propose", "proposal": _serialize_proposal(row), "applied": None}

        applied = _apply_memory_payload(conn, ch, payload, selection=selection)
        conn.execute(
            """
            INSERT INTO memory_proposals (id, book_id, chapter_id, payload_json, status, created_at, applied_at)
            VALUES (?, ?, ?, ?, 'applied', ?, ?)
            """,
            (prop_id, ch["book_id"], chapter_id, payload_json, ts, ts),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM memory_proposals WHERE id = ?", (prop_id,)).fetchone()
        return {"mode": "direct", "proposal": _serialize_proposal(row), "applied": applied}
    except Exception:
        conn.rollback()
        raise


def apply_memory_proposal(
    conn: sqlite3.Connection,
    proposal_id: str,
    *,
    selection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM memory_proposals WHERE id = ?", (proposal_id,)).fetchone()
    if row is None:
        raise KeyError(f"Memory proposal not found: {proposal_id}")
    if row["status"] != "pending":
        raise ValueError(f"Memory proposal is already {row['status']}")
    ch = get_chapter(conn, row["chapter_id"])
    payload = _serialize_proposal(row)["payload"]
    try:
        applied = _apply_memory_payload(conn, ch, payload, selection=selection)
        conn.execute(
            "UPDATE memory_proposals SET status = 'applied', applied_at = ? WHERE id = ?",
            (now_iso(), proposal_id),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM memory_proposals WHERE id = ?", (proposal_id,)).fetchone()
        return {"proposal": _serialize_proposal(updated), "applied": applied}
    except Exception:
        conn.rollback()
        raise


def dismiss_memory_proposal(conn: sqlite3.Connection, proposal_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM memory_proposals WHERE id = ?", (proposal_id,)).fetchone()
    if row is None:
        raise KeyError(f"Memory proposal not found: {proposal_id}")
    if row["status"] != "pending":
        raise ValueError(f"Memory proposal is already {row['status']}")
    conn.execute("UPDATE memory_proposals SET status = 'dismissed' WHERE id = ?", (proposal_id,))
    conn.commit()
    updated = conn.execute("SELECT * FROM memory_proposals WHERE id = ?", (proposal_id,)).fetchone()
    return _serialize_proposal(updated)


# ---------------------------------------------------------------------------
# Cross-book Search
# ---------------------------------------------------------------------------


def search_book(conn: sqlite3.Connection, book_id: str, query: str, *, limit: int = 10) -> dict[str, Any]:
    get_book(conn, book_id)
    q = (query or "").strip()
    if not q:
        return {"chapters": [], "characters": [], "lore": [], "threads": []}
    like = f"%{q}%"
    ch_hits = _search_fts_chapters(conn, book_id, q, limit=limit)
    char_hits = [
        dict(r)
        for r in conn.execute(
            """
            SELECT * FROM characters
            WHERE book_id = ? AND (
                name LIKE ? OR profile LIKE ? OR voice LIKE ? OR secrets LIKE ? OR current_state LIKE ?
            )
            LIMIT ?
            """,
            (book_id, like, like, like, like, like, limit),
        ).fetchall()
    ]
    lore_hits = [
        dict(r)
        for r in conn.execute(
            """
            SELECT * FROM lore_entries
            WHERE book_id = ? AND (title LIKE ? OR content LIKE ? OR keywords LIKE ?)
            LIMIT ?
            """,
            (book_id, like, like, like, limit),
        ).fetchall()
    ]
    thread_hits = [
        dict(r)
        for r in conn.execute(
            """
            SELECT * FROM plot_threads
            WHERE book_id = ? AND (title LIKE ? OR description LIKE ? OR payoff_plan LIKE ?)
            LIMIT ?
            """,
            (book_id, like, like, like, limit),
        ).fetchall()
    ]
    return {"chapters": ch_hits, "characters": char_hits, "lore": lore_hits, "threads": thread_hits}
