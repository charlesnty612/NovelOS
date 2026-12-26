"""FastAPI application: zero-LLM tool endpoints + built-in MiniMax-M4 Web Copilot."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import REPO_ROOT, SECRET_MASK, get_db_path, mask_profile, mask_settings
from .context import build_chapter_brief
from .craft import analyze_chapter_craft
from .db import (
    activate_llm_profile,
    apply_memory_proposal,
    clear_trends,
    commit_memory,
    create_book,
    create_chapter,
    create_llm_profile,
    delete_book,
    delete_chapter,
    delete_character,
    delete_llm_profile,
    delete_lore,
    delete_thread,
    delete_trend,
    dismiss_memory_proposal,
    get_book,
    get_book_overview,
    get_book_usage_summary,
    get_chapter,
    get_conn,
    get_global_usage_summary,
    get_llm_profile,
    get_llm_settings,
    get_trend,
    init_book_bundle,
    init_db,
    list_books,
    list_chapter_versions,
    list_chapters,
    list_characters,
    list_llm_profiles,
    list_lore,
    list_memory_proposals,
    list_threads,
    list_trends,
    patch_chapter_content,
    resolve_search_credentials,
    restore_chapter_version,
    search_book,
    update_book,
    update_chapter,
    update_llm_profile,
    update_llm_settings,
    update_search_settings,
    upsert_character,
    upsert_lore,
    upsert_thread,
    upsert_trend,
)
from .export import export_book
from .llm import LLMClient, LLMError
from .websearch import SEARCH_PROVIDER_PRESETS, test_web_search
from .writer import (
    brainstorm_book,
    critique_chapter,
    expand_trend_derivatives,
    extract_chapter_memory,
    get_client,
    mashup_trend_pitches,
    plan_chapter,
    plan_chapters_batch,
    refresh_live_trends,
    stream_brainstorm_book,
    stream_critique_chapter,
    stream_draft_chapter,
    stream_expand_trend_derivatives,
    stream_extract_chapter_memory,
    stream_mashup_trend_pitches,
    stream_plan_chapter,
    stream_plan_chapters_batch,
    stream_refresh_live_trends,
    stream_rewrite_selection,
)


def _wants_stream(req: Request, stream: bool) -> bool:
    return bool(stream or "text/event-stream" in (req.headers.get("accept") or "").lower())


def _sse_stream(events: Iterator[dict[str, Any]]) -> Iterator[str]:
    try:
        for ev in events:
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
    except Exception as exc:
        err_ev = {"type": "error", "error": str(exc)}
        yield f"data: {json.dumps(err_ev, ensure_ascii=False)}\n\n"


def create_app(
    db_path: str | None = None,
    client_factory: Callable[[str], LLMClient] | None = None,
) -> FastAPI:
    resolved_db = get_db_path(db_path)
    make_client = client_factory or get_client

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        init_db(resolved_db)
        yield

    app = FastAPI(title="NovelOS v2", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(KeyError)
    @app.exception_handler(LookupError)
    async def _not_found(_req: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=404, content={"error": "not_found", "detail": str(exc)})

    @app.exception_handler(ValueError)
    async def _bad_request(_req: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": "bad_request", "detail": str(exc)})

    @app.exception_handler(LLMError)
    async def _llm_error(_req: Request, exc: LLMError) -> JSONResponse:
        return JSONResponse(
            status_code=502,
            content={"error": "llm_error", "detail": str(exc), "status_code": exc.status_code},
        )

    def _conn():
        return get_conn(resolved_db)

    # ------------------------------------------------------------------
    # Health & Settings
    # ------------------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        conn = _conn()
        try:
            book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
            settings = mask_settings(get_llm_settings(conn))
        finally:
            conn.close()
        return {
            "status": "ok",
            "version": __version__,
            "books": book_count,
            "model": settings["model"],
            "has_api_key": settings["has_api_key"],
            "project_root": str(REPO_ROOT),
            "python_exe": sys.executable,
            "db_path": str(resolved_db),
        }

    @app.get("/api/usage")
    def api_global_usage() -> dict[str, Any]:
        conn = _conn()
        try:
            return get_global_usage_summary(conn)
        finally:
            conn.close()

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        conn = _conn()
        try:
            return mask_settings(get_llm_settings(conn))
        finally:
            conn.close()

    @app.put("/api/settings")
    async def put_settings(req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            updated = update_llm_settings(conn, body if isinstance(body, dict) else {})
            return mask_settings(updated)
        finally:
            conn.close()

    @app.post("/api/settings/test")
    def test_settings() -> dict[str, Any]:
        return make_client(resolved_db).test_connection()

    # ------------------------------------------------------------------
    # Multi-Provider LLM Profiles
    # ------------------------------------------------------------------

    @app.get("/api/llm/profiles")
    def api_list_profiles() -> list[dict[str, Any]]:
        conn = _conn()
        try:
            return [mask_profile(p) for p in list_llm_profiles(conn)]
        finally:
            conn.close()

    @app.post("/api/llm/profiles", status_code=201)
    async def api_create_profile(req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return mask_profile(create_llm_profile(conn, body if isinstance(body, dict) else {}))
        finally:
            conn.close()

    @app.patch("/api/llm/profiles/{profile_id}")
    async def api_update_profile(profile_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return mask_profile(update_llm_profile(conn, profile_id, body if isinstance(body, dict) else {}))
        finally:
            conn.close()

    @app.post("/api/llm/profiles/{profile_id}/activate")
    async def api_activate_profile(profile_id: str, req: Request) -> dict[str, Any]:
        raw = await req.body()
        body = json.loads(raw) if raw else {}
        model = body.get("model") if isinstance(body, dict) else None
        effort = body.get("reasoning_effort") if isinstance(body, dict) else None
        conn = _conn()
        try:
            return mask_profile(
                activate_llm_profile(
                    conn,
                    profile_id,
                    model=str(model) if model is not None else None,
                    reasoning_effort=str(effort) if effort is not None else None,
                )
            )
        finally:
            conn.close()

    @app.post("/api/llm/profiles/{profile_id}/test")
    def api_test_profile(profile_id: str) -> dict[str, Any]:
        conn = _conn()
        try:
            prof = get_llm_profile(conn, profile_id)
        finally:
            conn.close()
        llm = client_factory(resolved_db) if client_factory else LLMClient.from_settings(prof)
        res = llm.test_connection()
        avail = [str(m).strip() for m in (res.get("available_models") or []) if str(m).strip()]
        conn = _conn()
        try:
            if avail:
                prof = update_llm_profile(conn, profile_id, {"models": avail})
            return {**res, "profile": mask_profile(prof)}
        finally:
            conn.close()

    @app.delete("/api/llm/profiles/{profile_id}")
    def api_delete_profile(profile_id: str) -> dict[str, bool]:
        conn = _conn()
        try:
            delete_llm_profile(conn, profile_id)
            return {"ok": True}
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Configurable Web Search Settings
    # ------------------------------------------------------------------

    def _masked_search_response(conn: Any) -> dict[str, Any]:
        s, key, key_source = resolve_search_credentials(conn)
        return {
            **s,
            "api_key": SECRET_MASK if (s.get("api_key") or key) and s["provider"] != "bing_rss" else "",
            "has_api_key": bool(key) or s["provider"] == "bing_rss",
            "key_source": key_source,
            "presets": SEARCH_PROVIDER_PRESETS,
        }

    @app.get("/api/search/settings")
    def api_get_search_settings() -> dict[str, Any]:
        conn = _conn()
        try:
            return _masked_search_response(conn)
        finally:
            conn.close()

    @app.put("/api/search/settings")
    async def api_put_search_settings(req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            update_search_settings(conn, body if isinstance(body, dict) else {})
            return _masked_search_response(conn)
        finally:
            conn.close()

    @app.post("/api/search/test")
    async def api_test_search(req: Request) -> dict[str, Any]:
        raw = await req.body()
        body = json.loads(raw) if raw else {}
        q = str(body.get("query") or "2026 男频网文 爆款题材") if isinstance(body, dict) else "2026 男频网文 爆款题材"
        return test_web_search(resolved_db, query=q)

    # ------------------------------------------------------------------
    # Topic & Trend Studio (Zero-LLM CRUD + RSS refresh + AI mashup)
    # ------------------------------------------------------------------

    @app.get("/api/trends")
    def api_list_trends(
        platform: str = Query(""),
        source: str = Query(""),
        search: str = Query(""),
    ) -> list[dict[str, Any]]:
        conn = _conn()
        try:
            return list_trends(conn, platform=platform, source=source, search=search)
        finally:
            conn.close()

    @app.post("/api/trends", status_code=201)
    async def api_create_trend(req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return upsert_trend(conn, body if isinstance(body, dict) else {})
        finally:
            conn.close()

    @app.patch("/api/trends/{trend_id}")
    async def api_update_trend(trend_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            get_trend(conn, trend_id)
            return upsert_trend(conn, {**(body if isinstance(body, dict) else {}), "id": trend_id})
        finally:
            conn.close()

    @app.delete("/api/trends/{trend_id}")
    def api_delete_trend(trend_id: str) -> dict[str, bool]:
        conn = _conn()
        try:
            delete_trend(conn, trend_id)
            return {"ok": True}
        finally:
            conn.close()

    @app.post("/api/trends/clear")
    async def api_clear_trends(req: Request) -> dict[str, int]:
        raw = await req.body()
        body = json.loads(raw) if raw else {}
        src = str(body.get("source") or "live_rss") if isinstance(body, dict) else "live_rss"
        keep_pinned = bool(body.get("keep_pinned", True)) if isinstance(body, dict) else True
        conn = _conn()
        try:
            deleted = clear_trends(conn, source=src, keep_pinned=keep_pinned)
            return {"deleted": deleted}
        finally:
            conn.close()

    @app.post("/api/trends/refresh")
    async def api_refresh_trends(req: Request, stream: bool = Query(False)) -> Response:
        raw = await req.body()
        body = json.loads(raw) if raw else {}
        if not isinstance(body, dict):
            body = {}
        platforms = body.get("platforms")
        custom_query = str(body.get("custom_query") or "").strip()
        synthesize = bool(body.get("synthesize", True))
        batch_index = int(body.get("batch_index") or 0)
        exclude_raw = body.get("exclude_titles")
        exclude_titles = [str(x) for x in exclude_raw] if isinstance(exclude_raw, list) else None
        kwargs = {
            "platforms": [str(p) for p in platforms] if isinstance(platforms, list) else None,
            "custom_query": custom_query,
            "synthesize": synthesize,
            "batch_index": batch_index,
            "exclude_titles": exclude_titles,
            "client": make_client(resolved_db) if synthesize else None,
        }
        if _wants_stream(req, stream):
            return StreamingResponse(
                _sse_stream(stream_refresh_live_trends(resolved_db, **kwargs)),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        return JSONResponse(content=refresh_live_trends(resolved_db, **kwargs))

    @app.post("/api/trends/expand")
    async def api_expand_trends(req: Request, stream: bool = Query(False)) -> Response:
        body = await req.json()
        exclude_raw = body.get("exclude_titles")
        exclude_titles = [str(x) for x in exclude_raw] if isinstance(exclude_raw, list) else None
        kwargs = {
            "trend_id": str(body.get("trend_id") or ""),
            "expand_mode": str(body.get("expand_mode") or "both"),
            "seed_golden_finger": str(body.get("seed_golden_finger") or ""),
            "seed_genre": str(body.get("seed_genre") or ""),
            "seed_keyword": str(body.get("seed_keyword") or ""),
            "seed_title": str(body.get("seed_title") or ""),
            "seed_hook": str(body.get("seed_hook") or ""),
            "platform": str(body.get("platform") or ""),
            "direction": str(body.get("direction") or ""),
            "use_web_search": bool(body.get("use_web_search", True)),
            "exclude_titles": exclude_titles,
            "client": make_client(resolved_db),
        }
        if _wants_stream(req, stream):
            return StreamingResponse(
                _sse_stream(stream_expand_trend_derivatives(resolved_db, **kwargs)),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        return JSONResponse(content=expand_trend_derivatives(resolved_db, **kwargs))

    @app.post("/api/trends/mashup")
    async def api_mashup_trends(req: Request, stream: bool = Query(False)) -> Response:
        body = await req.json()
        exclude_raw = body.get("exclude_titles")
        exclude_titles = [str(x) for x in exclude_raw] if isinstance(exclude_raw, list) else None
        kwargs = {
            "platform": str(body.get("platform") or "番茄男频"),
            "selected_ids": [str(x) for x in (body.get("selected_ids") or [])],
            "tags": [str(x) for x in (body.get("tags") or [])],
            "user_idea": str(body.get("user_idea") or ""),
            "use_web_search": bool(body.get("use_web_search", False)),
            "exclude_titles": exclude_titles,
            "client": make_client(resolved_db),
        }
        if _wants_stream(req, stream):
            return StreamingResponse(
                _sse_stream(stream_mashup_trend_pitches(resolved_db, **kwargs)),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        return JSONResponse(content=mashup_trend_pitches(resolved_db, **kwargs))

    # ------------------------------------------------------------------
    # Books (Zero-LLM CRUD + init + AI brainstorm)
    # ------------------------------------------------------------------

    @app.get("/api/books")
    def api_list_books() -> list[dict[str, Any]]:
        conn = _conn()
        try:
            return list_books(conn)
        finally:
            conn.close()

    @app.post("/api/books", status_code=201)
    async def api_create_book(req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return create_book(conn, body if isinstance(body, dict) else {})
        finally:
            conn.close()

    @app.post("/api/books/init", status_code=201)
    async def api_init_book(req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return init_book_bundle(conn, body if isinstance(body, dict) else {})
        finally:
            conn.close()

    @app.post("/api/books/brainstorm", status_code=201)
    async def api_brainstorm_book(req: Request, stream: bool = Query(False)) -> Response:
        body = await req.json()
        kwargs = {
            "genre": str(body.get("genre") or ""),
            "style_hint": str(body.get("style_hint") or ""),
            "chapter_count": int(body.get("chapter_count") or 5),
            "save": bool(body.get("save", True)),
            "client": make_client(resolved_db),
        }
        if _wants_stream(req, stream):
            return StreamingResponse(
                _sse_stream(stream_brainstorm_book(resolved_db, str(body.get("idea") or ""), **kwargs)),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        return JSONResponse(
            status_code=201,
            content=brainstorm_book(resolved_db, str(body.get("idea") or ""), **kwargs),
        )

    @app.get("/api/books/{book_id}")
    def api_get_book(book_id: str) -> dict[str, Any]:
        conn = _conn()
        try:
            return get_book_overview(conn, book_id)
        finally:
            conn.close()

    @app.patch("/api/books/{book_id}")
    async def api_update_book(book_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return update_book(conn, book_id, body if isinstance(body, dict) else {})
        finally:
            conn.close()

    @app.delete("/api/books/{book_id}")
    def api_delete_book(book_id: str) -> dict[str, bool]:
        conn = _conn()
        try:
            delete_book(conn, book_id)
            return {"ok": True}
        finally:
            conn.close()

    @app.get("/api/books/{book_id}/search")
    def api_search_book(book_id: str, q: str = Query(""), limit: int = Query(10, ge=1, le=50)) -> dict[str, Any]:
        conn = _conn()
        try:
            return search_book(conn, book_id, q, limit=limit)
        finally:
            conn.close()

    @app.get("/api/books/{book_id}/usage")
    def api_book_usage(book_id: str) -> dict[str, Any]:
        conn = _conn()
        try:
            get_book(conn, book_id)
            return get_book_usage_summary(conn, book_id)
        finally:
            conn.close()

    @app.get("/api/books/{book_id}/export")
    def api_export_book(book_id: str, format: str = Query("md")) -> Response:
        conn = _conn()
        try:
            filename, media_type, content = export_book(conn, book_id, format)
        finally:
            conn.close()
        encoded = quote(filename)
        return Response(
            content=content,
            media_type=media_type,
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
        )

    # ------------------------------------------------------------------
    # Characters, Lore, Threads
    # ------------------------------------------------------------------

    @app.get("/api/books/{book_id}/characters")
    def api_list_characters(book_id: str) -> list[dict[str, Any]]:
        conn = _conn()
        try:
            return list_characters(conn, book_id)
        finally:
            conn.close()

    @app.post("/api/books/{book_id}/characters", status_code=201)
    async def api_create_character(book_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return upsert_character(conn, book_id, body if isinstance(body, dict) else {})
        finally:
            conn.close()

    @app.patch("/api/characters/{char_id}")
    async def api_update_character(char_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            row = conn.execute("SELECT book_id FROM characters WHERE id = ?", (char_id,)).fetchone()
            if row is None:
                raise KeyError(f"Character not found: {char_id}")
            return upsert_character(conn, row["book_id"], {**(body if isinstance(body, dict) else {}), "id": char_id})
        finally:
            conn.close()

    @app.delete("/api/characters/{char_id}")
    def api_delete_character(char_id: str) -> dict[str, bool]:
        conn = _conn()
        try:
            delete_character(conn, char_id)
            return {"ok": True}
        finally:
            conn.close()

    @app.get("/api/books/{book_id}/lore")
    def api_list_lore(book_id: str) -> list[dict[str, Any]]:
        conn = _conn()
        try:
            return list_lore(conn, book_id)
        finally:
            conn.close()

    @app.post("/api/books/{book_id}/lore", status_code=201)
    async def api_create_lore(book_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return upsert_lore(conn, book_id, body if isinstance(body, dict) else {})
        finally:
            conn.close()

    @app.patch("/api/lore/{lore_id}")
    async def api_update_lore(lore_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            row = conn.execute("SELECT book_id FROM lore_entries WHERE id = ?", (lore_id,)).fetchone()
            if row is None:
                raise KeyError(f"Lore entry not found: {lore_id}")
            return upsert_lore(conn, row["book_id"], {**(body if isinstance(body, dict) else {}), "id": lore_id})
        finally:
            conn.close()

    @app.delete("/api/lore/{lore_id}")
    def api_delete_lore(lore_id: str) -> dict[str, bool]:
        conn = _conn()
        try:
            delete_lore(conn, lore_id)
            return {"ok": True}
        finally:
            conn.close()

    @app.get("/api/books/{book_id}/threads")
    def api_list_threads(book_id: str) -> list[dict[str, Any]]:
        conn = _conn()
        try:
            return list_threads(conn, book_id)
        finally:
            conn.close()

    @app.post("/api/books/{book_id}/threads", status_code=201)
    async def api_create_thread(book_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return upsert_thread(conn, book_id, body if isinstance(body, dict) else {})
        finally:
            conn.close()

    @app.patch("/api/threads/{thread_id}")
    async def api_update_thread(thread_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            row = conn.execute("SELECT book_id FROM plot_threads WHERE id = ?", (thread_id,)).fetchone()
            if row is None:
                raise KeyError(f"Plot thread not found: {thread_id}")
            return upsert_thread(conn, row["book_id"], {**(body if isinstance(body, dict) else {}), "id": thread_id})
        finally:
            conn.close()

    @app.delete("/api/threads/{thread_id}")
    def api_delete_thread(thread_id: str) -> dict[str, bool]:
        conn = _conn()
        try:
            delete_thread(conn, thread_id)
            return {"ok": True}
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Chapters, Versions, Brief (Zero-LLM)
    # ------------------------------------------------------------------

    @app.get("/api/books/{book_id}/chapters")
    def api_list_chapters(book_id: str) -> list[dict[str, Any]]:
        conn = _conn()
        try:
            return list_chapters(conn, book_id, include_content=False)
        finally:
            conn.close()

    @app.post("/api/books/{book_id}/chapters", status_code=201)
    async def api_create_chapter(book_id: str, req: Request) -> dict[str, Any]:
        raw = await req.body()
        body = json.loads(raw) if raw else {}
        conn = _conn()
        try:
            return create_chapter(conn, book_id, body if isinstance(body, dict) else {})
        finally:
            conn.close()

    @app.post("/api/books/{book_id}/plan-batch")
    async def api_plan_batch(book_id: str, req: Request, stream: bool = Query(False)) -> Response:
        body = await req.json()
        kwargs = {
            "count": int(body.get("count") or 5),
            "direction": str(body.get("direction") or ""),
            "client": make_client(resolved_db),
        }
        if _wants_stream(req, stream):
            return StreamingResponse(
                _sse_stream(stream_plan_chapters_batch(resolved_db, book_id, **kwargs)),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        return JSONResponse(content=plan_chapters_batch(resolved_db, book_id, **kwargs))

    @app.get("/api/chapters/{chapter_id}")
    def api_get_chapter(chapter_id: str) -> dict[str, Any]:
        conn = _conn()
        try:
            return get_chapter(conn, chapter_id)
        finally:
            conn.close()

    @app.patch("/api/chapters/{chapter_id}")
    async def api_update_chapter(chapter_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return update_chapter(conn, chapter_id, body if isinstance(body, dict) else {})
        finally:
            conn.close()

    @app.delete("/api/chapters/{chapter_id}")
    def api_delete_chapter(chapter_id: str) -> dict[str, bool]:
        conn = _conn()
        try:
            delete_chapter(conn, chapter_id)
            return {"ok": True}
        finally:
            conn.close()

    @app.post("/api/chapters/{chapter_id}/patch")
    async def api_patch_chapter(chapter_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        conn = _conn()
        try:
            return patch_chapter_content(
                conn,
                chapter_id,
                str(body.get("find_text") or ""),
                str(body.get("replace_text") or ""),
                replace_all=bool(body.get("replace_all", False)),
                source=str(body.get("source") or "agent_patch"),
                note=str(body.get("note") or ""),
            )
        finally:
            conn.close()

    @app.get("/api/chapters/{chapter_id}/versions")
    def api_list_versions(chapter_id: str) -> list[dict[str, Any]]:
        conn = _conn()
        try:
            return list_chapter_versions(conn, chapter_id)
        finally:
            conn.close()

    @app.post("/api/chapters/{chapter_id}/versions/{version_id}/restore")
    def api_restore_version(chapter_id: str, version_id: str) -> dict[str, Any]:
        conn = _conn()
        try:
            return restore_chapter_version(conn, chapter_id, version_id)
        finally:
            conn.close()

    @app.get("/api/chapters/{chapter_id}/brief")
    @app.get("/api/chapters/{chapter_id}/context")
    def api_chapter_brief(
        chapter_id: str,
        include_current_draft: bool = Query(False),
        include_craft_guide: bool = Query(False),
    ) -> dict[str, Any]:
        conn = _conn()
        try:
            ch = get_chapter(conn, chapter_id)
            return build_chapter_brief(
                conn,
                ch["book_id"],
                chapter_id,
                include_current_draft=include_current_draft,
                include_craft_guide=include_craft_guide,
            )
        finally:
            conn.close()

    @app.get("/api/chapters/{chapter_id}/craft")
    def api_chapter_craft(chapter_id: str) -> dict[str, Any]:
        conn = _conn()
        try:
            ch = get_chapter(conn, chapter_id)
            return analyze_chapter_craft(conn, ch["book_id"], chapter_id)
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Memory Proposals & Direct Commit (Zero-LLM)
    # ------------------------------------------------------------------

    @app.post("/api/chapters/{chapter_id}/memory/commit")
    async def api_commit_memory(chapter_id: str, req: Request) -> dict[str, Any]:
        body = await req.json()
        payload = body.get("memory") if isinstance(body, dict) and "memory" in body else body
        mode = str(body.get("mode") or "direct") if isinstance(body, dict) else "direct"
        conn = _conn()
        try:
            return commit_memory(conn, chapter_id, dict(payload or {}), mode=mode)
        finally:
            conn.close()

    @app.get("/api/chapters/{chapter_id}/memory/proposals")
    def api_list_proposals(chapter_id: str) -> list[dict[str, Any]]:
        conn = _conn()
        try:
            get_chapter(conn, chapter_id)
            return list_memory_proposals(conn, chapter_id)
        finally:
            conn.close()

    @app.post("/api/memory/proposals/{proposal_id}/apply")
    async def api_apply_proposal(proposal_id: str, req: Request) -> dict[str, Any]:
        raw = await req.body()
        body = json.loads(raw) if raw else {}
        selection = body.get("selection") if isinstance(body, dict) else None
        conn = _conn()
        try:
            return apply_memory_proposal(conn, proposal_id, selection=selection)
        finally:
            conn.close()

    @app.post("/api/memory/proposals/{proposal_id}/dismiss")
    def api_dismiss_proposal(proposal_id: str) -> dict[str, Any]:
        conn = _conn()
        try:
            return dismiss_memory_proposal(conn, proposal_id)
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Built-in LLM Copilot Endpoints (Web UI / MiniMax-M4)
    # ------------------------------------------------------------------

    @app.post("/api/chapters/{chapter_id}/plan")
    async def api_plan_chapter(chapter_id: str, req: Request, stream: bool = Query(False)) -> Response:
        raw = await req.body()
        body = json.loads(raw) if raw else {}
        kwargs = {
            "direction": str(body.get("direction") or "") if isinstance(body, dict) else "",
            "client": make_client(resolved_db),
        }
        if _wants_stream(req, stream):
            return StreamingResponse(
                _sse_stream(stream_plan_chapter(resolved_db, chapter_id, **kwargs)),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        return JSONResponse(content=plan_chapter(resolved_db, chapter_id, **kwargs))

    @app.post("/api/chapters/{chapter_id}/draft")
    async def api_draft_chapter(
        chapter_id: str,
        req: Request,
        stream: bool = Query(True),
    ) -> Response:
        raw = await req.body()
        body = json.loads(raw) if raw else {}
        mode = str(body.get("mode") or "full") if isinstance(body, dict) else "full"
        if mode not in ("full", "continue", "revise"):
            return JSONResponse(status_code=400, content={"detail": f"Invalid draft mode: {mode}"})
        events = stream_draft_chapter(
            resolved_db,
            chapter_id,
            instruction=str(body.get("instruction") or ""),
            mode=mode,
            target_words=int(body["target_words"]) if body.get("target_words") else None,
            client=make_client(resolved_db),
        )
        if not stream:
            done: dict[str, Any] | None = None
            for ev in events:
                if ev["type"] == "done":
                    done = ev
            if done is None:
                raise LLMError("流意外结束")
            return JSONResponse(content=done)
        return StreamingResponse(
            _sse_stream(events),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/chapters/{chapter_id}/rewrite")
    async def api_rewrite_selection(
        chapter_id: str,
        req: Request,
        stream: bool = Query(True),
    ) -> Response:
        body = await req.json()
        events = stream_rewrite_selection(
            resolved_db,
            chapter_id,
            selection=str(body.get("selection") or ""),
            before_context=str(body.get("before_context") or ""),
            after_context=str(body.get("after_context") or ""),
            preset=str(body.get("preset") or "custom"),
            instruction=str(body.get("instruction") or ""),
            client=make_client(resolved_db),
        )
        if not stream:
            done: dict[str, Any] | None = None
            for ev in events:
                if ev["type"] == "done":
                    done = ev
            if done is None:
                raise LLMError("流意外结束")
            return JSONResponse(content=done)
        return StreamingResponse(
            _sse_stream(events),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/chapters/{chapter_id}/critique")
    async def api_critique_chapter(chapter_id: str, req: Request, stream: bool = Query(False)) -> Response:
        raw = await req.body()
        body = json.loads(raw) if raw else {}
        kwargs = {
            "focus": str(body.get("focus") or "") if isinstance(body, dict) else "",
            "client": make_client(resolved_db),
        }
        if _wants_stream(req, stream):
            return StreamingResponse(
                _sse_stream(stream_critique_chapter(resolved_db, chapter_id, **kwargs)),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        return JSONResponse(content=critique_chapter(resolved_db, chapter_id, **kwargs))

    @app.post("/api/chapters/{chapter_id}/memory/extract")
    async def api_extract_memory(chapter_id: str, req: Request, stream: bool = Query(False)) -> Response:
        client = make_client(resolved_db)
        if _wants_stream(req, stream):
            return StreamingResponse(
                _sse_stream(stream_extract_chapter_memory(resolved_db, chapter_id, client=client)),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        return JSONResponse(content=extract_chapter_memory(resolved_db, chapter_id, client=client))

    # ------------------------------------------------------------------
    # Built SPA static serving (when apps/web/dist exists)
    # ------------------------------------------------------------------

    dist_dir = REPO_ROOT / "apps" / "web" / "dist"
    index_file = dist_dir / "index.html"
    if index_file.exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/", include_in_schema=False)
        def _spa_root() -> FileResponse:
            return FileResponse(str(index_file))

        @app.get("/{full_path:path}", include_in_schema=False)
        def _spa_fallback(full_path: str) -> Response:
            if full_path.startswith("api/"):
                return JSONResponse(status_code=404, content={"error": "not_found"})
            candidate = (dist_dir / full_path).resolve()
            if str(candidate).startswith(str(dist_dir.resolve())) and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(index_file))

    return app


app = create_app()
