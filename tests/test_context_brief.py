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


def test_brief_temporal_character_state_and_volume_summary_compression(tmp_path: Path) -> None:
    from novelos.db import commit_memory, upsert_character
    from novelos.longform import upsert_volume

    db_path = str(tmp_path / "temporal_vol.db")
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        book = init_book_bundle(conn, {"title": "长卷测试"})["book"]
        bid = book["id"]
        vol1 = upsert_volume(
            conn,
            bid,
            {
                "volume_no": 1,
                "title": "雾都起局",
                "summary": "林烬在雾都夺下旧钟楼，与顾衡决裂并发现血契残页。",
                "goal": "立住立足点",
            },
        )
        vol2 = upsert_volume(
            conn,
            bid,
            {
                "volume_no": 2,
                "title": "北境行",
                "summary": "",
                "goal": "北上查明血契来源",
            },
        )
        upsert_character(conn, bid, {"name": "林烬", "role": "主角", "current_state": "初始状态", "always_include": True})
        upsert_character(conn, bid, {"name": "无历史角", "role": "配角", "current_state": "旧模式状态", "always_include": True})

        chs = []
        for n in range(1, 10):
            vid = vol1["id"] if n <= 3 else vol2["id"]
            c = create_chapter(
                conn,
                bid,
                {"chapter_no": n, "title": f"第{n}节", "volume_id": vid, "summary": f"第{n}章细摘要"},
            )
            save_chapter_content(conn, c["id"], f"这是第{n}章正文尾段。", source="agent_write")
            chs.append(c)

        # Record state at ch2 and ch8 (future spoiler relative to ch3!)
        commit_memory(
            conn,
            chs[1]["id"],
            {"character_updates": [{"name": "林烬", "current_state": "第2章状态：左手包扎"}]},
            mode="direct",
        )
        commit_memory(
            conn,
            chs[7]["id"],
            {"character_updates": [{"name": "林烬", "current_state": "第8章剧透：已成北境侯"}]},
            mode="direct",
        )
        # Rewriting ch3 must see ch2 state, NOT ch8 future spoiler; character with no history falls back.
        brief_ch3 = build_chapter_brief(conn, bid, chs[2]["id"])
        assert "第2章状态：左手包扎" in brief_ch3["brief_markdown"]
        assert "第8章剧透：已成北境侯" not in brief_ch3["brief_markdown"]
        assert "旧模式状态" in brief_ch3["brief_markdown"]
        assert brief_ch3["stats"]["temporal_state_applied"] == 1
        assert "所属分卷" in brief_ch3["brief_markdown"] and "雾都起局" in brief_ch3["brief_markdown"]

        # Committing memory on an earlier chapter (ch1) must NOT clobber latest characters.current_state (ch8).
        commit_memory(
            conn,
            chs[0]["id"],
            {"character_updates": [{"name": "林烬", "current_state": "第1章状态：安然无恙"}]},
            mode="direct",
        )
        latest_state = conn.execute(
            "SELECT current_state FROM characters WHERE book_id = ? AND name = '林烬'", (bid,)
        ).fetchone()["current_state"]
        assert latest_state == "第8章剧透：已成北境侯"

        # Writing ch10 (vol2): vol1 chapters are all in older_chapters and have volume summary -> collapsed!
        ch10 = create_chapter(
            conn,
            bid,
            {"chapter_no": 10, "title": "雪关", "volume_id": vol2["id"], "outline": "林烬抵达雪关。"},
        )
        brief_ch10 = build_chapter_brief(conn, bid, ch10["id"])
        assert "### 前卷总览" in brief_ch10["brief_markdown"]
        assert "雾都起局" in brief_ch10["brief_markdown"]
        assert "第1–3章" in brief_ch10["brief_markdown"]
        assert "第1章细摘要" not in brief_ch10["brief_markdown"]
        assert brief_ch10["stats"]["volume_summary_count"] == 1
        assert "北上查明血契来源" in brief_ch10["brief_markdown"]
        assert "第8章剧透：已成北境侯" in brief_ch10["brief_markdown"]
    finally:
        conn.close()


def test_brief_drift_guard_injects_recent_quality_warnings_without_trimming_tail(tmp_path: Path) -> None:
    db_path = str(tmp_path / "drift_guard.db")
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        book = init_book_bundle(conn, {"title": "纠偏测试书", "target_chapter_words": 2000})["book"]
        bid = book["id"]
        c1 = create_chapter(conn, bid, {"chapter_no": 1, "title": "起势"})
        save_chapter_content(
            conn,
            c1["id"],
            "他走进巷子，**加粗词条**亮起！爆炸！！轰鸣！！\n" + ("雨落在石板上。" * 30),
            source="agent_write",
        )
        c2 = create_chapter(conn, bid, {"chapter_no": 2, "title": "赶工"})
        tail_anchor = "UNIQUE_TAIL_ANCHOR_1200_CHECK"
        save_chapter_content(
            conn,
            c2["id"],
            ("雨夜巷战短段落。" * 30) + " " + tail_anchor,
            source="agent_write",
        )
        c3 = create_chapter(conn, bid, {"chapter_no": 3, "title": "续章", "outline": "UNIQUE_OUTLINE_CHECK"})
        brief = build_chapter_brief(conn, bid, c3["id"])
        assert brief["stats"]["drift_warning_count"] == 3
        assert len(brief["recent_drift_warnings"]) == 3
        md = brief["brief_markdown"]
        assert "### 近期质量纠偏提醒" in md
        assert "Markdown" in md
        assert "叹号" in md
        assert "字数偏短" in md
        assert tail_anchor in md
        assert "UNIQUE_OUTLINE_CHECK" in md
    finally:
        conn.close()


def test_brief_warns_after_five_trailing_unreviewed_drafts(tmp_path: Path) -> None:
    from novelos.longform import save_chapter_critique

    db_path = str(tmp_path / "unreviewed_brief.db")
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        book = init_book_bundle(conn, {"title": "审读提醒测试", "target_chapter_words": 400})["book"]
        bid = book["id"]
        prose = "雨点落在檐下，他把灯芯挑亮了两分，听着巷尾渐渐走远的木屐声。" * 14
        chs = []
        for n in range(1, 6):
            c = create_chapter(conn, bid, {"chapter_no": n, "title": f"草稿{n}"})
            save_chapter_content(conn, c["id"], prose, source="agent_write")
            chs.append(c)
        c6 = create_chapter(conn, bid, {"chapter_no": 6, "title": "新章", "outline": "继续推进主线。"})

        brief = build_chapter_brief(conn, bid, c6["id"])
        assert brief["stats"]["trailing_unreviewed_drafts"] == 5
        assert any("草稿态" in w and "save_chapter_critique" in w for w in brief["recent_drift_warnings"])
        assert "save_chapter_critique" in brief["brief_markdown"]

        save_chapter_critique(
            conn,
            bid,
            chs[-1]["id"],
            focus="阶段审读",
            result_dict={"overall_score": 90, "verdict": "可继续"},
            model="test",
        )
        cleared = build_chapter_brief(conn, bid, c6["id"])
        assert cleared["stats"]["trailing_unreviewed_drafts"] == 0
        assert not any("save_chapter_critique" in w for w in cleared["recent_drift_warnings"])
    finally:
        conn.close()
