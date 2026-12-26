"""Tests for SQLite schema, CRUD, versioning, patching, FTS5 search, export, and memory commit."""

from __future__ import annotations

from pathlib import Path

import pytest

from novelos.db import (
    _infer_gf_and_genre,
    apply_memory_proposal,
    clear_trends,
    commit_memory,
    create_chapter,
    delete_book,
    delete_trend,
    dismiss_memory_proposal,
    get_book,
    get_chapter,
    get_conn,
    get_global_usage_summary,
    init_book_bundle,
    init_db,
    list_chapter_versions,
    list_characters,
    list_lore,
    list_threads,
    list_trends,
    log_usage,
    patch_chapter_content,
    restore_chapter_version,
    save_chapter_content,
    search_book,
    upsert_character,
    upsert_trend,
)
from novelos.export import export_book


def _setup_db(tmp_path: Path) -> str:
    db_path = str(tmp_path / "test.db")
    init_db(db_path)
    return db_path


def test_init_bundle_and_crud(tmp_path: Path) -> None:
    db_path = _setup_db(tmp_path)
    conn = get_conn(db_path)
    try:
        bundle = init_book_bundle(
            conn,
            {
                "title": "雾夜典当行",
                "genre": "都市悬疑",
                "premise": "能典当记忆的旧铺子",
                "writing_rules": "冷峻克制",
                "style_sample": "雨点砸在铜铃上。",
                "characters": [
                    {"name": "沈砚", "role": "主角", "voice": "话少，喜欢反问", "always_include": True},
                    {"name": "陆知微", "role": "刑警", "voice": "干脆利落"},
                ],
                "lore": [
                    {"category": "world_rule", "title": "典当铁律", "content": "只当记忆不当命", "keywords": "当票,记忆"}
                ],
                "threads": [
                    {"title": "失踪的铜铃", "kind": "foreshadow", "description": "门楣缺了一只铃", "introduced_chapter": 1}
                ],
                "chapters": [{"chapter_no": 1, "title": "雨夜来客", "outline": "陆知微叩门问当票"}],
            },
        )
        book_id = bundle["book"]["id"]
        assert bundle["book"]["chapter_count"] == 1
        assert len(list_characters(conn, book_id)) == 2
        assert len(list_lore(conn, book_id)) == 1
        assert len(list_threads(conn, book_id)) == 1

        # Upsert by exact name updates without duplicating.
        updated_char = upsert_character(conn, book_id, {"name": "沈砚", "current_state": "右臂缠纱布"})
        assert updated_char["current_state"] == "右臂缠纱布"
        assert len(list_characters(conn, book_id)) == 2

        # Cascade delete cleans child tables and FTS.
        delete_book(conn, book_id)
        with pytest.raises(KeyError):
            get_book(conn, book_id)
        assert conn.execute("SELECT COUNT(*) FROM characters WHERE book_id = ?", (book_id,)).fetchone()[0] == 0
    finally:
        conn.close()


def test_versioning_patch_restore_and_fts_search(tmp_path: Path) -> None:
    db_path = _setup_db(tmp_path)
    conn = get_conn(db_path)
    try:
        book = init_book_bundle(conn, {"title": "寒灯记"})["book"]
        ch = create_chapter(conn, book["id"], {"chapter_no": 1, "title": "破庙夜雨"})
        ch = save_chapter_content(conn, ch["id"], "沈砚推开破庙木门，风卷着铜铃声钻进来。", source="agent_write")
        assert ch["word_count"] > 0
        assert ch["status"] == "draft"
        assert list_chapter_versions(conn, ch["id"]) == []

        # Patch replaces exactly once and snapshots previous text.
        ch2 = patch_chapter_content(conn, ch["id"], "铜铃声", "铁马声", note="改器物")
        assert "铁马声" in ch2["content"]
        versions = list_chapter_versions(conn, ch["id"])
        assert len(versions) == 1
        assert "铜铃声" in versions[0]["content"]

        # Not-found and ambiguous errors are explicit.
        with pytest.raises(ValueError):
            patch_chapter_content(conn, ch["id"], "不存在的句子", "新句")

        save_chapter_content(conn, ch["id"], "风吹灯，风吹纸。", source="manual")
        with pytest.raises(ValueError):
            patch_chapter_content(conn, ch["id"], "风", "雨")
        ch3 = patch_chapter_content(conn, ch["id"], "风", "雨", replace_all=True)
        assert ch3["content"] == "雨吹灯，雨吹纸。"

        # Restore older version.
        restored = restore_chapter_version(conn, ch["id"], versions[0]["id"])
        assert "铜铃声" in restored["content"]

        # Search finds updated content and excludes replaced text.
        hits = search_book(conn, book["id"], "铜铃声")
        assert len(hits["chapters"]) == 1
        assert hits["chapters"][0]["chapter_no"] == 1

        # Export works in md / txt / json.
        fn_md, _mt, md = export_book(conn, book["id"], "md")
        assert fn_md.endswith(".md") and "寒灯记" in md and "铜铃声" in md
        fn_txt, _mt, txt = export_book(conn, book["id"], "txt")
        assert fn_txt.endswith(".txt") and "破庙夜雨" in txt
        fn_json, _mt, js = export_book(conn, book["id"], "json")
        assert fn_json.endswith(".json") and "破庙夜雨" in js
    finally:
        conn.close()


def test_memory_direct_and_propose_apply_dismiss(tmp_path: Path) -> None:
    db_path = _setup_db(tmp_path)
    conn = get_conn(db_path)
    try:
        bundle = init_book_bundle(
            conn,
            {
                "title": "长河暗档",
                "characters": [{"name": "林迟", "role": "主角", "current_state": "在北城"}],
                "threads": [{"title": "黑匣钥匙", "kind": "foreshadow", "description": "钥匙下落不明"}],
                "chapters": [{"chapter_no": 1, "title": "旧码头"}, {"chapter_no": 2, "title": "渡船"}],
            },
        )
        ch1, ch2 = bundle["chapters"][0], bundle["chapters"][1]
        book_id = bundle["book"]["id"]

        # Direct commit (Agent mode) updates canonical state immediately.
        direct = commit_memory(
            conn,
            ch1["id"],
            {
                "summary": "林迟在旧码头从船夫手里拿到半枚铜钥匙。",
                "timeline_marker": "雨夜 · 旧码头",
                "character_updates": [{"name": "林迟", "current_state": "手持半枚铜钥匙，肩部擦伤"}],
                "new_characters": [{"name": "老周", "role": "船夫", "voice": "烟嗓短句"}],
                "thread_updates": [{"title": "黑匣钥匙", "action": "advance", "description": "已得半枚"}],
                "lore_updates": [{"category": "item", "title": "铜钥匙", "content": "断成两截", "keywords": "钥匙"}],
            },
            mode="direct",
        )
        assert direct["mode"] == "direct"
        assert direct["applied"]["characters_updated"] == 1
        assert direct["applied"]["characters_created"] == 1
        assert get_chapter(conn, ch1["id"])["timeline_marker"] == "雨夜 · 旧码头"
        assert any(t["status"] == "escalated" for t in list_threads(conn, book_id))

        # Propose mode queues pending card for selective human approval.
        prop_res = commit_memory(
            conn,
            ch2["id"],
            {
                "summary": "渡船遇伏。",
                "character_updates": [{"name": "林迟", "current_state": "坠江"}],
                "new_characters": [{"name": "假道士", "role": "反派"}],
            },
            mode="propose",
        )
        pid = prop_res["proposal"]["id"]
        assert prop_res["proposal"]["status"] == "pending"

        # Apply only summary and character_updates, skip new_characters.
        applied = apply_memory_proposal(
            conn,
            pid,
            selection={"summary": True, "character_updates": [0], "new_characters": []},
        )
        assert applied["applied"]["summary_updated"] is True
        assert applied["applied"]["characters_created"] == 0
        assert applied["proposal"]["status"] == "applied"
        assert not any(c["name"] == "假道士" for c in list_characters(conn, book_id))

        # Dismiss path works cleanly.
        prop2 = commit_memory(conn, ch2["id"], {"summary": "忽略"}, mode="propose")
        dismissed = dismiss_memory_proposal(conn, prop2["proposal"]["id"])
        assert dismissed["status"] == "dismissed"
    finally:
        conn.close()


def test_trend_topics_seed_crud_and_filter(tmp_path: Path) -> None:
    db_path = _setup_db(tmp_path)
    # Re-initializing DB must stay idempotent and not duplicate curated tracks.
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        all_items = list_trends(conn)
        assert len(all_items) == 10
        assert all(it.get("golden_finger") and it.get("genre") for it in all_items)
        assert len(list_trends(conn, platform="番茄男频")) == 5
        assert len(list_trends(conn, platform="起点男频")) == 5
        assert len(list_trends(conn, search="规则怪谈")) >= 1

        # Auto-compose title from golden_finger + genre
        gf_item = upsert_trend(
            conn,
            {"platform": "番茄男频", "golden_finger": "提取合成词条", "genre": "都市高武", "source": "user"},
        )
        assert gf_item["title"] == "提取合成词条 + 都市高武"
        delete_trend(conn, gf_item["id"])

        # Dedupe upsert by (platform, title)
        t1 = upsert_trend(conn, {"platform": "番茄男频", "title": "戏院改规流", "heat_score": 150, "source": "user"})
        assert t1["heat_score"] == 100
        t2 = upsert_trend(conn, {"platform": "番茄男频", "title": "戏院改规流", "pinned": True, "source": "user"})
        assert t2["id"] == t1["id"]
        assert t2["pinned"] == 1
        assert list_trends(conn)[0]["id"] == t1["id"]

        # Fresh live_rss item with lower heat must appear immediately after pinned items
        # and ahead of static curated items (heat 96).
        live = upsert_trend(
            conn,
            {"platform": "番茄男频", "title": "最新风向测试卡", "heat_score": 85, "source": "live_rss"},
        )
        ordered = list_trends(conn)
        assert ordered[0]["id"] == t1["id"]
        assert ordered[1]["id"] == live["id"]
        assert ordered[2]["source"] == "curated"

        delete_trend(conn, live["id"])
        delete_trend(conn, t1["id"])
        assert len(list_trends(conn, source="user")) == 0

        # Tightened _infer_gf_and_genre must not split legacy '×' into fake golden_finger.
        assert _infer_gf_and_genre("现代都市×妖修", "都市妖修") == ("", "都市妖修")
        assert _infer_gf_and_genre("提取词条 + 都市高武") == ("提取词条", "都市高武")

        # clear_trends clears only unpinned target source and rejects 'curated'.
        live_unpinned = upsert_trend(conn, {"platform": "番茄男频", "title": "旧联网1", "source": "live_rss"})
        live_pinned = upsert_trend(
            conn, {"platform": "番茄男频", "title": "旧联网置顶", "source": "live_rss", "pinned": True}
        )
        user_note = upsert_trend(conn, {"platform": "番茄男频", "title": "我的笔记", "source": "user"})
        assert clear_trends(conn, source="live_rss", keep_pinned=True) == 1
        remaining_ids = {t["id"] for t in list_trends(conn)}
        assert live_unpinned["id"] not in remaining_ids
        assert live_pinned["id"] in remaining_ids
        assert user_note["id"] in remaining_ids
        assert len(list_trends(conn, source="curated")) == 10
        with pytest.raises(ValueError):
            clear_trends(conn, source="curated")
        delete_trend(conn, live_pinned["id"])
        delete_trend(conn, user_note["id"])

        # Global usage summary includes book_id IS NULL calls.
        log_usage(
            conn, None, None, "trend_refresh", "MiniMax-M4",
            {"prompt": 200, "completion": 100, "reasoning": 20}, 2000,
        )
        conn.commit()
        g_usage = get_global_usage_summary(conn)
        assert g_usage["calls"] == 1
        assert g_usage["total_tokens"] == 300
        assert g_usage["avg_tokens_per_sec"] == 50.0
    finally:
        conn.close()


def test_longform_volumes_reorder_insert_critiques_import_and_docx(tmp_path: Path) -> None:
    import io
    import zipfile

    from novelos.db import get_book_overview
    from novelos.export import export_book_bytes
    from novelos.importers import import_manuscript, preview_manuscript_import
    from novelos.longform import (
        delete_volume,
        insert_chapter_at,
        list_chapter_critiques,
        list_volumes,
        reorder_chapters,
        save_chapter_critique,
        upsert_volume,
    )

    db_path = _setup_db(tmp_path)
    conn = get_conn(db_path)
    try:
        # 1. Import TXT/Markdown manuscript with volumes & chapters
        raw_text = (
            "# 旧城听雨录\n"
            "民国旧书店的怪谈奇案。\n\n"
            "第一卷 纸人街\n"
            "第一章 雨夜敲门\n"
            "门缝里递进来一张湿透的当票。\n\n"
            "第二章 铜锁\n"
            "老掌柜擦干眼镜，锁孔里全是铁锈。\n\n"
            "第二卷 渡口灯\n"
            "第三章 夜航船\n"
            "雾气沉下来，船头挂起两盏白灯笼。\n"
        )
        preview = preview_manuscript_import(raw_text)
        assert preview["title"] == "旧城听雨录"
        assert len(preview["volumes"]) == 2
        assert preview["chapter_count"] == 3
        assert preview["total_words"] > 0

        imported = import_manuscript(conn, text=raw_text, genre="民俗悬疑")
        book_id = imported["book"]["id"]
        assert imported["imported_chapters"] == 3
        assert len(imported["volumes"]) == 2

        vols = list_volumes(conn, book_id)
        assert len(vols) == 2
        assert vols[0]["chapter_count"] == 2
        assert vols[1]["chapter_count"] == 1

        # Append mode imports extra chapter without wiping existing ones
        appended = import_manuscript(
            conn,
            text="第四章 回声\n钟楼敲了三下，回声却有四下。",
            book_id=book_id,
        )
        assert appended["imported_chapters"] == 1
        overview = get_book_overview(conn, book_id)
        assert len(overview["chapters"]) == 4

        ch1, ch2, ch3, ch4 = overview["chapters"]

        # 2. Verify ai_revise snapshot source is preserved (not downgraded to manual)
        save_chapter_content(conn, ch1["id"], "门缝里递进来一张染血的当票。", source="ai_revise", note="定向精修")
        vers = list_chapter_versions(conn, ch1["id"])
        assert vers[0]["source"] == "ai_revise"

        # 3. Record character state history & thread introduced_chapter, then reorder chapters
        upsert_character(conn, book_id, {"name": "陈砚", "role": "主角", "current_state": "初入旧书店"})
        commit_memory(
            conn,
            ch2["id"],
            {
                "summary": "陈砚发现铜锁异状",
                "character_updates": [{"name": "陈砚", "current_state": "掌心沾满铁锈"}],
                "thread_updates": [{"title": "铁锈铜锁", "action": "new", "description": "锁眼带血"}],
            },
            mode="direct",
        )
        # Reorder: move ch2 to position 1
        reordered = reorder_chapters(conn, book_id, [ch2["id"], ch1["id"], ch3["id"], ch4["id"]])
        assert [c["id"] for c in reordered] == [ch2["id"], ch1["id"], ch3["id"], ch4["id"]]
        assert [c["chapter_no"] for c in reordered] == [1, 2, 3, 4]
        # Thread introduced_chapter should follow ch2 from 2 -> 1
        rust_thread = [t for t in list_threads(conn, book_id) if t["title"] == "铁锈铜锁"][0]
        assert rust_thread["introduced_chapter"] == 1
        # character_state_history should also move from 2 -> 1
        h_row = conn.execute(
            "SELECT chapter_no FROM character_state_history WHERE book_id = ?",
            (book_id,),
        ).fetchone()
        assert int(h_row["chapter_no"]) == 1

        # 4. Insert chapter at position 1 (after_chapter_no=0) shifts subsequent chapters & refs up
        inserted = insert_chapter_at(conn, book_id, after_chapter_no=0, data={"title": "序幕引子"})
        assert inserted["chapter_no"] == 1
        rust_thread = [t for t in list_threads(conn, book_id) if t["title"] == "铁锈铜锁"][0]
        assert rust_thread["introduced_chapter"] == 2
        h_row = conn.execute(
            "SELECT chapter_no FROM character_state_history WHERE book_id = ?",
            (book_id,),
        ).fetchone()
        assert int(h_row["chapter_no"]) == 2

        # 5. Critique persistence
        save_chapter_critique(
            conn,
            book_id,
            ch1["id"],
            "开场钩子",
            {"overall_verdict": "开场冷冽", "top_3_fixes": ["收紧结尾"]},
            model="MiniMax-M4",
        )
        crits = list_chapter_critiques(conn, ch1["id"])
        assert len(crits) == 1
        assert crits[0]["critique"]["overall_verdict"] == "开场冷冽"

        # 6. Pure-stdlib DOCX export produces a valid OOXML zip archive containing Chinese text
        fname, mtype, raw_bytes = export_book_bytes(conn, book_id, "docx")
        assert fname.endswith(".docx")
        assert "wordprocessingml.document" in mtype
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            names = set(zf.namelist())
            assert {"[Content_Types].xml", "word/document.xml", "word/styles.xml"} <= names
            doc_xml = zf.read("word/document.xml").decode("utf-8")
            assert "旧城听雨录" in doc_xml
            assert "纸人街" in doc_xml
            assert "染血的当票" in doc_xml

        # 7. Delete volume unassigns chapters without deleting them
        v_tmp = upsert_volume(conn, book_id, {"title": "临时卷"})
        delete_volume(conn, v_tmp["id"])
        assert len(list_volumes(conn, book_id)) == 2
        assert len(get_book_overview(conn, book_id)["chapters"]) == 5
    finally:
        conn.close()


def test_workspace_search_replace_stats_and_backups(tmp_path: Path) -> None:
    import sqlite3
    from datetime import datetime, timedelta

    from novelos.db import create_book, create_chapter, get_chapter, update_book
    from novelos.workspace_tools import (
        create_db_backup,
        find_in_book_chapters,
        get_writing_stats,
        list_db_backups,
        maybe_auto_daily_backup,
        replace_in_book_chapters,
    )

    db_path = _setup_db(tmp_path)
    conn = get_conn(db_path)
    try:
        book = create_book(conn, {"title": "替换测试书", "daily_word_goal": 500})
        bid = book["id"]
        update_book(conn, bid, {"daily_word_goal": 600})
        ch1 = create_chapter(conn, bid, {"chapter_no": 1, "title": "旧码头", "content": "青石桥头遇故人，OldTown风急。"})
        ch2 = create_chapter(conn, bid, {"chapter_no": 2, "title": "归舟", "content": "oldtown夜雨，青石桥灯灭。"})

        # Literal + case-insensitive + title match
        f_lit = find_in_book_chapters(conn, bid, "青石桥", include_titles=False)
        assert f_lit["total_matches"] == 2 and f_lit["matched_chapters"] == 2
        f_ci = find_in_book_chapters(conn, bid, "oldtown", case_sensitive=False)
        assert f_ci["total_matches"] == 2
        f_title = find_in_book_chapters(conn, bid, "旧码头", include_titles=True)
        assert f_title["total_matches"] == 1 and f_title["chapters"][0]["matches"][0]["field"] == "title"

        # Invalid regex raises ValueError
        with pytest.raises(ValueError):
            find_in_book_chapters(conn, bid, "[unclosed", use_regex=True)

        # Dry run leaves DB untouched
        dry = replace_in_book_chapters(conn, bid, "青石桥", "白石桥", dry_run=True)
        assert dry["dry_run"] is True and dry["total_replacements"] == 2
        assert "青石桥" in get_chapter(conn, ch1["id"])["content"]

        # Real replace with backslash safety & automatic batch_replace snapshots
        rep = replace_in_book_chapters(conn, bid, "青石桥", r"白石桥\1号")
        assert rep["total_replacements"] == 2 and rep["updated_chapters"] == 2
        assert r"白石桥\1号" in get_chapter(conn, ch1["id"])["content"]
        assert list_chapter_versions(conn, ch1["id"])[0]["source"] == "batch_replace"
        assert r"白石桥\1号" in get_chapter(conn, ch2["id"])["content"]

        # Writing stats track edits and compute streak cleanly
        yesterday = (datetime.now().date() - timedelta(days=1)).strftime("%Y-%m-%d")
        save_chapter_content(conn, ch1["id"], "青石桥头遇故人，OldTown风急。新增一大段文字用于统计。")
        conn.execute(
            """
            INSERT INTO writing_logs (id, book_id, log_date, words_added, words_deleted, net_words, edits_count, updated_at)
            VALUES ('wlog_yest', ?, ?, 320, 0, 320, 1, '2026-12-25T00:00:00+00:00')
            """,
            (bid, yesterday),
        )
        conn.commit()
        st = get_writing_stats(conn, bid, days=30)
        assert st["daily_word_goal"] == 600
        assert st["today_words_added"] > 0
        assert st["streak_days"] == 2
        assert len(st["daily"]) == 30

        # Online SQLite WAL backups & pruning
        b1 = create_db_backup(db_path, tag="t1", keep=2)
        b2 = create_db_backup(db_path, tag="t2", keep=2)
        b3 = create_db_backup(db_path, tag="t3", keep=2)
        assert b1["filename"] != b2["filename"]
        assert b3["pruned"] == 1
        bks = list_db_backups(db_path)
        assert len(bks) == 2
        # Verify backup integrity
        bconn = sqlite3.connect(bks[0]["path"])
        try:
            assert bconn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert bconn.execute("SELECT COUNT(*) FROM books").fetchone()[0] == 1
        finally:
            bconn.close()

        # maybe_auto_daily_backup creates at most one daily backup
        auto1 = maybe_auto_daily_backup(db_path, keep=5)
        auto2 = maybe_auto_daily_backup(db_path, keep=5)
        assert auto1 is not None and auto1["tag"] == "daily"
        assert auto2 is None
    finally:
        conn.close()
