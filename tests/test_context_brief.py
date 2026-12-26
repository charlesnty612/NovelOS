"""Tests for the 5-layer zero-LLM context brief assembler."""

from __future__ import annotations

from pathlib import Path

from novelos.context import PREVIOUS_TAIL_CHARS, build_chapter_brief
from novelos.db import create_chapter, get_conn, init_book_bundle, init_db, save_chapter_content


def test_five_layer_brief_and_tail_and_recall(tmp_path: Path) -> None:
    db_path = str(tmp_path / "ctx.db")
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        bundle = init_book_bundle(
            conn,
            {
                "title": "霜刃录",
                "genre": "古典悬疑武侠",
                "premise": "一把断刀牵出十年前旧案",
                "writing_rules": "禁现代网络词；动作优先",
                "style_sample": "雪粒打在灯笼纸上，沙沙作响。",
                "characters": [
                    {"name": "顾停云", "role": "主角", "voice": "语速慢，爱用冷笑收尾", "always_include": True},
                    {"name": "萧红叶", "role": "捕头", "voice": "干脆利落，少用修饰词", "always_include": False},
                    {"name": "无关路人", "role": "路人", "always_include": False},
                ],
                "lore": [
                    {"category": "world_rule", "title": "宵禁铁律", "content": "亥时后无牌斩立决", "always_include": True},
                    {"category": "item", "title": "墨麟刀", "content": "刀背刻着残缺兵符", "keywords": "墨麟,兵符"},
                    {"category": "location", "title": "南疆蛊寨", "content": "远在万里之外", "keywords": "南疆"},
                ],
                "threads": [
                    {"title": "旧案密信", "kind": "foreshadow", "status": "open", "description": "信封盖着半枚朱印"},
                    {"title": "已解小案", "kind": "subplot", "status": "resolved", "description": "早已结案"},
                ],
            },
        )
        book_id = bundle["book"]["id"]
        ch1 = create_chapter(conn, book_id, {"chapter_no": 1, "title": "断刀", "summary": "顾停云捡到墨麟刀"})
        save_chapter_content(
            conn,
            ch1["id"],
            "顾停云在雪地里拾起墨麟刀，发现刀背上的残缺兵符刻着『北境』二字。",
            source="agent_write",
        )
        # Create intermediate chapters so chapter 8 triggers older timeline compression + FTS recall.
        for n in range(2, 8):
            ch = create_chapter(
                conn,
                book_id,
                {"chapter_no": n, "title": f"过场{n}", "summary": f"第{n}章摘要内容", "timeline_marker": f"第{n}日"},
            )
            if n == 7:
                tail_body = ("他抬步走过石桥。" * 150) + "\n\n门缝里忽然递出一张沾血的兵符拓片。"
                save_chapter_content(conn, ch["id"], tail_body, source="agent_write")

        ch8 = create_chapter(
            conn,
            book_id,
            {"chapter_no": 8, "title": "拓片真伪", "outline": "萧红叶逼问墨麟刀上的兵符来源。"},
        )
        res = build_chapter_brief(conn, book_id, ch8["id"], include_craft_guide=True)
        md = res["brief_markdown"]

        # Layer 1 & 2
        assert "禁现代网络词" in md
        assert "雪粒打在灯笼纸上" in md
        # Layer 3: active characters matched + voice preserved; irrelevant excluded
        assert "顾停云" in res["selected_characters"]
        assert "萧红叶" in res["selected_characters"]
        assert "无关路人" not in res["selected_characters"]
        assert "语速慢，爱用冷笑收尾" in md
        # Layer 4: always_include + keyword matched lore; unrelated excluded; only open threads
        assert "宵禁铁律" in res["selected_lore"]
        assert "墨麟刀" in res["selected_lore"]
        assert "南疆蛊寨" not in res["selected_lore"]
        assert "旧案密信" in res["active_threads"]
        assert "已解小案" not in res["active_threads"]
        # Layer 5: older summary, recent summary, verbatim prev tail, FTS recall from ch1
        assert "早期脉络" in md
        assert "近期章节摘要" in md
        assert "沾血的兵符拓片" in md
        assert res["stats"]["has_previous_tail"] is True
        assert res["stats"]["previous_chapter_no"] == 7
        assert len(res["recalled_passages"]) >= 1
        assert res["recalled_passages"][0]["chapter_no"] == 1
        # Craft guide included for Agent mode
        assert "写作手艺提示" in md
        assert res["stats"]["char_count"] > PREVIOUS_TAIL_CHARS // 2
    finally:
        conn.close()


def test_brief_budget_trims_history_but_preserves_tail_and_outline(tmp_path: Path) -> None:
    db_path = str(tmp_path / "trim.db")
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        book = init_book_bundle(conn, {"title": "超长测试书"})["book"]
        for n in range(1, 20):
            ch = create_chapter(
                conn,
                book["id"],
                {"chapter_no": n, "title": f"章{n}", "summary": "长摘要" * 800},
            )
            if n == 19:
                save_chapter_content(conn, ch["id"], "神圣尾段锚点句子绝对不能被裁掉。", source="agent_write")
        ch20 = create_chapter(
            conn,
            book["id"],
            {"chapter_no": 20, "title": "终局前夜", "outline": "神圣本章细纲绝对不能被裁掉。"},
        )
        res = build_chapter_brief(conn, book["id"], ch20["id"])
        assert res["stats"]["trimmed"] is True
        assert "神圣尾段锚点句子绝对不能被裁掉" in res["brief_markdown"]
        assert "神圣本章细纲绝对不能被裁掉" in res["brief_markdown"]

        # Tight custom budget (e.g. critique mode) must still preserve tail and outline.
        tight = build_chapter_brief(conn, book["id"], ch20["id"], max_chars=4000)
        assert tight["stats"]["trimmed"] is True
        assert "神圣尾段锚点句子绝对不能被裁掉" in tight["brief_markdown"]
        assert "神圣本章细纲绝对不能被裁掉" in tight["brief_markdown"]
    finally:
        conn.close()


def test_brief_given_name_match_overdue_thread_and_summary_fallback(tmp_path: Path) -> None:
    from novelos.db import upsert_character, upsert_thread

    db_path = str(tmp_path / "v4_brief.db")
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        book = init_book_bundle(conn, {"title": "长篇连续性测试"})["book"]
        upsert_character(conn, book["id"], {"name": "沈青梧", "role": "女主", "always_include": False})
        upsert_character(conn, book["id"], {"name": "顾明远", "role": "配角", "always_include": False})
        upsert_character(conn, book["id"], {"name": "周明远", "role": "配角", "always_include": False})
        upsert_thread(
            conn,
            book["id"],
            {
                "title": "旧铜铃",
                "kind": "foreshadow",
                "status": "open",
                "introduced_chapter": 1,
                "description": "铃舌刻着师父名号",
            },
        )
        upsert_thread(
            conn,
            book["id"],
            {
                "title": "院门黑水",
                "kind": "foreshadow",
                "status": "escalated",
                "introduced_chapter": 6,
                "description": "黑水开始逆流",
            },
        )
        ch1 = create_chapter(conn, book["id"], {"chapter_no": 1, "title": "入巷", "outline": "主角夜探戏院。"})
        save_chapter_content(conn, ch1["id"], "雨夜入巷，门锁响了一声。他看见门槛渗出水迹，随后走上台阶。", source="agent_write")
        ch7 = create_chapter(
            conn,
            book["id"],
            {"chapter_no": 7, "title": "重返", "outline": "青梧发现院门黑水，同时联系明远。"},
        )
        res = build_chapter_brief(conn, book["id"], ch7["id"])
        # Unique 2-char Chinese given name matches; ambiguous suffix "明远" does not falsely pick both.
        assert "沈青梧" in res["selected_characters"]
        assert "顾明远" not in res["selected_characters"]
        assert "周明远" not in res["selected_characters"]
        # Fallback excerpt used instead of blank placeholder.
        assert "（未提炼摘要·节选）" in res["brief_markdown"]
        assert res["stats"]["unextracted_chapter_count"] >= 1
        # Overdue thread annotated and matched/escalated thread sorted first.
        assert res["stats"]["overdue_thread_count"] == 1
        assert "已埋6章未收" in res["brief_markdown"]
        assert res["active_threads"][0] == "院门黑水"
    finally:
        conn.close()
