"""FastAPI routes for full-book search/replace, writing stats, backups, and AI bootstrap."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from .craft import analyze_book_craft
from .db import get_conn
from .llm import LLMClient
from .workspace_tools import (
    create_db_backup,
    find_in_book_chapters,
    get_writing_stats,
    list_db_backups,
    replace_in_book_chapters,
)
from .writer import bootstrap_book_memory, stream_bootstrap_book_memory


def register_workspace_routes(
    app: FastAPI,
    resolved_db: str,
    make_client: Callable[[str], LLMClient],
    read_json_dict: Callable[..., Awaitable[dict[str, Any]]],
    wants_stream: Callable[[Request, bool], bool],
    sse_stream: Callable[[Iterator[dict[str, Any]]], Iterator[str]],
) -> None:
    def _conn():
        return get_conn(resolved_db)

    @app.get("/api/books/{book_id}/find")
    def api_find_in_book(
        book_id: str,
        q: str = Query(..., min_length=1),
        case_sensitive: bool = Query(True),
        use_regex: bool = Query(False),
        include_titles: bool = Query(False),
    ) -> dict[str, Any]:
        conn = _conn()
        try:
            return find_in_book_chapters(
                conn,
                book_id,
                q,
                case_sensitive=case_sensitive,
                use_regex=use_regex,
                include_titles=include_titles,
            )
        finally:
            conn.close()

    @app.post("/api/books/{book_id}/replace")
    async def api_replace_in_book(book_id: str, req: Request) -> dict[str, Any]:
        body = await read_json_dict(req)
        find_text = str(body.get("find_text") or "")
        replace_text = str(body.get("replace_text") if body.get("replace_text") is not None else "")
        case_sensitive = bool(body.get("case_sensitive", True))
        use_regex = bool(body.get("use_regex", False))
        include_titles = bool(body.get("include_titles", False))
        raw_ids = body.get("chapter_ids")
        chapter_ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) else None
        dry_run = bool(body.get("dry_run", False))

        backup_filename = ""
        if not dry_run:
            try:
                b = create_db_backup(resolved_db, tag="pre_replace")
                backup_filename = str(b.get("filename") or "")
            except Exception:
                backup_filename = ""

        conn = _conn()
        try:
            res = replace_in_book_chapters(
                conn,
                book_id,
                find_text,
                replace_text,
                case_sensitive=case_sensitive,
                use_regex=use_regex,
                include_titles=include_titles,
                chapter_ids=chapter_ids,
                dry_run=dry_run,
            )
        finally:
            conn.close()
        if backup_filename:
            res["backup_filename"] = backup_filename
        return res

    @app.get("/api/books/{book_id}/stats")
    def api_book_stats(book_id: str, days: int = Query(30, ge=7, le=90)) -> dict[str, Any]:
        conn = _conn()
        try:
            return get_writing_stats(conn, book_id, days=days)
        finally:
            conn.close()

    @app.get("/api/books/{book_id}/craft-audit")
    def api_book_craft_audit(book_id: str) -> dict[str, Any]:
        conn = _conn()
        try:
            return analyze_book_craft(conn, book_id)
        finally:
            conn.close()

    @app.get("/api/stats")
    def api_global_stats(days: int = Query(30, ge=7, le=90)) -> dict[str, Any]:
        conn = _conn()
        try:
            return get_writing_stats(conn, None, days=days)
        finally:
            conn.close()

    @app.get("/api/backups")
    def api_list_backups() -> dict[str, Any]:
        return {"backups": list_db_backups(resolved_db)}

    @app.post("/api/backups")
    async def api_create_backup(req: Request) -> dict[str, Any]:
        body = await read_json_dict(req, allow_empty=True)
        tag = str(body.get("tag") or "manual")
        return create_db_backup(resolved_db, tag=tag)

    @app.post("/api/books/{book_id}/bootstrap-memory")
    async def api_bootstrap_book_memory(
        book_id: str,
        req: Request,
        stream: bool = Query(False),
    ) -> Response:
        body = await read_json_dict(req, allow_empty=True)
        kwargs: dict[str, Any] = {
            "max_chapters": int(body.get("max_chapters") or 6),
            "overwrite_book_meta": bool(body.get("overwrite_book_meta", False)),
            "client": make_client(resolved_db),
        }
        if wants_stream(req, stream):
            return StreamingResponse(
                sse_stream(stream_bootstrap_book_memory(resolved_db, book_id, **kwargs)),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        return JSONResponse(
            content=await run_in_threadpool(bootstrap_book_memory, resolved_db, book_id, **kwargs)
        )
