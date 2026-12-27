"""Zero-LLM native stdio MCP Server (JSON-RPC 2.0) for external AI Agents."""

from __future__ import annotations

import json
import sys
from typing import Any

from . import __version__
from .context import build_chapter_brief
from .craft import analyze_book_craft, analyze_chapter_craft
from .db import (
    commit_memory,
    create_chapter,
    delete_trend,
    get_book_overview,
    get_chapter_by_ref,
    get_conn,
    init_book_bundle,
    init_db,
    list_books,
    list_chapter_versions,
    list_trends,
    patch_chapter_content,
    restore_chapter_version,
    save_chapter_content,
    search_book,
    update_book,
    update_chapter,
    upsert_character,
    upsert_lore,
    upsert_thread,
    upsert_trend,
)
from .export import export_book
from .importers import import_manuscript
from .longform import list_chapter_critiques, reorder_chapters, save_chapter_critique, upsert_volume
from .workspace_tools import (
    create_db_backup,
    find_in_book_chapters,
    get_writing_stats,
    replace_in_book_chapters,
)

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_books",
        "description": "List all books in the local NovelOS library (no LLM calls).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "init_book",
        "description": "Atomically create a book with optional initial characters, lore, plot threads, and chapters.",
        "inputSchema": {
            "type": "object",
            "required": ["title"],
            "properties": {
                "title": {"type": "string"},
                "genre": {"type": "string"},
                "premise": {"type": "string"},
                "writing_rules": {"type": "string"},
                "style_sample": {"type": "string"},
                "pov": {"type": "string"},
                "target_chapter_words": {"type": "integer"},
                "characters": {"type": "array", "items": {"type": "object"}},
                "lore": {"type": "array", "items": {"type": "object"}},
                "threads": {"type": "array", "items": {"type": "object"}},
                "chapters": {"type": "array", "items": {"type": "object"}},
            },
        },
    },
    {
        "name": "get_book_overview",
        "description": "Return a book's bible, characters, lore, plot threads, and chapter list (without full prose).",
        "inputSchema": {
            "type": "object",
            "required": ["book_id"],
            "properties": {"book_id": {"type": "string"}},
        },
    },
    {
        "name": "update_book",
        "description": (
            "Update a book's title, genre, premise, writing_rules, style_sample, pov, or target_chapter_words."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["book_id"],
            "properties": {
                "book_id": {"type": "string"},
                "title": {"type": "string"},
                "genre": {"type": "string"},
                "premise": {"type": "string"},
                "writing_rules": {"type": "string"},
                "style_sample": {"type": "string"},
                "pov": {"type": "string"},
                "target_chapter_words": {"type": "integer"},
            },
        },
    },
    {
        "name": "upsert_character",
        "description": "Create or update a character card (matched by id or exact name within book_id).",
        "inputSchema": {
            "type": "object",
            "required": ["book_id", "name"],
            "properties": {
                "book_id": {"type": "string"},
                "id": {"type": "string"},
                "name": {"type": "string"},
                "role": {"type": "string"},
                "profile": {"type": "string"},
                "voice": {"type": "string"},
                "secrets": {"type": "string"},
                "relationships": {"type": "string"},
                "current_state": {"type": "string"},
                "always_include": {"type": "boolean"},
            },
        },
    },
    {
        "name": "upsert_lore",
        "description": "Create or update a world lore entry (matched by id or exact title within book_id).",
        "inputSchema": {
            "type": "object",
            "required": ["book_id", "title"],
            "properties": {
                "book_id": {"type": "string"},
                "id": {"type": "string"},
                "category": {"type": "string", "enum": ["world_rule", "location", "faction", "item", "timeline"]},
                "title": {"type": "string"},
                "content": {"type": "string"},
                "keywords": {"type": "string"},
                "always_include": {"type": "boolean"},
            },
        },
    },
    {
        "name": "upsert_thread",
        "description": "Create or update a plot thread / foreshadowing item (matched by id or exact title).",
        "inputSchema": {
            "type": "object",
            "required": ["book_id", "title"],
            "properties": {
                "book_id": {"type": "string"},
                "id": {"type": "string"},
                "title": {"type": "string"},
                "kind": {"type": "string", "enum": ["foreshadow", "main_plot", "subplot", "debt"]},
                "status": {"type": "string", "enum": ["open", "escalated", "resolved", "dropped"]},
                "description": {"type": "string"},
                "introduced_chapter": {"type": "integer"},
                "payoff_plan": {"type": "string"},
            },
        },
    },
    {
        "name": "create_chapter",
        "description": (
            "Create a new chapter slot with optional chapter_no, title, timeline_marker, outline, and volume_id."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["book_id"],
            "properties": {
                "book_id": {"type": "string"},
                "chapter_no": {"type": "integer"},
                "title": {"type": "string"},
                "timeline_marker": {"type": "string"},
                "outline": {"type": "string"},
                "volume_id": {"type": "string"},
            },
        },
    },
    {
        "name": "get_chapter",
        "description": (
            "Read a single chapter's metadata, outline, summary, and full prose without assembling "
            "the full 5-layer writing brief (zero LLM calls)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
            },
        },
    },
    {
        "name": "update_chapter_outline",
        "description": (
            "Update a chapter's title, timeline_marker, outline, status, or volume_id "
            "(by chapter_id or book_id+chapter_no)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
                "title": {"type": "string"},
                "timeline_marker": {"type": "string"},
                "outline": {"type": "string"},
                "volume_id": {"type": "string"},
                "status": {"type": "string", "enum": ["outline", "draft", "revised", "done"]},
            },
        },
    },
    {
        "name": "get_chapter_brief",
        "description": (
            "Assemble the 5-layer Markdown writing brief for a chapter (bible, style sample, active character voices, "
            "triggered lore, open threads, timeline, recent summaries, previous chapter verbatim tail, FTS recall, "
            "outline, and optional literary craft guide). Zero LLM calls — read this then write with YOUR own model."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
                "include_current_draft": {"type": "boolean"},
                "include_craft_guide": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "save_chapter_content",
        "description": "Save prose written by the Agent into a chapter (auto-snapshots old version & syncs FTS5).",
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref", "content"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
                "content": {"type": "string"},
                "title": {"type": "string"},
                "timeline_marker": {"type": "string"},
                "note": {"type": "string"},
                "status": {"type": "string", "enum": ["outline", "draft", "revised", "done"]},
            },
        },
    },
    {
        "name": "patch_chapter_content",
        "description": "Apply a targeted find/replace edit inside a chapter with automatic version snapshot.",
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref", "find_text", "replace_text"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
                "find_text": {"type": "string"},
                "replace_text": {"type": "string"},
                "replace_all": {"type": "boolean"},
                "note": {"type": "string"},
            },
        },
    },
    {
        "name": "commit_chapter_memory",
        "description": (
            "Write structured post-chapter memory produced by the Agent (summary, timeline_marker, character_updates, "
            "new_characters, thread_updates, lore_updates). mode='direct' updates canonical tables immediately; "
            "mode='propose' queues a review card for the Web UI."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref", "memory"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
                "mode": {"type": "string", "enum": ["direct", "propose"], "default": "direct"},
                "memory": {"type": "object"},
            },
        },
    },
    {
        "name": "search_book",
        "description": "Full-text search across chapters (FTS5) plus characters, lore, and plot threads.",
        "inputSchema": {
            "type": "object",
            "required": ["book_id", "query"],
            "properties": {
                "book_id": {"type": "string"},
                "query": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "list_chapter_versions",
        "description": "List saved historical snapshots of a chapter.",
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
            },
        },
    },
    {
        "name": "restore_chapter_version",
        "description": "Restore a chapter to a previous snapshot (creating a snapshot of the current text first).",
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref", "version_id"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
                "version_id": {"type": "string"},
            },
        },
    },
    {
        "name": "export_book",
        "description": "Export a book to Markdown, TXT, or JSON.",
        "inputSchema": {
            "type": "object",
            "required": ["book_id"],
            "properties": {
                "book_id": {"type": "string"},
                "format": {"type": "string", "enum": ["md", "txt", "json"], "default": "md"},
            },
        },
    },
    {
        "name": "list_trends",
        "description": "List trend topics in the Topic & Trend Studio (curated, live_rss, agent, user).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platform": {"type": "string"},
                "source": {"type": "string"},
                "search": {"type": "string"},
            },
        },
    },
    {
        "name": "upsert_trend",
        "description": "Create or update a trend topic card in the Topic & Trend Studio (defaults to source='agent').",
        "inputSchema": {
            "type": "object",
            "required": ["title"],
            "properties": {
                "id": {"type": "string"},
                "platform": {"type": "string"},
                "category": {"type": "string"},
                "title": {"type": "string"},
                "golden_finger": {"type": "string"},
                "genre": {"type": "string"},
                "tags": {"type": "string"},
                "heat_score": {"type": "integer"},
                "hook_formula": {"type": "string"},
                "pitfalls": {"type": "string"},
                "sample_idea": {"type": "string"},
                "source": {"type": "string", "enum": ["curated", "live_rss", "agent", "user"], "default": "agent"},
                "source_url": {"type": "string"},
                "published_at": {"type": "string"},
                "pinned": {"type": "boolean"},
            },
        },
    },
    {
        "name": "delete_trend",
        "description": "Delete a trend topic card by trend_id.",
        "inputSchema": {
            "type": "object",
            "required": ["trend_id"],
            "properties": {"trend_id": {"type": "string"}},
        },
    },
    {
        "name": "analyze_chapter_craft",
        "description": (
            "Run a fast zero-LLM literary craft diagnostic on a chapter: Markdown leakage, exclamation overload, "
            "adjacent duplicate clauses, overused tics, sporadic Traditional/Simplified mix, AI cliché hits with "
            "verbatim snippets, choppy PPT paragraph rhythm, dialogue ratio, sentence-crutch density, word-count fit, "
            "missing outline characters, and overdue foreshadowing threads."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
            },
        },
    },
    {
        "name": "analyze_book_craft",
        "description": (
            "Run a zero-LLM book-wide craft, consistency, and volume drift audit (Markdown leaks, exclamation "
            "inflation, word-count shrinkage, duplicate glitches, cross-chapter tics, flagged chapters, "
            "and critique coverage)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["book_id"],
            "properties": {
                "book_id": {"type": "string"},
            },
        },
    },
    {
        "name": "save_chapter_critique",
        "description": (
            "Persist an editorial critique produced by the external Agent into chapter_critiques "
            "(zero LLM calls)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref", "critique"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
                "focus": {"type": "string", "default": ""},
                "model": {"type": "string", "default": "external_agent"},
                "critique": {"type": "object"},
            },
        },
    },
    {
        "name": "upsert_volume",
        "description": "Create or update a book volume/arc (matched by id or book_id+volume_no, zero LLM calls).",
        "inputSchema": {
            "type": "object",
            "required": ["book_id"],
            "properties": {
                "book_id": {"type": "string"},
                "id": {"type": "string"},
                "volume_no": {"type": "integer"},
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "goal": {"type": "string"},
            },
        },
    },
    {
        "name": "reorder_chapters",
        "description": "Reorder all chapters of a book sequentially and remap chapter_no references atomically.",
        "inputSchema": {
            "type": "object",
            "required": ["book_id", "chapter_ids"],
            "properties": {
                "book_id": {"type": "string"},
                "chapter_ids": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "import_manuscript",
        "description": "Parse and atomically import a TXT/Markdown manuscript (volumes & chapters) without LLM calls.",
        "inputSchema": {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string"},
                "title": {"type": "string"},
                "genre": {"type": "string"},
                "pov": {"type": "string"},
                "target_chapter_words": {"type": "integer"},
                "book_id": {"type": "string"},
            },
        },
    },
    {
        "name": "list_chapter_critiques",
        "description": "List saved editorial critique records for a chapter (zero LLM calls).",
        "inputSchema": {
            "type": "object",
            "required": ["chapter_ref"],
            "properties": {
                "chapter_ref": {"type": "string"},
                "book_id": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "find_in_book",
        "description": "Find literal or regex matches across every chapter of a book (zero LLM calls).",
        "inputSchema": {
            "type": "object",
            "required": ["book_id", "query"],
            "properties": {
                "book_id": {"type": "string"},
                "query": {"type": "string"},
                "case_sensitive": {"type": "boolean", "default": True},
                "use_regex": {"type": "boolean", "default": False},
                "include_titles": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "replace_in_book",
        "description": (
            "Atomically replace text across chapters with automatic per-chapter snapshots "
            "(supports dry_run, regex, and optional chapter_ids filter; zero LLM calls)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["book_id", "find_text", "replace_text"],
            "properties": {
                "book_id": {"type": "string"},
                "find_text": {"type": "string"},
                "replace_text": {"type": "string"},
                "case_sensitive": {"type": "boolean", "default": True},
                "use_regex": {"type": "boolean", "default": False},
                "include_titles": {"type": "boolean", "default": False},
                "chapter_ids": {"type": "array", "items": {"type": "string"}},
                "dry_run": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "get_writing_stats",
        "description": "Get daily writing activity, streak days, and goal progress (zero LLM calls).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "book_id": {"type": "string"},
                "days": {"type": "integer", "default": 30},
            },
        },
    },
    {
        "name": "create_backup",
        "description": "Create a consistent online SQLite WAL backup next to the active DB file (zero LLM calls).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tag": {"type": "string", "default": "manual"},
            },
        },
    },
]


def handle_tool_call(db_path: str, name: str, args: dict[str, Any]) -> Any:
    """Execute one zero-LLM MCP tool directly against SQLite."""
    conn = get_conn(db_path)
    try:
        if name == "list_books":
            return {"books": list_books(conn)}
        if name == "init_book":
            return init_book_bundle(conn, args)
        if name == "get_book_overview":
            return get_book_overview(conn, str(args["book_id"]))
        if name == "update_book":
            return update_book(conn, str(args["book_id"]), args)
        if name == "upsert_character":
            return upsert_character(conn, str(args["book_id"]), args)
        if name == "upsert_lore":
            return upsert_lore(conn, str(args["book_id"]), args)
        if name == "upsert_thread":
            return upsert_thread(conn, str(args["book_id"]), args)
        if name == "create_chapter":
            return create_chapter(conn, str(args["book_id"]), args)
        if name == "get_chapter":
            return get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
        if name == "update_chapter_outline":
            ch = get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
            return update_chapter(conn, ch["id"], args)
        if name == "get_chapter_brief":
            ch = get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
            return build_chapter_brief(
                conn,
                ch["book_id"],
                ch["id"],
                include_current_draft=bool(args.get("include_current_draft", False)),
                include_craft_guide=bool(args.get("include_craft_guide", True)),
            )
        if name == "save_chapter_content":
            ch = get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
            return save_chapter_content(
                conn,
                ch["id"],
                str(args["content"]),
                title=args.get("title"),
                timeline_marker=args.get("timeline_marker"),
                status=args.get("status"),
                source="agent_write",
                note=str(args.get("note") or "agent write"),
                snapshot_previous=True,
            )
        if name == "patch_chapter_content":
            ch = get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
            return patch_chapter_content(
                conn,
                ch["id"],
                str(args["find_text"]),
                str(args["replace_text"]),
                replace_all=bool(args.get("replace_all", False)),
                source="agent_patch",
                note=str(args.get("note") or "agent patch"),
            )
        if name == "commit_chapter_memory":
            ch = get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
            return commit_memory(
                conn,
                ch["id"],
                dict(args.get("memory") or {}),
                mode=str(args.get("mode") or "direct"),
            )
        if name == "search_book":
            return search_book(conn, str(args["book_id"]), str(args["query"]), limit=int(args.get("limit") or 10))
        if name == "list_chapter_versions":
            ch = get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
            return {"versions": list_chapter_versions(conn, ch["id"])}
        if name == "restore_chapter_version":
            ch = get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
            return restore_chapter_version(conn, ch["id"], str(args["version_id"]))
        if name == "export_book":
            filename, media_type, content = export_book(conn, str(args["book_id"]), str(args.get("format") or "md"))
            return {"filename": filename, "media_type": media_type, "content": content}
        if name == "list_trends":
            return {
                "trends": list_trends(
                    conn,
                    platform=str(args.get("platform") or ""),
                    source=str(args.get("source") or ""),
                    search=str(args.get("search") or ""),
                )
            }
        if name == "upsert_trend":
            payload = dict(args)
            payload.setdefault("source", "agent")
            return upsert_trend(conn, payload)
        if name == "delete_trend":
            delete_trend(conn, str(args["trend_id"]))
            return {"ok": True}
        if name == "analyze_chapter_craft":
            ch = get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
            return analyze_chapter_craft(conn, ch["book_id"], ch["id"])
        if name == "analyze_book_craft":
            return analyze_book_craft(conn, str(args["book_id"]))
        if name == "save_chapter_critique":
            ch = get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
            critique_obj = args.get("critique")
            if not isinstance(critique_obj, dict):
                raise ValueError("critique must be a JSON object")
            return save_chapter_critique(
                conn,
                ch["book_id"],
                ch["id"],
                str(args.get("focus") or ""),
                critique_obj,
                model=str(args.get("model") or "external_agent"),
            )
        if name == "upsert_volume":
            return upsert_volume(conn, str(args["book_id"]), args)
        if name == "reorder_chapters":
            raw_ids = args.get("chapter_ids")
            if not isinstance(raw_ids, list):
                raise ValueError("chapter_ids must be a list")
            return {"chapters": reorder_chapters(conn, str(args["book_id"]), [str(x) for x in raw_ids])}
        if name == "import_manuscript":
            return import_manuscript(
                conn,
                text=str(args.get("text") or ""),
                title=str(args.get("title") or ""),
                genre=str(args.get("genre") or ""),
                pov=str(args.get("pov") or "第三人称限知"),
                target_chapter_words=int(args.get("target_chapter_words") or 2800),
                book_id=str(args.get("book_id") or "").strip() or None,
            )
        if name == "list_chapter_critiques":
            ch = get_chapter_by_ref(conn, str(args["chapter_ref"]), args.get("book_id"))
            return {"critiques": list_chapter_critiques(conn, ch["id"], limit=int(args.get("limit") or 10))}
        if name == "find_in_book":
            return find_in_book_chapters(
                conn,
                str(args["book_id"]),
                str(args["query"]),
                case_sensitive=bool(args.get("case_sensitive", True)),
                use_regex=bool(args.get("use_regex", False)),
                include_titles=bool(args.get("include_titles", False)),
            )
        if name == "replace_in_book":
            raw_ids = args.get("chapter_ids")
            ch_ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) else None
            return replace_in_book_chapters(
                conn,
                str(args["book_id"]),
                str(args["find_text"]),
                str(args["replace_text"]),
                case_sensitive=bool(args.get("case_sensitive", True)),
                use_regex=bool(args.get("use_regex", False)),
                include_titles=bool(args.get("include_titles", False)),
                chapter_ids=ch_ids,
                dry_run=bool(args.get("dry_run", False)),
            )
        if name == "get_writing_stats":
            bid = str(args.get("book_id") or "").strip() or None
            return get_writing_stats(conn, bid, days=int(args.get("days") or 30))
        if name == "create_backup":
            return create_db_backup(db_path, tag=str(args.get("tag") or "manual"))
        raise ValueError(f"Unknown tool: {name}")
    finally:
        conn.close()


def handle_rpc_request(db_path: str, req: dict[str, Any]) -> dict[str, Any] | None:
    """Process a single JSON-RPC 2.0 message; returns None for notifications."""
    method = req.get("method")
    msg_id = req.get("id")
    params = req.get("params") or {}

    if method == "notifications/initialized" or msg_id is None:
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "novelos", "version": __version__},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        try:
            result = handle_tool_call(db_path, name, args if isinstance(args, dict) else {})
            if name == "get_chapter_brief" and isinstance(result, dict) and result.get("brief_markdown"):
                text = str(result["brief_markdown"])
            else:
                text = json.dumps(result, ensure_ascii=False, indent=2)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": False},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True},
            }
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(db_path: str) -> None:
    """Run the stdio MCP server loop."""
    init_db(db_path)
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError as exc:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_rpc_request(db_path, req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
