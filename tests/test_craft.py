"""Zero-LLM literary craft analyzer tests + strict AST import isolation check."""

from __future__ import annotations

import ast
from pathlib import Path

from novelos.craft import analyze_chapter_craft, analyze_prose_text
from novelos.db import (
    create_chapter,
    get_conn,
    init_book_bundle,
    init_db,
    save_chapter_content,
    upsert_character,
    upsert_thread,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_craft_and_mcp_never_import_llm() -> None:
    for rel in ("novelos/craft.py", "novelos/mcp_server.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=rel)
        imports: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.append(node.module)
        assert not any("llm" in name for name in imports), f"{rel} must not import llm: {imports}"


def test_analyze_prose_detects_cliches_choppy_rhythm_and_overdue_threads() -> None:
    # Empty chapter returns clean baseline.
    empty = analyze_prose_text("", target_words=2800, chapter_no=6, threads=[
        {"id": "t1", "title": "旧铜锁", "kind": "foreshadow", "status": "open", "introduced_chapter": 1}
    ])
    assert empty["status"] == "empty"
    assert empty["craft_score"] == 0
    assert len(empty["overdue_threads"]) == 1
    assert empty["overdue_threads"][0]["chapters_open"] == 5

    # Choppy PPT draft packed with AI clichés and sentence crutches.
    lines = [
        "他走进房间。",
        "空气仿佛凝固。",
        "他心中五味杂陈。",
        "她瞳孔骤缩。",
        "嘴角勾起一抹冷笑。",
        "不是恐惧，是兴奋。",
        "不是怜悯，是算计。",
        "不是退让，是试探。",
        "他抬起手。",
        "他推开门。",
        "雨停了。",
        "灯灭了。",
    ]
    raw = "\n".join(lines)
    report = analyze_prose_text(
        raw,
        target_words=2000,
        chapter_no=8,
        outline="沈青梧在门外等他。",
        characters=[
            {"name": "梁砚"},
            {"name": "沈青梧"},
        ],
        threads=[
            {"id": "th_1", "title": "旧墨斗", "kind": "foreshadow", "status": "open", "introduced_chapter": 2},
        ],
    )
    assert report["status"] == "ok"
    assert report["craft_score"] < 65
    assert report["short_narrative_ratio"] == 1.0
    assert report["max_consecutive_short_narrative"] >= 10
    assert report["length_status"] == "short"
    phrases = {h["phrase"] for h in report["cliche_hits"]}
    assert {"空气仿佛凝固", "五味杂陈", "瞳孔骤缩", "嘴角勾起一抹"} <= phrases
    # Every snippet must be an exact verbatim substring of raw so editor locate works.
    for hit in report["cliche_hits"]:
        assert hit["snippet"] in raw
    assert any(pa["label"] == "不是……而是/是……" for pa in report["pattern_alerts"])
    assert "沈青梧" in report["missing_outline_characters"]
    assert report["overdue_threads"][0]["title"] == "旧墨斗"
    assert report["overdue_threads"][0]["chapters_open"] == 6


def test_analyze_chapter_craft_uses_db_records_and_rewards_clean_prose(tmp_path: Path) -> None:
    db_path = str(tmp_path / "craft.db")
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        book = init_book_bundle(conn, {"title": "干净测试书", "target_chapter_words": 400})["book"]
        upsert_character(conn, book["id"], {"name": "沈青梧", "role": "女主"})
        upsert_character(conn, book["id"], {"name": "梁砚", "role": "男主"})
        upsert_thread(
            conn,
            book["id"],
            {"title": "旧戏票", "kind": "foreshadow", "status": "open", "introduced_chapter": 1},
        )
        ch = create_chapter(
            conn,
            book["id"],
            {"chapter_no": 2, "title": "夜雨", "outline": "青梧和梁砚核对旧戏票。"},
        )
        clean_prose = (
            "雨点砸在铁皮檐上，发出密集的闷响。梁砚把铜钥匙拍在柜台上，指节沾着半干的木屑，目光扫过门帘后那道湿漉漉的影子。"
            "柜台里的老座钟刚敲过十下，潮气顺着地砖缝往裤脚里钻，纸灯笼在穿堂风里微微晃了一圈，把门槛的雨水照得发亮。\n\n"
            "“票根我留在袖口里了，你别伸手去抢。”青梧把录音机放在木桌上，按下暂停键，磁带轮轴咔哒一声卡死。\n\n"
            "“我只看背面盖的章。”梁砚俯身拨开沾水的油纸，借着昏黄灯光翻过票角，红色油墨缺了右下角一笔，像是被人用指甲硬生生刮掉的。"
            "他把票面重新压回桌板，抬眼望向黑漆漆的院门，巷子尽头传来一阵拖沓的木屐声，由远及近，停在了门槛外面三步。"
            "青梧顺手抄起桌上的旧折尺，反手扣紧了门栓，呼吸放得极轻，两人隔着一尺宽的桌面各自盯着门缝底下渗进来的黑水。\n\n"
            "“刚才那人没打伞，”青梧低声道，“鞋底却踩不出半点水声。”\n\n"
            "梁砚没有接话，只是把墨斗里的线头缠在左手食指上，拽紧两寸，让绷直的棉线贴住门板内侧。"
            "院门外静了足足五息，随后有人屈起指节，不轻不重地在锁孔上方敲了两下，震得门环轻轻磕碰木料，落下几点灰白石灰粉。"
        )
        save_chapter_content(conn, ch["id"], clean_prose, source="manual")
        report = analyze_chapter_craft(conn, book["id"], ch["id"])
        assert report["craft_score"] >= 90
        assert report["cliche_hits"] == []
        assert report["missing_outline_characters"] == []
        assert "沈青梧" in report["characters_present"]
        assert "梁砚" in report["characters_present"]
        assert report["overdue_threads"] == []
        assert report["length_status"] == "ok"
        assert 0.10 <= report["dialogue_ratio"] <= 0.45
    finally:
        conn.close()
