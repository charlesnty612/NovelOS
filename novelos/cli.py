"""Direct-SQLite zero-LLM CLI for NovelOS v2 (plus `serve` & `mcp` subcommands)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import DEFAULT_HOST, DEFAULT_PORT, get_db_path
from .context import build_chapter_brief
from .craft import analyze_book_craft, analyze_chapter_craft
from .db import (
    commit_memory,
    create_book,
    create_chapter,
    delete_book,
    delete_character,
    delete_lore,
    delete_thread,
    delete_trend,
    get_book_overview,
    get_chapter_by_ref,
    get_conn,
    init_book_bundle,
    init_db,
    list_books,
    list_chapter_versions,
    list_chapters,
    list_characters,
    list_lore,
    list_threads,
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
from .export import export_book, export_book_bytes
from .importers import import_manuscript
from .longform import delete_volume, insert_chapter_at, list_volumes, reorder_chapters, upsert_volume
from .mcp_server import serve_stdio
from .trends import fetch_live_trend_signals, save_raw_rss_signals
from .workspace_tools import create_db_backup, get_writing_stats, list_db_backups, replace_in_book_chapters


def _print_json(data: Any, pretty: bool = False) -> None:
    if pretty:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(data, ensure_ascii=False))


def _read_text_arg(file_path: str | None, use_stdin: bool) -> str:
    if file_path:
        return Path(file_path).read_text(encoding="utf-8")
    if use_stdin:
        return sys.stdin.read()
    raise ValueError("Provide --content-file or --stdin")


def _read_json_file(path: str) -> dict[str, Any]:
    raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("JSON payload must be an object")
    return data


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="novelos", description="NovelOS v2 CLI (zero-LLM agent toolkit + Web server)")
    p.add_argument("--db", default=None, help="Override SQLite DB path (defaults to data/novelos_v2.db)")
    p.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    sub = p.add_subparsers(dest="cmd", required=True)

    # serve
    sp_serve = sub.add_parser("serve", help="Start the FastAPI Web Workbench server")
    sp_serve.add_argument("--host", default=DEFAULT_HOST)
    sp_serve.add_argument("--port", type=int, default=DEFAULT_PORT)

    # mcp
    sub.add_parser("mcp", help="Run the zero-LLM native stdio MCP server")

    # book
    sp_book = sub.add_parser("book", help="Manage books")
    bs = sp_book.add_subparsers(dest="action", required=True)
    bs.add_parser("list")
    sb_create = bs.add_parser("create")
    sb_create.add_argument("--title", required=True)
    sb_create.add_argument("--genre", default="")
    sb_create.add_argument("--premise", default="")
    sb_create.add_argument("--writing-rules", default="")
    sb_create.add_argument("--style-sample", default="")
    sb_create.add_argument("--pov", default="第三人称限知")
    sb_create.add_argument("--target-words", type=int, default=2800)
    sb_init = bs.add_parser("init")
    sb_init.add_argument("--file", required=True, help="JSON spec file (or '-' for stdin)")
    sb_show = bs.add_parser("show")
    sb_show.add_argument("book_id")
    sb_upd = bs.add_parser("update")
    sb_upd.add_argument("book_id")
    sb_upd.add_argument("--title")
    sb_upd.add_argument("--genre")
    sb_upd.add_argument("--premise")
    sb_upd.add_argument("--writing-rules")
    sb_upd.add_argument("--style-sample")
    sb_upd.add_argument("--pov")
    sb_upd.add_argument("--target-words", type=int)
    sb_del = bs.add_parser("delete")
    sb_del.add_argument("book_id")
    sb_imp = bs.add_parser("import", help="Import a TXT/Markdown manuscript (zero LLM)")
    sb_imp.add_argument("--file", required=True)
    sb_imp.add_argument("--title", default="")
    sb_imp.add_argument("--genre", default="")
    sb_imp.add_argument("--pov", default="第三人称限知")
    sb_imp.add_argument("--target-words", type=int, default=2800)
    sb_imp.add_argument("--book-id", default=None)
    sb_rep = bs.add_parser("replace", help="Batch replace across all chapters (zero LLM)")
    sb_rep.add_argument("book_id")
    sb_rep.add_argument("--find", dest="find_text", required=True)
    sb_rep.add_argument("--replace", dest="replace_text", required=True)
    sb_rep.add_argument("--regex", action="store_true")
    sb_rep.add_argument("--ignore-case", action="store_true")
    sb_rep.add_argument("--include-titles", action="store_true")
    sb_rep.add_argument("--dry-run", action="store_true")
    sb_stats = bs.add_parser("stats", help="Show daily writing stats and streak")
    sb_stats.add_argument("--book-id", default=None)
    sb_stats.add_argument("--days", type=int, default=30)
    sb_audit = bs.add_parser("audit", help="Run zero-LLM book-wide craft and volume drift audit")
    sb_audit.add_argument("book_id")

    # backup
    sp_bak = sub.add_parser("backup", help="Manage online SQLite WAL backups")
    baks = sp_bak.add_subparsers(dest="action", required=True)
    baks.add_parser("list")
    sbak_c = baks.add_parser("create")
    sbak_c.add_argument("--tag", default="manual")

    # volume
    sp_vol = sub.add_parser("volume", help="Manage book volumes/arcs")
    vs = sp_vol.add_subparsers(dest="action", required=True)
    sv_list = vs.add_parser("list")
    sv_list.add_argument("book_id")
    sv_up = vs.add_parser("upsert")
    sv_up.add_argument("book_id")
    sv_up.add_argument("--id")
    sv_up.add_argument("--volume-no", type=int)
    sv_up.add_argument("--title", required=True)
    sv_up.add_argument("--summary")
    sv_up.add_argument("--goal")
    sv_del = vs.add_parser("delete")
    sv_del.add_argument("volume_id")

    # char
    sp_char = sub.add_parser("char", help="Manage characters")
    cs = sp_char.add_subparsers(dest="action", required=True)
    sc_list = cs.add_parser("list")
    sc_list.add_argument("book_id")
    sc_up = cs.add_parser("upsert")
    sc_up.add_argument("book_id")
    sc_up.add_argument("--id")
    sc_up.add_argument("--name", required=True)
    sc_up.add_argument("--role")
    sc_up.add_argument("--profile")
    sc_up.add_argument("--voice")
    sc_up.add_argument("--secrets")
    sc_up.add_argument("--relationships")
    sc_up.add_argument("--current-state")
    sc_up.add_argument("--always-include", type=int, choices=[0, 1])
    sc_del = cs.add_parser("delete")
    sc_del.add_argument("char_id")

    # lore
    sp_lore = sub.add_parser("lore", help="Manage world lore")
    ls = sp_lore.add_subparsers(dest="action", required=True)
    sl_list = ls.add_parser("list")
    sl_list.add_argument("book_id")
    sl_up = ls.add_parser("upsert")
    sl_up.add_argument("book_id")
    sl_up.add_argument("--id")
    sl_up.add_argument("--category")
    sl_up.add_argument("--title", required=True)
    sl_up.add_argument("--content")
    sl_up.add_argument("--keywords")
    sl_up.add_argument("--always-include", type=int, choices=[0, 1])
    sl_del = ls.add_parser("delete")
    sl_del.add_argument("lore_id")

    # thread
    sp_th = sub.add_parser("thread", help="Manage plot threads / foreshadowing")
    ts = sp_th.add_subparsers(dest="action", required=True)
    st_list = ts.add_parser("list")
    st_list.add_argument("book_id")
    st_up = ts.add_parser("upsert")
    st_up.add_argument("book_id")
    st_up.add_argument("--id")
    st_up.add_argument("--title", required=True)
    st_up.add_argument("--kind")
    st_up.add_argument("--status")
    st_up.add_argument("--description")
    st_up.add_argument("--introduced-chapter", type=int)
    st_up.add_argument("--payoff-plan")
    st_del = ts.add_parser("delete")
    st_del.add_argument("thread_id")

    # chapter
    sp_ch = sub.add_parser("chapter", help="Manage chapters & fetch writing briefs")
    chs = sp_ch.add_subparsers(dest="action", required=True)
    sch_list = chs.add_parser("list")
    sch_list.add_argument("book_id")
    sch_create = chs.add_parser("create")
    sch_create.add_argument("book_id")
    sch_create.add_argument("--chapter-no", type=int)
    sch_create.add_argument("--title", default="")
    sch_create.add_argument("--timeline-marker", default="")
    sch_create.add_argument("--outline", default="")
    sch_show = chs.add_parser("show")
    sch_show.add_argument("chapter_ref")
    sch_show.add_argument("--book-id")
    sch_brief = chs.add_parser("brief")
    sch_brief.add_argument("chapter_ref")
    sch_brief.add_argument("--book-id")
    sch_brief.add_argument("--raw", action="store_true", help="Print Markdown brief directly")
    sch_brief.add_argument("--include-draft", action="store_true")
    sch_write = chs.add_parser("write")
    sch_write.add_argument("chapter_ref")
    sch_write.add_argument("--book-id")
    sch_write.add_argument("--content-file")
    sch_write.add_argument("--stdin", action="store_true")
    sch_write.add_argument("--title")
    sch_write.add_argument("--timeline-marker")
    sch_write.add_argument("--note", default="agent write")
    sch_write.add_argument("--status")
    sch_patch = chs.add_parser("patch")
    sch_patch.add_argument("chapter_ref")
    sch_patch.add_argument("--book-id")
    sch_patch.add_argument("--find-file", required=True)
    sch_patch.add_argument("--replace-file", required=True)
    sch_patch.add_argument("--replace-all", action="store_true")
    sch_patch.add_argument("--note", default="agent patch")
    sch_out = chs.add_parser("outline")
    sch_out.add_argument("chapter_ref")
    sch_out.add_argument("--book-id")
    sch_out.add_argument("--outline-file")
    sch_out.add_argument("--text")
    sch_out.add_argument("--title")
    sch_out.add_argument("--timeline-marker")
    sch_ver = chs.add_parser("versions")
    sch_ver.add_argument("chapter_ref")
    sch_ver.add_argument("--book-id")
    sch_res = chs.add_parser("restore")
    sch_res.add_argument("chapter_ref")
    sch_res.add_argument("version_id")
    sch_res.add_argument("--book-id")
    sch_chk = chs.add_parser("check", help="Run zero-LLM literary craft diagnostic on a chapter")
    sch_chk.add_argument("chapter_ref")
    sch_chk.add_argument("--book-id")
    sch_reo = chs.add_parser("reorder", help="Reorder all chapters in a book")
    sch_reo.add_argument("book_id")
    sch_reo.add_argument("--ids", required=True, help="Comma-separated ordered chapter IDs")
    sch_ins = chs.add_parser("insert", help="Insert a new chapter after a given chapter_no")
    sch_ins.add_argument("book_id")
    sch_ins.add_argument("--after", type=int, default=0)
    sch_ins.add_argument("--title", default="")
    sch_ins.add_argument("--volume-id", default=None)

    # memory
    sp_mem = sub.add_parser("memory", help="Commit structured post-chapter memory (zero-LLM)")
    ms = sp_mem.add_subparsers(dest="action", required=True)
    sm_c = ms.add_parser("commit")
    sm_c.add_argument("chapter_ref")
    sm_c.add_argument("--book-id")
    sm_c.add_argument("--file", required=True, help="JSON file (or '-' for stdin)")
    sm_c.add_argument("--propose", action="store_true", help="Queue as pending card instead of direct commit")

    # search
    sp_sr = sub.add_parser("search", help="Full-text search across a book")
    sp_sr.add_argument("book_id")
    sp_sr.add_argument("query")
    sp_sr.add_argument("--limit", type=int, default=10)

    # trend (Topic & Trend Studio, zero-LLM)
    sp_tr = sub.add_parser("trend", help="Manage Topic & Trend Studio entries (zero-LLM)")
    trs = sp_tr.add_subparsers(dest="action", required=True)
    str_list = trs.add_parser("list")
    str_list.add_argument("--platform", default="")
    str_list.add_argument("--source", default="")
    str_list.add_argument("--search", default="")
    str_up = trs.add_parser("upsert")
    str_up.add_argument("--id")
    str_up.add_argument("--platform", default="番茄男频")
    str_up.add_argument("--category", default="")
    str_up.add_argument("--title", required=True)
    str_up.add_argument("--golden-finger", default="")
    str_up.add_argument("--genre", default="")
    str_up.add_argument("--tags", default="")
    str_up.add_argument("--heat-score", type=int, default=85)
    str_up.add_argument("--hook-formula", default="")
    str_up.add_argument("--pitfalls", default="")
    str_up.add_argument("--sample-idea", default="")
    str_up.add_argument("--source", default="agent")
    str_up.add_argument("--source-url", default="")
    str_up.add_argument("--published-at", default="")
    str_up.add_argument("--pinned", action="store_true")
    str_del = trs.add_parser("delete")
    str_del.add_argument("trend_id")
    str_rss = trs.add_parser("fetch-rss")
    str_rss.add_argument("--platform", action="append", default=[])
    str_rss.add_argument("--limit", type=int, default=8)

    # export
    sp_ex = sub.add_parser("export", help="Export book to md/txt/json/docx")
    sp_ex.add_argument("book_id")
    sp_ex.add_argument("--format", default="md", choices=["md", "txt", "json", "docx"])
    sp_ex.add_argument("--out")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    db_path = get_db_path(args.db)

    if args.cmd == "serve":
        import os

        import uvicorn

        os.environ["NOVELOS_DB_PATH"] = db_path
        from .api import create_app

        uvicorn.run(create_app(db_path=db_path), host=args.host, port=args.port)
        return 0

    if args.cmd == "mcp":
        serve_stdio(db_path)
        return 0

    init_db(db_path)
    conn = get_conn(db_path)
    try:
        out: Any
        if args.cmd == "book":
            if args.action == "list":
                out = list_books(conn)
            elif args.action == "create":
                out = create_book(
                    conn,
                    {
                        "title": args.title,
                        "genre": args.genre,
                        "premise": args.premise,
                        "writing_rules": args.writing_rules,
                        "style_sample": args.style_sample,
                        "pov": args.pov,
                        "target_chapter_words": args.target_words,
                    },
                )
            elif args.action == "init":
                out = init_book_bundle(conn, _read_json_file(args.file))
            elif args.action == "show":
                out = get_book_overview(conn, args.book_id)
            elif args.action == "update":
                patch = {
                    "title": args.title,
                    "genre": args.genre,
                    "premise": args.premise,
                    "writing_rules": args.writing_rules,
                    "style_sample": args.style_sample,
                    "pov": args.pov,
                    "target_chapter_words": args.target_words,
                }
                out = update_book(conn, args.book_id, patch)
            elif args.action == "delete":
                delete_book(conn, args.book_id)
                out = {"ok": True}
            elif args.action == "import":
                raw_text = Path(args.file).read_text(encoding="utf-8")
                out = import_manuscript(
                    conn,
                    text=raw_text,
                    title=args.title,
                    genre=args.genre,
                    pov=args.pov,
                    target_chapter_words=args.target_words,
                    book_id=args.book_id,
                )
            elif args.action == "replace":
                out = replace_in_book_chapters(
                    conn,
                    args.book_id,
                    args.find_text,
                    args.replace_text,
                    case_sensitive=not args.ignore_case,
                    use_regex=args.regex,
                    include_titles=args.include_titles,
                    dry_run=args.dry_run,
                )
            elif args.action == "stats":
                out = get_writing_stats(conn, args.book_id, days=args.days)
            elif args.action == "audit":
                out = analyze_book_craft(conn, args.book_id)
        elif args.cmd == "backup":
            if args.action == "list":
                out = {"backups": list_db_backups(db_path)}
            elif args.action == "create":
                out = create_db_backup(db_path, tag=args.tag)
        elif args.cmd == "volume":
            if args.action == "list":
                out = list_volumes(conn, args.book_id)
            elif args.action == "upsert":
                out = upsert_volume(
                    conn,
                    args.book_id,
                    {
                        "id": args.id,
                        "volume_no": args.volume_no,
                        "title": args.title,
                        "summary": args.summary,
                        "goal": args.goal,
                    },
                )
            elif args.action == "delete":
                delete_volume(conn, args.volume_id)
                out = {"ok": True}
        elif args.cmd == "char":
            if args.action == "list":
                out = list_characters(conn, args.book_id)
            elif args.action == "upsert":
                out = upsert_character(
                    conn,
                    args.book_id,
                    {
                        "id": args.id,
                        "name": args.name,
                        "role": args.role,
                        "profile": args.profile,
                        "voice": args.voice,
                        "secrets": args.secrets,
                        "relationships": args.relationships,
                        "current_state": args.current_state,
                        "always_include": bool(args.always_include) if args.always_include is not None else None,
                    },
                )
            elif args.action == "delete":
                delete_character(conn, args.char_id)
                out = {"ok": True}
        elif args.cmd == "lore":
            if args.action == "list":
                out = list_lore(conn, args.book_id)
            elif args.action == "upsert":
                out = upsert_lore(
                    conn,
                    args.book_id,
                    {
                        "id": args.id,
                        "category": args.category,
                        "title": args.title,
                        "content": args.content,
                        "keywords": args.keywords,
                        "always_include": bool(args.always_include) if args.always_include is not None else None,
                    },
                )
            elif args.action == "delete":
                delete_lore(conn, args.lore_id)
                out = {"ok": True}
        elif args.cmd == "thread":
            if args.action == "list":
                out = list_threads(conn, args.book_id)
            elif args.action == "upsert":
                out = upsert_thread(
                    conn,
                    args.book_id,
                    {
                        "id": args.id,
                        "title": args.title,
                        "kind": args.kind,
                        "status": args.status,
                        "description": args.description,
                        "introduced_chapter": args.introduced_chapter,
                        "payoff_plan": args.payoff_plan,
                    },
                )
            elif args.action == "delete":
                delete_thread(conn, args.thread_id)
                out = {"ok": True}
        elif args.cmd == "chapter":
            if args.action == "list":
                out = list_chapters(conn, args.book_id, include_content=False)
            elif args.action == "create":
                out = create_chapter(
                    conn,
                    args.book_id,
                    {
                        "chapter_no": args.chapter_no,
                        "title": args.title,
                        "timeline_marker": args.timeline_marker,
                        "outline": args.outline,
                    },
                )
            elif args.action == "show":
                out = get_chapter_by_ref(conn, args.chapter_ref, args.book_id)
            elif args.action == "brief":
                ch = get_chapter_by_ref(conn, args.chapter_ref, args.book_id)
                out = build_chapter_brief(
                    conn,
                    ch["book_id"],
                    ch["id"],
                    include_current_draft=args.include_draft,
                    include_craft_guide=True,
                )
                if args.raw:
                    print(out["brief_markdown"])
                    return 0
            elif args.action == "write":
                ch = get_chapter_by_ref(conn, args.chapter_ref, args.book_id)
                content = _read_text_arg(args.content_file, args.stdin)
                out = save_chapter_content(
                    conn,
                    ch["id"],
                    content,
                    title=args.title,
                    timeline_marker=args.timeline_marker,
                    status=args.status,
                    source="agent_write",
                    note=args.note,
                    snapshot_previous=True,
                )
            elif args.action == "patch":
                ch = get_chapter_by_ref(conn, args.chapter_ref, args.book_id)
                find_text = Path(args.find_file).read_text(encoding="utf-8")
                replace_text = Path(args.replace_file).read_text(encoding="utf-8")
                out = patch_chapter_content(
                    conn,
                    ch["id"],
                    find_text,
                    replace_text,
                    replace_all=args.replace_all,
                    source="agent_patch",
                    note=args.note,
                )
            elif args.action == "outline":
                ch = get_chapter_by_ref(conn, args.chapter_ref, args.book_id)
                outline_val = (
                    Path(args.outline_file).read_text(encoding="utf-8") if args.outline_file else args.text
                )
                out = update_chapter(
                    conn,
                    ch["id"],
                    {"outline": outline_val, "title": args.title, "timeline_marker": args.timeline_marker},
                )
            elif args.action == "versions":
                ch = get_chapter_by_ref(conn, args.chapter_ref, args.book_id)
                out = list_chapter_versions(conn, ch["id"])
            elif args.action == "restore":
                ch = get_chapter_by_ref(conn, args.chapter_ref, args.book_id)
                out = restore_chapter_version(conn, ch["id"], args.version_id)
            elif args.action == "check":
                ch = get_chapter_by_ref(conn, args.chapter_ref, args.book_id)
                out = analyze_chapter_craft(conn, ch["book_id"], ch["id"])
            elif args.action == "reorder":
                cids = [x.strip() for x in args.ids.split(",") if x.strip()]
                out = reorder_chapters(conn, args.book_id, cids)
            elif args.action == "insert":
                ins_data: dict[str, Any] = {"title": args.title}
                if args.volume_id is not None:
                    ins_data["volume_id"] = args.volume_id
                out = insert_chapter_at(conn, args.book_id, after_chapter_no=args.after, data=ins_data)
        elif args.cmd == "memory":
            ch = get_chapter_by_ref(conn, args.chapter_ref, args.book_id)
            mode = "propose" if args.propose else "direct"
            out = commit_memory(conn, ch["id"], _read_json_file(args.file), mode=mode)
        elif args.cmd == "search":
            out = search_book(conn, args.book_id, args.query, limit=args.limit)
        elif args.cmd == "trend":
            if args.action == "list":
                out = list_trends(conn, platform=args.platform, source=args.source, search=args.search)
            elif args.action == "upsert":
                out = upsert_trend(
                    conn,
                    {
                        "id": args.id,
                        "platform": args.platform,
                        "category": args.category,
                        "title": args.title,
                        "golden_finger": args.golden_finger,
                        "genre": args.genre,
                        "tags": args.tags,
                        "heat_score": args.heat_score,
                        "hook_formula": args.hook_formula,
                        "pitfalls": args.pitfalls,
                        "sample_idea": args.sample_idea,
                        "source": args.source,
                        "source_url": args.source_url,
                        "published_at": args.published_at,
                        "pinned": args.pinned,
                    },
                )
            elif args.action == "delete":
                delete_trend(conn, args.trend_id)
                out = {"ok": True}
            elif args.action == "fetch-rss":
                fetched = fetch_live_trend_signals(platforms=args.platform or None)
                saved = save_raw_rss_signals(conn, fetched["signals"], limit=args.limit) if fetched["signals"] else []
                out = {
                    "fetched_count": fetched["fetched_count"],
                    "saved_count": len(saved),
                    "saved": saved,
                    "errors": fetched["errors"],
                }
        elif args.cmd == "export":
            if args.format == "docx":
                if not args.out:
                    raise ValueError("DOCX export requires --out <path>")
                filename, _mt, raw_bytes = export_book_bytes(conn, args.book_id, "docx")
                Path(args.out).write_bytes(raw_bytes)
                out = {"ok": True, "path": args.out, "filename": filename, "bytes": len(raw_bytes)}
            else:
                filename, _mt, content = export_book(conn, args.book_id, args.format)
                if args.out:
                    Path(args.out).write_text(content, encoding="utf-8")
                    out = {"ok": True, "path": args.out, "filename": filename, "chars": len(content)}
                else:
                    print(content, end="")
                    return 0
        else:
            parser.error(f"Unknown command: {args.cmd}")
            return 2

        _print_json(out, pretty=args.pretty)
        return 0
    except Exception as exc:
        _print_json({"ok": False, "error": str(exc)}, pretty=args.pretty)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
