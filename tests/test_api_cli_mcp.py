"""End-to-end tests for FastAPI REST/SSE, zero-LLM CLI subprocess, and stdio MCP Server."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from novelos.api import create_app
from novelos.db import init_db
from novelos.llm import LLMClient
from novelos.mcp_server import handle_rpc_request


class _MockClient(LLMClient):
    def __init__(self) -> None:
        super().__init__(api_key="mock", model="MiniMax-M4")

    def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        sys_msg = messages[0]["content"] if messages else ""
        if "总策划" in sys_msg and "chapters" in sys_msg:
            text = '{"chapters":[{"chapter_no":2,"title":"暗哨","outline":"陆昭截获信使"}]}'
        elif "档案编辑" in sys_msg:
            text = (
                '{"genre":"边塞悬疑","premise":"陆昭追查密信。","writing_rules":"冷冽短句",'
                '"style_sample":"夜风掀开帐帘，灯火一晃。",'
                '"characters":[{"name":"陆昭","role":"主角","current_state":"夜探驿站","always_include":true}],'
                '"lore":[{"category":"location","title":"关外驿站","content":"风雪交加的前哨"}],'
                '"threads":[{"title":"密信来源","kind":"foreshadow","status":"open","description":"是谁泄密"}],'
                '"chapter_summaries":[{"chapter_no":1,"summary":"陆昭夜探驿站","timeline_marker":"雪夜·关外"}]}'
            )
        elif "毒辣" in sys_msg:
            text = '{"overall_verdict":"开场利落","top_3_fixes":["补细节"]}'
        elif "连续性记录员" in sys_msg:
            text = '{"summary":"陆昭夜探驿站","timeline_marker":"雪夜·关外"}'
        else:
            text = "夜风掀开帐帘，灯火一晃。"
        yield {"type": "delta", "text": text}
        yield {
            "type": "done",
            "text": text,
            "thinking": "",
            "usage": {"prompt": 50, "completion": 20},
            "duration_ms": 15,
        }

    def test_connection(self) -> dict[str, Any]:
        return {"ok": True, "model": "MiniMax-M4", "latency_ms": 10, "detail": "ok", "available_models": ["MiniMax-M4"]}


def test_fastapi_zero_llm_and_copilot_endpoints(tmp_path: Path) -> None:
    db_path = str(tmp_path / "api.db")
    app = create_app(db_path=db_path, client_factory=lambda _db: _MockClient())
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health.get("python_exe")
        assert health.get("project_root")
        assert client.get("/api/usage").json()["calls"] == 0
        assert client.post("/api/settings/test").json()["ok"] is True

        # Zero-LLM book init
        init_res = client.post(
            "/api/books/init",
            json={
                "title": "边城雪",
                "characters": [{"name": "陆昭", "role": "主角", "voice": "言简意赅", "always_include": True}],
                "chapters": [{"chapter_no": 1, "title": "关外", "outline": "陆昭夜探驿站"}],
            },
        )
        assert init_res.status_code == 201
        book_id = init_res.json()["book"]["id"]
        ch_id = init_res.json()["chapters"][0]["id"]

        # Brief (zero LLM)
        brief = client.get(f"/api/chapters/{ch_id}/brief?include_craft_guide=true")
        assert brief.status_code == 200
        assert "陆昭夜探驿站" in brief.json()["brief_markdown"]

        # Draft via non-streaming JSON mode and SSE mode
        draft_json = client.post(f"/api/chapters/{ch_id}/draft?stream=false", json={})
        assert draft_json.status_code == 200
        assert "夜风掀开帐帘" in draft_json.json()["chapter"]["content"]

        sse_res = client.post(f"/api/chapters/{ch_id}/draft", json={"mode": "continue"})
        assert sse_res.status_code == 200
        assert "text/event-stream" in sse_res.headers["content-type"]
        assert '"type": "done"' in sse_res.text

        # Patch & export (two occurrences after continue mode)
        p_res = client.post(
            f"/api/chapters/{ch_id}/patch",
            json={"find_text": "帐帘", "replace_text": "门帘", "replace_all": True},
        )
        assert p_res.status_code == 200
        assert "门帘" in p_res.json()["content"]

        # Commit memory directly (zero LLM)
        m_res = client.post(
            f"/api/chapters/{ch_id}/memory/commit",
            json={"mode": "direct", "memory": {"summary": "陆昭夜探驿站", "timeline_marker": "雪夜·关外"}},
        )
        assert m_res.status_code == 200
        assert m_res.json()["applied"]["summary_updated"] is True

        # Search & export
        assert len(client.get(f"/api/books/{book_id}/search?q=门帘").json()["chapters"]) == 1
        assert "边城雪" in client.get(f"/api/books/{book_id}/export?format=md").text

        # SSE streaming on plan / plan-batch / critique / memory extract
        for path, payload in (
            (f"/api/chapters/{ch_id}/plan", {"direction": "加快冲突"}),
            (f"/api/books/{book_id}/plan-batch", {"count": 1}),
            (f"/api/chapters/{ch_id}/critique", {"focus": "看衔接"}),
            (f"/api/chapters/{ch_id}/memory/extract", {}),
        ):
            r_sse = client.post(path, headers={"Accept": "text/event-stream"}, json=payload)
            assert r_sse.status_code == 200
            assert "text/event-stream" in r_sse.headers["content-type"]
            assert '"type": "stage"' in r_sse.text
            assert '"type": "done"' in r_sse.text

        # Not-found & bad-request mapping
        assert client.get("/api/books/missing").status_code == 404
        assert client.post(f"/api/chapters/{ch_id}/patch", json={"find_text": "不存在", "replace_text": "x"}).status_code == 400


def test_cli_zero_llm_workflow(tmp_path: Path) -> None:
    db_path = str(tmp_path / "cli.db")
    spec = tmp_path / "spec.json"
    spec.write_text(
        json.dumps(
            {
                "title": "CLI测试书",
                "characters": [{"name": "周白", "role": "主角", "always_include": True}],
                "chapters": [{"chapter_no": 1, "title": "起风", "outline": "周白接到密电"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    prose = tmp_path / "ch1.txt"
    prose.write_text("周白撕开电报，纸边割破指腹。", encoding="utf-8")
    mem = tmp_path / "mem1.json"
    mem.write_text(
        json.dumps(
            {"summary": "周白收到密电", "character_updates": [{"name": "周白", "current_state": "手指划伤"}]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    def run(*args: str) -> str:
        proc = subprocess.run(
            [sys.executable, "-m", "novelos", "--db", db_path, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return proc.stdout

    book_id = json.loads(run("book", "init", "--file", str(spec)))["book"]["id"]
    brief_md = run("chapter", "brief", "1", "--book-id", book_id, "--raw")
    assert "周白接到密电" in brief_md
    written = json.loads(run("chapter", "write", "1", "--book-id", book_id, "--content-file", str(prose)))
    assert "撕开电报" in written["content"]
    committed = json.loads(run("memory", "commit", "1", "--book-id", book_id, "--file", str(mem)))
    assert committed["applied"]["characters_updated"] == 1
    found = json.loads(run("search", book_id, "电报"))
    assert len(found["chapters"]) == 1
    exported = run("export", book_id, "--format", "md")
    assert "CLI测试书" in exported


def test_mcp_server_zero_llm_roundtrip(tmp_path: Path) -> None:
    db_path = str(tmp_path / "mcp.db")
    init_db(db_path)
    init_resp = handle_rpc_request(db_path, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None and init_resp["result"]["serverInfo"]["name"] == "novelos"
    assert handle_rpc_request(db_path, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    tools_resp = handle_rpc_request(db_path, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tools_resp is not None
    tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert {"init_book", "get_chapter_brief", "save_chapter_content", "commit_chapter_memory", "search_book"} <= tool_names

    # Call init_book -> get_chapter_brief -> save_chapter_content -> commit_chapter_memory -> search_book
    def call(cid: int, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        resp = handle_rpc_request(
            db_path,
            {"jsonrpc": "2.0", "id": cid, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        )
        assert resp is not None and resp["result"]["isError"] is False
        return resp["result"]

    r_init = json.loads(
        call(
            3,
            "init_book",
            {
                "title": "MCP夜书",
                "characters": [{"name": "陈灯", "role": "主角", "always_include": True}],
                "chapters": [{"chapter_no": 1, "title": "停电", "outline": "电梯骤停"}],
            },
        )["content"][0]["text"]
    )
    bid = r_init["book"]["id"]
    brief = call(4, "get_chapter_brief", {"chapter_ref": "1", "book_id": bid})["content"][0]["text"]
    assert "电梯骤停" in brief and "写作手艺提示" in brief
    call(5, "save_chapter_content", {"chapter_ref": "1", "book_id": bid, "content": "电梯灯灭，铜镜反光。"})
    mem = json.loads(
        call(
            6,
            "commit_chapter_memory",
            {"chapter_ref": "1", "book_id": bid, "memory": {"summary": "陈灯困于电梯", "timeline_marker": "深夜·大厦"}},
        )["content"][0]["text"]
    )
    assert mem["applied"]["summary_updated"] is True
    found = json.loads(call(7, "search_book", {"book_id": bid, "query": "铜镜"})["content"][0]["text"])
    assert len(found["chapters"]) == 1

    # Trend Studio + craft + longform + workspace power tools (zero-LLM, 32 tools total)
    assert len(tools_resp["result"]["tools"]) == 32
    assert {
        "list_trends",
        "upsert_trend",
        "delete_trend",
        "get_chapter",
        "analyze_chapter_craft",
        "analyze_book_craft",
        "save_chapter_critique",
        "upsert_volume",
        "reorder_chapters",
        "import_manuscript",
        "list_chapter_critiques",
        "find_in_book",
        "replace_in_book",
        "get_writing_stats",
        "create_backup",
    } <= tool_names
    sc_mcp = json.loads(
        call(
            24,
            "save_chapter_critique",
            {
                "chapter_ref": "1",
                "book_id": bid,
                "focus": "开篇钩子",
                "critique": {"overall_verdict": "开篇利落", "top_3_fixes": ["收紧环境描写"]},
            },
        )["content"][0]["text"]
    )
    assert sc_mcp["id"].startswith("crt_")
    ab_mcp = json.loads(call(25, "analyze_book_craft", {"book_id": bid})["content"][0]["text"])
    assert ab_mcp["prose_chapter_count"] == 1
    assert ab_mcp["critiqued_chapter_count"] == 1
    fb = json.loads(call(20, "find_in_book", {"book_id": bid, "query": "铜镜"})["content"][0]["text"])
    assert fb["total_matches"] == 1
    rb = json.loads(
        call(21, "replace_in_book", {"book_id": bid, "find_text": "铜镜", "replace_text": "古镜"})["content"][0]["text"]
    )
    assert rb["total_replacements"] == 1
    st = json.loads(call(22, "get_writing_stats", {"book_id": bid, "days": 14})["content"][0]["text"])
    assert st["days"] == 14
    bk = json.loads(call(23, "create_backup", {"tag": "mcp"})["content"][0]["text"])
    assert bk["filename"].endswith(".db")
    imp_mcp = json.loads(
        call(
            13,
            "import_manuscript",
            {"text": "# MCP导入书\n第一卷 起风\n第一章 敲门\n门外有人。"},
        )["content"][0]["text"]
    )
    assert imp_mcp["imported_chapters"] == 1
    imp_bid = imp_mcp["book"]["id"]
    vol_mcp = json.loads(
        call(14, "upsert_volume", {"book_id": imp_bid, "volume_no": 1, "title": "起风卷", "goal": "试炼"})["content"][0]["text"]
    )
    assert vol_mcp["title"] == "起风卷"
    ch_imp_id = imp_mcp["chapters"][0]["id"]
    reo_mcp = json.loads(
        call(15, "reorder_chapters", {"book_id": imp_bid, "chapter_ids": [ch_imp_id]})["content"][0]["text"]
    )
    assert len(reo_mcp["chapters"]) == 1
    crits_mcp = json.loads(
        call(16, "list_chapter_critiques", {"chapter_ref": "1", "book_id": imp_bid})["content"][0]["text"]
    )
    assert crits_mcp["critiques"] == []
    ch_full = json.loads(call(11, "get_chapter", {"chapter_ref": "1", "book_id": bid})["content"][0]["text"])
    assert ch_full["content"] == "电梯灯灭，古镜反光。"
    assert ch_full["timeline_marker"] == "深夜·大厦"
    craft_mcp = json.loads(
        call(12, "analyze_chapter_craft", {"chapter_ref": "1", "book_id": bid})["content"][0]["text"]
    )
    assert craft_mcp["status"] == "ok"
    assert "craft_score" in craft_mcp
    tr = json.loads(
        call(
            8,
            "upsert_trend",
            {"platform": "番茄男频", "category": "脑洞", "title": "Agent调研爆款×规则怪谈", "heat_score": 97},
        )["content"][0]["text"]
    )
    assert tr["source"] == "agent"
    listed = json.loads(call(9, "list_trends", {"source": "agent"})["content"][0]["text"])
    assert len(listed["trends"]) == 1
    call(10, "delete_trend", {"trend_id": tr["id"]})


def test_trend_studio_api_mashup_refresh_and_cli(tmp_path: Path) -> None:
    import httpx

    from novelos.writer import refresh_live_trends

    class _TrendMockClient(LLMClient):
        def __init__(self) -> None:
            super().__init__(api_key="mock", model="MiniMax-M4")
            self.seen_prompts: list[str] = []

        def chat_json(self, messages, *, temperature=0.35, max_tokens=16384, reasoning_effort=None):
            sys_msg = messages[0]["content"]
            self.seen_prompts.append(messages[-1]["content"])
            if "衍生组合玩法" in sys_msg:
                payload = {
                    "derivatives": [
                        {
                            "platform": "番茄男频",
                            "category": "词条高武",
                            "golden_finger": "拆解合成负面词条",
                            "genre": "都市高武 · 废校逆袭",
                            "title": "拆解合成负面词条 + 都市高武 · 废校逆袭",
                            "tags": "词条,高武,反差",
                            "twist_mechanic": "主角只能拆解别人废弃的负面词条并拼装。",
                            "hook_formula": "第1章捡回废材诅咒词条，第3章反杀世家天才。",
                            "pitfalls": "勿堆面板数值。",
                            "sample_idea": "武校清洁工靠回收废词条拼出禁忌神技。",
                        },
                        {
                            "platform": "起点男频",
                            "category": "词条仙侠",
                            "title": "词条典当行×修仙经营",
                            "tags": "词条,修仙,经营",
                            "twist_mechanic": "天骄拿气运词条抵押换破境丹。",
                            "hook_formula": "用契约规则收割各大宗门天才的词条。",
                            "pitfalls": "契约规则须自洽。",
                            "sample_idea": "破产散修开典当行，收满正道气运词条。",
                        },
                        {
                            "platform": "番茄男频",
                            "category": "词条诡异",
                            "title": "词条错字×规则怪谈",
                            "tags": "词条,规则怪谈,脑洞",
                            "twist_mechanic": "每天只能篡改规则词条里的一个偏旁。",
                            "hook_formula": "一字之差让绝死规则变成生路。",
                            "pitfalls": "保持逻辑严谨。",
                            "sample_idea": "古籍修复师靠修改诡异词条偏旁逆转副本。",
                        },
                    ]
                }
            elif "恰好 3 个差异化" in sys_msg:
                payload = {
                    "pitches": [
                        {
                            "title": "子夜戏楼改规人",
                            "genre": "规则怪谈",
                            "target_platform": "番茄男频",
                            "one_line_hook": "唱错一句戏词就会被规则抹杀。",
                            "golden_three_chapters": "第1章破假戏词，第2章反控后台，第3章引出戏班阴谋。",
                            "differentiation": "用改写戏词取代被动逃生。",
                            "style_hint": "冷冽紧凑",
                            "brainstorm_idea": "主角继承废弃戏院，靠改写折子戏反向猎杀规则怪谈。",
                        },
                        {
                            "title": "阴司审计员",
                            "genre": "反套路脑洞",
                            "target_platform": "番茄男频",
                            "one_line_hook": "合规总监去地府查假账。",
                            "golden_three_chapters": "第1章查出加班费虚报，第2章扣无常奖金，第3章牵出轮回黑市。",
                            "differentiation": "体制审计思维整顿诡异。",
                            "style_hint": "冷幽默利落",
                            "brainstorm_idea": "前合规总监死后当实习判官，用审计掀翻轮回黑市。",
                        },
                        {
                            "title": "影缝铺",
                            "genre": "都市高武",
                            "target_platform": "番茄男频",
                            "one_line_hook": "修鞋学徒能缝合敌人的影子。",
                            "golden_three_chapters": "第1章影子替死，第2章反噬恶少，第3章特勤局敲门。",
                            "differentiation": "冷门手艺融合都市高武。",
                            "style_hint": "画面感强",
                            "brainstorm_idea": "修鞋学徒觉醒缝影异能，在灵能都市反制高武世家。",
                        },
                    ]
                }
            else:
                payload = {
                    "trends": [
                        {
                            "platform": "起点男频",
                            "category": "爆梗修仙",
                            "title": "AI漫剧爆发×轻喜剧修仙",
                            "tags": "AI漫剧,爆梗修仙,十二天王",
                            "heat_score": 94,
                            "hook_formula": "强视觉开场+反套路人设。",
                            "pitfalls": "勿无脑堆梗。",
                            "sample_idea": "修真界债主用分期贷收编天骄。",
                            "source_url": "https://example.com/news1",
                            "published_at": "2026-12-24",
                        }
                    ]
                }
            return payload, {
                "usage": {"prompt": 300, "completion": 240, "reasoning": 60, "total": 540},
                "duration_ms": 2000,
                "metrics": {
                    "model": "MiniMax-M4",
                    "duration_ms": 2000,
                    "ttft_ms": 800,
                    "tokens_per_sec": 120.0,
                    "gen_tokens_per_sec": 150.0,
                    "prompt_tokens": 300,
                    "completion_tokens": 240,
                    "reasoning_tokens": 60,
                    "total_tokens": 540,
                },
            }

    rss_xml = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>阅文公布2026十二天王名单</title>
        <description>爆梗修仙与AI漫剧成年度热点。</description>
        <link>https://example.com/news1</link>
        <pubDate>Thu, 24 Dec 2026 07:23:00 GMT</pubDate>
      </item>
    </channel></rss>"""

    transport = httpx.MockTransport(lambda _req: httpx.Response(200, text=rss_xml))
    db_path = str(tmp_path / "trends_api.db")
    init_db(db_path)
    from novelos.db import get_conn, update_search_settings

    conn = get_conn(db_path)
    try:
        update_search_settings(conn, {"provider": "bing_rss", "base_url": "https://www.bing.com/news/search"})
    finally:
        conn.close()

    with httpx.Client(transport=transport) as http_client:
        res_raw = refresh_live_trends(db_path, platforms=["起点男频"], synthesize=False, http_client=http_client)
        assert res_raw["mode"] == "rss_only"
        assert res_raw["fetched_count"] == 1
        assert len(res_raw["saved"]) == 1

        res_ai = refresh_live_trends(
            db_path,
            platforms=["起点男频"],
            synthesize=True,
            client=_TrendMockClient(),
            http_client=http_client,
        )
        assert res_ai["mode"] == "rss_ai"
        assert res_ai["metrics"]["tokens_per_sec"] == 120.0

    mock_client = _TrendMockClient()
    app = create_app(db_path=db_path, client_factory=lambda _db: mock_client)
    with TestClient(app) as client:
        all_trends = client.get("/api/trends").json()
        assert len(all_trends) >= 11

        created = client.post(
            "/api/trends",
            json={"platform": "番茄男频", "category": "测试", "title": "手动灵感×高智商", "heat_score": 88},
        )
        assert created.status_code == 201
        tid = created.json()["id"]
        patched = client.patch(f"/api/trends/{tid}", json={"pinned": True})
        assert patched.status_code == 200 and patched.json()["pinned"] == 1

        mash = client.post(
            "/api/trends/mashup",
            json={"platform": "番茄男频", "selected_ids": [tid], "tags": ["反套路"], "user_idea": ""},
        )
        assert mash.status_code == 200
        assert len(mash.json()["pitches"]) == 3
        assert mash.json()["metrics"]["tokens_per_sec"] == 120.0

        mash_next = client.post(
            "/api/trends/mashup",
            json={
                "platform": "番茄男频",
                "selected_ids": [tid],
                "tags": ["反套路"],
                "user_idea": "",
                "exclude_titles": ["旧方案A"],
            },
        )
        assert mash_next.status_code == 200
        assert "旧方案A" in mock_client.seen_prompts[-1]

        with httpx.Client(transport=transport) as http_client:
            res_next = refresh_live_trends(
                db_path,
                platforms=["起点男频"],
                synthesize=True,
                batch_index=1,
                exclude_titles=["旧题材A"],
                client=mock_client,
                http_client=http_client,
            )
            assert res_next["batch_index"] == 1
            assert "旧题材A" in mock_client.seen_prompts[-1]

            res_custom = refresh_live_trends(
                db_path,
                custom_query="词条",
                synthesize=True,
                client=mock_client,
                http_client=http_client,
            )
            assert res_custom["custom_query"] == "词条"
            assert "词条" in mock_client.seen_prompts[-1]

        exp = client.post(
            "/api/trends/expand",
            json={
                "seed_keyword": "词条",
                "use_web_search": False,
                "exclude_titles": ["旧词条玩法"],
            },
        )
        assert exp.status_code == 200
        assert len(exp.json()["derivatives"]) == 3
        assert exp.json()["metrics"]["tokens_per_sec"] == 120.0
        assert "词条" in mock_client.seen_prompts[-1]
        assert "旧词条玩法" in mock_client.seen_prompts[-1]

        exp_gf = client.post(
            "/api/trends/expand",
            json={
                "expand_mode": "keep_gf",
                "seed_golden_finger": "提取合成词条",
                "seed_genre": "都市高武",
                "use_web_search": False,
            },
        )
        assert exp_gf.status_code == 200
        assert exp_gf.json()["expand_mode"] == "keep_gf"
        assert "锁定金手指" in mock_client.seen_prompts[-1]
        assert "提取合成词条" in mock_client.seen_prompts[-1]

        # SSE streaming on expand & refresh via Accept header
        exp_sse = client.post(
            "/api/trends/expand",
            headers={"Accept": "text/event-stream"},
            json={
                "expand_mode": "keep_gf",
                "seed_golden_finger": "提取合成词条",
                "seed_genre": "都市高武",
                "use_web_search": False,
            },
        )
        assert exp_sse.status_code == 200
        assert "text/event-stream" in exp_sse.headers["content-type"]
        assert '"type": "stage"' in exp_sse.text
        assert '"type": "done"' in exp_sse.text

        with httpx.Client(transport=transport) as http_client:
            from novelos.writer import stream_refresh_live_trends

            events = list(
                stream_refresh_live_trends(
                    db_path,
                    platforms=["起点男频"],
                    synthesize=True,
                    client=mock_client,
                    http_client=http_client,
                )
            )
            assert any(e["type"] == "stage" for e in events)
            assert events[-1]["type"] == "done"

        # Clear unpinned live_rss trends via REST
        cleared = client.post("/api/trends/clear", json={"source": "live_rss", "keep_pinned": True})
        assert cleared.status_code == 200
        assert cleared.json()["deleted"] >= 1
        assert client.get("/api/usage").json()["calls"] >= 1

        assert client.delete(f"/api/trends/{tid}").status_code == 200

    cli_up = subprocess.run(
        [
            sys.executable, "-m", "novelos", "--db", db_path, "trend", "upsert",
            "--title", "提取词条 + 历史朝堂",
            "--golden-finger", "提取词条",
            "--genre", "历史朝堂",
            "--platform", "起点男频",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    cli_up_item = json.loads(cli_up.stdout)
    assert cli_up_item["golden_finger"] == "提取词条"
    assert cli_up_item["genre"] == "历史朝堂"

    cli_res = subprocess.run(
        [sys.executable, "-m", "novelos", "--db", db_path, "trend", "list", "--platform", "起点男频"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    cli_items = json.loads(cli_res.stdout)
    assert any(item["platform"] == "起点男频" for item in cli_items)


def test_multi_provider_profiles_and_websearch_adapters(tmp_path: Path) -> None:
    import httpx

    from novelos.websearch import run_web_search
    from novelos.writer import mashup_trend_pitches

    # 1. Verify MiniMax WebSearch payload (`{"q": ...}` -> `organic`)
    seen_minimax: dict[str, Any] = {}

    def mm_handler(req: httpx.Request) -> httpx.Response:
        seen_minimax["body"] = json.loads(req.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "organic": [
                    {
                        "title": "番茄2026爆款规则怪谈",
                        "link": "https://example.com/mm",
                        "snippet": "规则怪谈与都市异能领跑。",
                        "date": "2026/12/24 10:00:00",
                    }
                ],
                "base_resp": {"status_code": 0},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(mm_handler)) as hc:
        mm_hits = run_web_search(
            {"provider": "minimax", "base_url": "https://api.minimax.cn/v1/coding_plan/search", "max_results": 5},
            "sk-mm-test",
            "番茄 2026 爆款",
            client=hc,
        )
    assert seen_minimax["body"] == {"q": "番茄 2026 爆款"}
    assert mm_hits[0]["title"] == "番茄2026爆款规则怪谈"
    assert mm_hits[0]["published_at"] == "2026-12-24"

    # 2. Verify DeepSeek WebSearch payload (`{"query": ..., "type": "text"}` -> `results`)
    seen_ds: dict[str, Any] = {}

    def ds_handler(req: httpx.Request) -> httpx.Response:
        seen_ds["body"] = json.loads(req.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "type": "text",
                "results": [
                    {
                        "title": "起点2026十二天王新风向",
                        "url": "https://example.com/ds",
                        "summary": "爆梗修仙与硬核高武持续强势。",
                    }
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(ds_handler)) as hc:
        ds_hits = run_web_search(
            {"provider": "deepseek", "base_url": "https://api.deepseek.com/v1/tools/search", "max_results": 3},
            "sk-ds-test",
            "起点 十二天王",
            client=hc,
        )
    assert seen_ds["body"]["query"] == "起点 十二天王"
    assert seen_ds["body"]["type"] == "text"
    assert ds_hits[0]["title"] == "起点2026十二天王新风向"

    # 3. Multi-provider profile CRUD + activate + search settings API
    db_path = str(tmp_path / "profiles.db")
    init_db(db_path)

    class _ProfMock(LLMClient):
        def __init__(self) -> None:
            super().__init__(api_key="mock", model="deepseek-chat")

        def test_connection(self) -> dict[str, Any]:
            return {
                "ok": True,
                "model": "deepseek-chat",
                "latency_ms": 20,
                "detail": "ok",
                "available_models": ["deepseek-chat", "deepseek-reasoner"],
            }

        def chat_json(self, messages, *, temperature=0.35, max_tokens=16384, reasoning_effort=None):
            assert "最新联网搜索参考" in messages[1]["content"]
            return {"pitches": [{"title": "联网新书", "genre": "规则怪谈"}]}, {
                "usage": {"prompt": 100, "completion": 50, "reasoning": 0, "total": 150},
                "duration_ms": 500,
                "metrics": {"model": "deepseek-chat", "tokens_per_sec": 100.0},
            }

    app = create_app(db_path=db_path, client_factory=lambda _db: _ProfMock())
    with TestClient(app) as client:
        profs = client.get("/api/llm/profiles").json()
        assert len(profs) == 1 and profs[0]["is_active"] is True

        created = client.post(
            "/api/llm/profiles",
            json={
                "name": "DeepSeek",
                "provider": "openai_compatible",
                "base_url": "https://api.deepseek.com/v1",
                "api_key": "sk-secret-ds",
                "model": "deepseek-chat",
                "reasoning_effort": "medium",
            },
        )
        assert created.status_code == 201
        ds_id = created.json()["id"]
        assert created.json()["api_key"] == "***"

        tested = client.post(f"/api/llm/profiles/{ds_id}/test").json()
        assert tested["ok"] is True
        assert "deepseek-reasoner" in tested["profile"]["models"]

        act = client.post(
            f"/api/llm/profiles/{ds_id}/activate",
            json={"model": "deepseek-reasoner", "reasoning_effort": "high"},
        ).json()
        assert act["is_active"] is True
        assert act["model"] == "deepseek-reasoner"
        assert act["reasoning_effort"] == "high"
        # Syncs back to legacy /api/settings
        assert client.get("/api/settings").json()["model"] == "deepseek-reasoner"

        # Search settings inherit DeepSeek key automatically
        sr = client.put(
            "/api/search/settings",
            json={
                "enabled": True,
                "provider": "deepseek",
                "base_url": "https://api.deepseek.com/v1/tools/search",
                "api_key": "",
            },
        ).json()
        assert sr["provider"] == "deepseek"
        assert sr["key_source"] == "inherited"
        assert sr["api_key"] == "***"

    # 4. mashup_trend_pitches injects live search snippets
    with httpx.Client(transport=httpx.MockTransport(ds_handler)) as hc:
        mres = mashup_trend_pitches(
            db_path,
            platform="起点男频",
            tags=["十二天王"],
            use_web_search=True,
            client=_ProfMock(),
            http_client=hc,
        )
    assert mres["search_provider"] == "deepseek"
    assert len(mres["search_sources"]) == 1

    # 5. Female platform search uses female queries rather than falling back to male queries.
    from urllib.parse import unquote

    from novelos.db import get_conn, update_search_settings
    from novelos.trends import fetch_trends_with_search

    seen_queries: list[str] = []

    def female_handler(req: httpx.Request) -> httpx.Response:
        seen_queries.append(str(req.url))
        xml = """<?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0"><channel><item>
          <title>2026番茄女频爆款现言脑洞趋势</title>
          <description>穿书与大女主爽文领跑女频。</description>
          <link>https://example.com/female</link>
          <pubDate>Thu, 24 Dec 2026 07:23:00 GMT</pubDate>
        </item></channel></rss>"""
        return httpx.Response(200, text=xml)

    conn_f = get_conn(db_path)
    try:
        update_search_settings(conn_f, {"provider": "bing_rss", "base_url": "https://www.bing.com/news/search"})
        with httpx.Client(transport=httpx.MockTransport(female_handler)) as hc:
            res_f = fetch_trends_with_search(conn_f, platforms=["番茄女频"], client=hc)
    finally:
        conn_f.close()
    assert res_f["fetched_count"] == 1
    assert res_f["signals"][0]["platform"] == "番茄女频"
    assert any("女频" in unquote(u) for u in seen_queries)

    # 6. Zero-LLM craft API + CLI `chapter check` + draft mode validation.
    with TestClient(create_app(db_path=db_path)) as client:
        b = client.post("/api/books", json={"title": "体检API书", "target_chapter_words": 500}).json()
        ch = client.post(f"/api/books/{b['id']}/chapters", json={"chapter_no": 1, "title": "试章"}).json()
        client.patch(f"/api/chapters/{ch['id']}", json={"content": "空气仿佛凝固。他心中五味杂陈。"})
        cr = client.get(f"/api/chapters/{ch['id']}/craft")
        assert cr.status_code == 200
        data = cr.json()
        assert data["status"] == "ok"
        assert len(data["cliche_hits"]) == 2
        bad = client.post(f"/api/chapters/{ch['id']}/draft?stream=false", json={"mode": "bogus"})
        assert bad.status_code == 400

    cli_proc = subprocess.run(
        [sys.executable, "-m", "novelos", "--db", db_path, "chapter", "check", "1", "--book-id", b["id"]],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    cli_craft = json.loads(cli_proc.stdout)
    assert cli_craft["status"] == "ok"
    assert len(cli_craft["cliche_hits"]) == 2

    # 7. New REST endpoints: volumes, reorder, insert, critique persistence, import preview/commit, docx, bad JSON
    with TestClient(create_app(db_path=db_path, client_factory=lambda _db: _MockClient())) as client:
        # Invalid JSON body maps cleanly to HTTP 400
        bad_json = client.post("/api/books", content="{not-json", headers={"Content-Type": "application/json"})
        assert bad_json.status_code == 400

        # Import preview + commit
        ms_text = "# 导入API书\n第一卷 初章\n第一章 开端\n雨点打在屋檐。\n\n第二章 转折\n灯光骤灭。"
        prev = client.post("/api/books/import/preview", json={"text": ms_text})
        assert prev.status_code == 200 and prev.json()["chapter_count"] == 2
        imp = client.post("/api/books/import", json={"text": ms_text, "genre": "悬疑"})
        assert imp.status_code == 201
        ibook = imp.json()["book"]["id"]
        ivol = imp.json()["volumes"][0]["id"]
        ichs = imp.json()["chapters"]

        # Summarize volume (mock client)
        vsum = client.post(f"/api/volumes/{ivol}/summarize")
        assert vsum.status_code == 200
        assert vsum.json()["volume"]["summary"]

        # Reorder & insert
        reo = client.post(
            f"/api/books/{ibook}/chapters/reorder",
            json={"chapter_ids": [ichs[1]["id"], ichs[0]["id"]]},
        )
        assert reo.status_code == 200
        assert reo.json()[0]["id"] == ichs[1]["id"]
        ins = client.post(
            f"/api/books/{ibook}/chapters/insert",
            json={"after_chapter_no": 1, "title": "过渡章", "volume_id": ivol},
        )
        assert ins.status_code == 201 and ins.json()["chapter_no"] == 2

        # Critique persistence via API
        crit_post = client.post(f"/api/chapters/{ichs[0]['id']}/critique", json={"focus": "节奏"})
        assert crit_post.status_code == 200
        assert crit_post.json()["critique_record"]["id"]
        crit_list = client.get(f"/api/chapters/{ichs[0]['id']}/critiques")
        assert crit_list.status_code == 200 and len(crit_list.json()) == 1

        # DOCX export
        docx_res = client.get(f"/api/books/{ibook}/export?format=docx")
        assert docx_res.status_code == 200
        assert "wordprocessingml.document" in docx_res.headers["content-type"]
        assert docx_res.content[:2] == b"PK"

        # Workspace power tool endpoints: find, replace, stats, backups, bootstrap-memory
        f_res = client.get(f"/api/books/{ibook}/find?q=雨点")
        assert f_res.status_code == 200 and f_res.json()["total_matches"] == 1
        r_res = client.post(
            f"/api/books/{ibook}/replace",
            json={"find_text": "雨点", "replace_text": "暴雨", "dry_run": False},
        )
        assert r_res.status_code == 200 and r_res.json()["total_replacements"] == 1
        assert r_res.json().get("backup_filename")
        st_book = client.get(f"/api/books/{ibook}/stats?days=14")
        assert st_book.status_code == 200 and st_book.json()["days"] == 14
        audit_res = client.get(f"/api/books/{ibook}/craft-audit")
        assert audit_res.status_code == 200 and audit_res.json()["book_id"] == ibook
        st_glob = client.get("/api/stats?days=30")
        assert st_glob.status_code == 200 and len(st_glob.json()["daily"]) == 30
        bk_post = client.post("/api/backups", json={"tag": "api"})
        assert bk_post.status_code == 200 and bk_post.json()["tag"] == "api"
        bk_list = client.get("/api/backups")
        assert bk_list.status_code == 200 and len(bk_list.json()["backups"]) >= 1

        boot = client.post(f"/api/books/{ibook}/bootstrap-memory", json={"max_chapters": 4})
        assert boot.status_code == 200
        assert boot.json()["applied"]["characters"] >= 1
        boot_sse = client.post(
            f"/api/books/{ibook}/bootstrap-memory",
            headers={"Accept": "text/event-stream"},
            json={"max_chapters": 4},
        )
        assert boot_sse.status_code == 200 and "text/event-stream" in boot_sse.headers["content-type"]
        assert '"type": "done"' in boot_sse.text

    # CLI import / volume / export --format docx / replace / stats / backup
    imp_file = tmp_path / "cli_import.md"
    imp_file.write_text("# CLI导入\n第一章 启程\n风吹过荒原。", encoding="utf-8")
    imp_out = json.loads(
        subprocess.run(
            [sys.executable, "-m", "novelos", "--db", db_path, "book", "import", "--file", str(imp_file)],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
    )
    cbid = imp_out["book"]["id"]
    vol_out = json.loads(
        subprocess.run(
            [sys.executable, "-m", "novelos", "--db", db_path, "volume", "upsert", cbid, "--title", "第一卷"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
    )
    assert vol_out["title"] == "第一卷"
    rep_out = json.loads(
        subprocess.run(
            [
                sys.executable, "-m", "novelos", "--db", db_path,
                "book", "replace", cbid, "--find", "荒原", "--replace", "戈壁",
            ],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
    )
    assert rep_out["total_replacements"] == 1
    stats_out = json.loads(
        subprocess.run(
            [sys.executable, "-m", "novelos", "--db", db_path, "book", "stats", "--book-id", cbid],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
    )
    assert stats_out["chapter_count"] == 1
    audit_out = json.loads(
        subprocess.run(
            [sys.executable, "-m", "novelos", "--db", db_path, "book", "audit", cbid],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
    )
    assert audit_out["prose_chapter_count"] == 1
    bak_c = json.loads(
        subprocess.run(
            [sys.executable, "-m", "novelos", "--db", db_path, "backup", "create", "--tag", "cli"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
    )
    assert bak_c["tag"] == "cli"
    bak_l = json.loads(
        subprocess.run(
            [sys.executable, "-m", "novelos", "--db", db_path, "backup", "list"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
    )
    assert len(bak_l["backups"]) >= 1
    docx_out = tmp_path / "cli_out.docx"
    subprocess.run(
        [sys.executable, "-m", "novelos", "--db", db_path, "export", cbid, "--format", "docx", "--out", str(docx_out)],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    assert docx_out.exists() and docx_out.read_bytes()[:2] == b"PK"
