"""Tests for LLM client (MiniMax-M4 quirks), secret masking, and writer orchestrator."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from novelos.config import SECRET_MASK, mask_settings
from novelos.db import (
    create_chapter,
    get_chapter,
    get_conn,
    init_book_bundle,
    init_db,
    list_chapter_versions,
    save_chapter_content,
)
from novelos.llm import LLMClient, ThinkStreamFilter, clamp_temperature, parse_json_payload, strip_think
from novelos.writer import (
    brainstorm_book,
    critique_chapter,
    plan_chapter,
    stream_critique_chapter,
    stream_draft_chapter,
    stream_extract_chapter_memory,
    stream_plan_chapter,
    stream_plan_chapters_batch,
    stream_rewrite_selection,
)


class _FakeLLM(LLMClient):
    def __init__(self, chunks: list[dict[str, Any]] | None = None, text: str = "") -> None:
        super().__init__(api_key="test-key", model="MiniMax-M4")
        self._chunks = chunks
        self._text = text
        self.seen_messages: list[list[dict[str, str]]] = []

    def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        self.seen_messages.append(messages)
        if self._chunks is not None:
            yield from self._chunks
            return
        yield {"type": "delta", "text": self._text}
        yield {
            "type": "done",
            "text": self._text,
            "thinking": "",
            "usage": {"prompt": 120, "completion": 80, "reasoning": 10, "total": 200},
            "duration_ms": 2000,
            "metrics": {
                "model": "MiniMax-M4",
                "duration_ms": 2000,
                "ttft_ms": 300,
                "tokens_per_sec": 40.0,
                "gen_tokens_per_sec": 41.2,
                "prompt_tokens": 120,
                "completion_tokens": 80,
                "reasoning_tokens": 10,
                "total_tokens": 200,
            },
        }


def test_think_stream_filter_and_helpers() -> None:
    f = ThinkStreamFilter()
    events = []
    # Split <think> and </think> across chunk boundaries.
    for piece in ["<thi", "nk>先想剧情", "</th", "ink>正文第一句。"]:
        events.extend(f.feed(piece))
    events.extend(f.flush())
    thinking = "".join(t for k, t in events if k == "thinking")
    prose = "".join(t for k, t in events if k == "delta")
    assert thinking == "先想剧情"
    assert prose == "正文第一句。"

    assert strip_think("<think>内部草稿</think>\n\n干净正文") == "干净正文"
    assert clamp_temperature(0) == 0.05
    assert clamp_temperature(1.8) == 1.0
    assert clamp_temperature(0.85) == 0.85

    # json_repair fallback handles trailing comma / markdown fence.
    parsed = parse_json_payload('```json\n{"overall_verdict": "还行",}\n```')
    assert parsed["overall_verdict"] == "还行"

    masked = mask_settings({"provider": "openai_compatible", "api_key": "sk-secret-value", "model": "MiniMax-M4"})
    assert masked["api_key"] == SECRET_MASK
    assert masked["has_api_key"] is True

    default_client = LLMClient(api_key="test-key")
    assert default_client.reasoning_effort == "low"
    assert default_client.max_tokens == 16384


def test_writer_brainstorm_draft_continue_rewrite_critique_memory(tmp_path: Path) -> None:
    db_path = str(tmp_path / "writer.db")
    init_db(db_path)

    spec_json = (
        '{"title":"夜航船","genre":"悬疑","premise":"一艘不会靠岸的渡船",'
        '"characters":[{"name":"江白","role":"主角","voice":"冷淡短句","always_include":true}],'
        '"chapters":[{"chapter_no":1,"title":"起雾","outline":"江白登船发现船票印着明日日期"}]}'
    )
    created = brainstorm_book(db_path, "不会靠岸的夜航船", client=_FakeLLM(text=spec_json))
    ch_id = created["chapters"][0]["id"]

    # Stream full draft (with thinking event separated cleanly).
    events = list(
        stream_draft_chapter(
            db_path,
            ch_id,
            client=_FakeLLM(
                chunks=[
                    {"type": "thinking", "text": "安排船票伏笔"},
                    {"type": "delta", "text": "江白捏着船票，"},
                    {"type": "delta", "text": "雾气扑在脸颊上。"},
                    {
                        "type": "done",
                        "text": "江白捏着船票，雾气扑在脸颊上。",
                        "thinking": "安排船票伏笔",
                        "usage": {"prompt": 100, "completion": 50},
                        "duration_ms": 20,
                    },
                ]
            ),
        )
    )
    done = [e for e in events if e["type"] == "done"][-1]
    assert done["chapter"]["content"] == "江白捏着船票，雾气扑在脸颊上。"
    assert created["metrics"]["tokens_per_sec"] == 40.0

    # Continue mode preserves existing prose and creates a snapshot.
    cont_events = list(stream_draft_chapter(db_path, ch_id, mode="continue", client=_FakeLLM(text="铜哨骤然炸响。")))
    cont_done = [e for e in cont_events if e["type"] == "done"][-1]
    assert "江白捏着船票" in cont_done["chapter"]["content"]
    assert "铜哨骤然炸响。" in cont_done["chapter"]["content"]
    conn = get_conn(db_path)
    try:
        assert len(list_chapter_versions(conn, ch_id)) == 1
    finally:
        conn.close()

    # Rewrite does NOT overwrite chapter content in DB and injects character voice + outline.
    rw_client = _FakeLLM(text="湿冷的雾贴着领口钻进来。")
    rw_events = list(
        stream_rewrite_selection(
            db_path,
            ch_id,
            selection="雾气扑在脸颊上。",
            before_context="江白捏着船票，",
            preset="tension",
            client=rw_client,
        )
    )
    assert [e for e in rw_events if e["type"] == "done"][-1]["rewritten_text"] == "湿冷的雾贴着领口钻进来。"
    rw_user_prompt = rw_client.seen_messages[-1][1]["content"]
    assert "冷淡短句" in rw_user_prompt
    assert "江白登船发现船票印着明日日期" in rw_user_prompt
    conn = get_conn(db_path)
    try:
        assert "雾气扑在脸颊上。" in get_chapter(conn, ch_id)["content"]
    finally:
        conn.close()

    # Streaming critique / memory / plan / plan_batch emit stage + done events.
    plan_evs = list(stream_plan_chapter(db_path, ch_id, client=_FakeLLM(text="【时间与地点】船舱\n【章末钩子】雾里响起敲门声")))
    assert any(e["type"] == "stage" for e in plan_evs)
    assert plan_evs[-1]["type"] == "done"

    batch_evs = list(
        stream_plan_chapters_batch(
            db_path,
            created["book"]["id"],
            count=2,
            client=_FakeLLM(
                text='{"chapters":[{"chapter_no":2,"title":"雾中人","outline":"甲板出现脚印"}]}'
            ),
        )
    )
    assert any(e["type"] == "stage" for e in batch_evs)
    assert batch_evs[-1]["type"] == "done"

    crit_evs = list(
        stream_critique_chapter(
            db_path,
            ch_id,
            client=_FakeLLM(text='{"overall_verdict":"开场干脆","top_3_fixes":["加深压迫感"]}'),
        )
    )
    assert any(e["type"] == "stage" for e in crit_evs)
    assert crit_evs[-1]["type"] == "done"
    assert crit_evs[-1]["result"]["critique"]["overall_verdict"] == "开场干脆"

    mem_evs = list(
        stream_extract_chapter_memory(
            db_path,
            ch_id,
            client=_FakeLLM(text='{"summary":"江白登船后响起铜哨","timeline_marker":"午夜·夜航船"}'),
        )
    )
    assert any(e["type"] == "stage" for e in mem_evs)
    assert mem_evs[-1]["type"] == "done"
    mem = mem_evs[-1]["result"]
    conn = get_conn(db_path)
    try:
        from novelos.db import get_book_usage_summary

        us = get_book_usage_summary(conn, created["book"]["id"])
        assert us["calls"] >= 5
        assert us["total_tokens"] > 0
        assert us["avg_tokens_per_sec"] > 0
    finally:
        conn.close()

    assert mem["mode"] == "propose"
    assert mem["proposal"]["status"] == "pending"


def test_critique_preserves_previous_tail_and_outline_under_long_history(tmp_path: Path) -> None:
    db_path = str(tmp_path / "crit_tail.db")
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        book = init_book_bundle(conn, {"title": "长史测试书"})["book"]
        for n in range(1, 15):
            ch = create_chapter(
                conn,
                book["id"],
                {"chapter_no": n, "title": f"第{n}章", "summary": "冗长前情记录" * 300},
            )
            if n == 14:
                save_chapter_content(conn, ch["id"], "上一章神圣结尾锚点句绝不可被审读截断。", source="agent_write")
        ch15 = create_chapter(
            conn,
            book["id"],
            {"chapter_no": 15, "title": "收网", "outline": "本章核心细纲锚点绝不可被审读截断。"},
        )
        save_chapter_content(conn, ch15["id"], "他推开木门，雨水灌满门槛。", source="agent_write")
    finally:
        conn.close()

    fake = _FakeLLM(text='{"overall_verdict":"衔接稳"}')
    res = critique_chapter(db_path, ch15["id"], client=fake)
    assert res["critique"]["overall_verdict"] == "衔接稳"
    prompt = fake.seen_messages[-1][1]["content"]
    assert "上一章神圣结尾锚点句绝不可被审读截断" in prompt
    assert "本章核心细纲锚点绝不可被审读截断" in prompt


def test_revise_mode_and_outline_expand(tmp_path: Path) -> None:
    import pytest

    db_path = str(tmp_path / "revise.db")
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        book = init_book_bundle(conn, {"title": "改稿闭环书", "target_chapter_words": 2600})["book"]
        ch = create_chapter(
            conn,
            book["id"],
            {"chapter_no": 1, "title": "夜锁", "outline": "门落锁后沈青梧仍在门外。"},
        )
    finally:
        conn.close()

    # Empty chapter rejects revise mode.
    with pytest.raises(ValueError, match="正文为空"):
        list(stream_draft_chapter(db_path, ch["id"], mode="revise", client=_FakeLLM("x")))

    # Existing short outline triggers expansion directive in planner.
    plan_mock = _FakeLLM(text="【时间与地点】雨夜巷口\n【开场切入】锁响\n【核心拉扯与节拍】1\n【爽点/转折兑现】2\n【章末钩子】3\n【出场角色与伏笔】4")
    plan_res = plan_chapter(db_path, ch["id"], client=plan_mock)
    assert "已有简略细纲" in plan_mock.seen_messages[-1][1]["content"]
    assert "核心拉扯" in plan_res["chapter"]["outline"]

    # Seed draft then revise with fixes -> snapshots previous draft and logs task='revise'.
    conn = get_conn(db_path)
    try:
        save_chapter_content(conn, ch["id"], "门锁死后，她却从门缝挤了进来。", source="ai_draft")
    finally:
        conn.close()

    rev_mock = _FakeLLM(text="门将合未合时，她侧身抵住门扇跟了进来，锁舌随后咔哒落位。")
    evs = list(
        stream_draft_chapter(
            db_path,
            ch["id"],
            mode="revise",
            instruction="- 修复门已锁死却挤门缝的矛盾",
            client=rev_mock,
        )
    )
    assert evs[-1]["type"] == "done"
    assert "定向改稿" in rev_mock.seen_messages[-1][0]["content"]
    assert "门锁死后，她却从门缝挤了进来。" in rev_mock.seen_messages[-1][1]["content"]
    assert "修复门已锁死却挤门缝的矛盾" in rev_mock.seen_messages[-1][1]["content"]

    conn = get_conn(db_path)
    try:
        versions = list_chapter_versions(conn, ch["id"])
        assert any("门锁死后" in v["content"] for v in versions)
        from novelos.db import get_book_usage_summary

        us = get_book_usage_summary(conn, book["id"])
        assert any(r["task"] == "revise" for r in us["recent"])
    finally:
        conn.close()


def test_init_book_bundle_reuses_same_schema_without_llm(tmp_path: Path) -> None:
    db_path = str(tmp_path / "nollm.db")
    init_db(db_path)
    conn = get_conn(db_path)
    try:
        out = init_book_bundle(conn, {"title": "零模型书"})
        ch = create_chapter(conn, out["book"]["id"], {"chapter_no": 1, "title": "第一章"})
        assert ch["chapter_no"] == 1
    finally:
        conn.close()
