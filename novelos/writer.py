"""Built-in LLM Copilot orchestrator (used ONLY by Web UI / explicit AI endpoints)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from .context import build_chapter_brief
from .db import (
    commit_memory,
    create_chapter,
    get_book,
    get_book_overview,
    get_chapter,
    get_conn,
    get_llm_settings,
    get_trend,
    init_book_bundle,
    list_characters,
    list_lore,
    list_threads,
    list_trends,
    log_usage,
    resolve_search_credentials,
    save_chapter_content,
    update_book,
    update_chapter,
    upsert_character,
    upsert_lore,
    upsert_thread,
    upsert_trend,
)
from .llm import LLMClient, strip_think
from .longform import get_volume, save_chapter_critique, upsert_character_state_snapshot, upsert_volume
from .prompts import (
    BATCH_PLANNER_SYSTEM,
    BOOTSTRAP_MEMORY_SYSTEM,
    BRAINSTORM_SYSTEM,
    CONTINUE_WRITER_ADDON,
    CRITIQUE_SYSTEM,
    MEMORY_EXTRACT_SYSTEM,
    PLANNER_SYSTEM,
    REVISE_WRITER_ADDON,
    REWRITE_PRESETS,
    REWRITE_SYSTEM,
    TREND_EXPAND_SYSTEM,
    TREND_MASHUP_SYSTEM,
    TREND_SYNTHESIS_SYSTEM,
    VOLUME_SUMMARY_SYSTEM,
    WRITER_SYSTEM,
)
from .trends import fetch_trends_with_search, save_raw_rss_signals
from .websearch import SEARCH_PROVIDER_PRESETS, run_web_search


def get_client(db_path: str) -> LLMClient:
    conn = get_conn(db_path)
    try:
        return LLMClient.from_settings(get_llm_settings(conn))
    finally:
        conn.close()


def _record_usage(
    db_path: str,
    book_id: str | None,
    chapter_id: str | None,
    task: str,
    model: str,
    usage: dict[str, Any] | None,
    duration_ms: int,
    metrics: dict[str, Any] | None = None,
) -> None:
    conn = get_conn(db_path)
    try:
        log_usage(conn, book_id, chapter_id, task, model, usage, duration_ms, metrics=metrics)
        conn.commit()
    finally:
        conn.close()


def _drain_stream_result(events: Iterator[dict[str, Any]]) -> dict[str, Any]:
    for ev in events:
        if ev.get("type") == "done":
            return dict(ev.get("result") or {})
    raise RuntimeError("流意外结束，未返回结果")


def _normalize_formula_item(item: dict[str, Any], *, is_pitch: bool = False) -> dict[str, Any]:
    out = dict(item)
    raw_title = str(out.get("title") or "").strip()
    if is_pitch:
        raw_title = raw_title.strip("《》").strip()
    gf = str(out.get("golden_finger") or "").strip()
    genre = str(out.get("genre") or "").strip()
    if (not gf or not genre) and re.search(r"[+＋]", raw_title):
        parts = re.split(r"\s*[+＋]\s*", raw_title, maxsplit=1)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            gf = gf or parts[0].strip()
            genre = genre or parts[1].strip()
    if gf:
        out["golden_finger"] = gf
    if genre:
        out["genre"] = genre
    if is_pitch:
        out["title"] = raw_title or (f"{gf} + {genre}" if gf and genre else gf or genre)
    elif gf and genre:
        out["title"] = f"{gf} + {genre}"
    elif raw_title:
        out["title"] = raw_title
    return out


def stream_brainstorm_book(
    db_path: str,
    idea: str,
    *,
    genre: str = "",
    style_hint: str = "",
    chapter_count: int = 5,
    save: bool = True,
    client: LLMClient | None = None,
) -> Iterator[dict[str, Any]]:
    cleaned_idea = (idea or "").strip()
    if not cleaned_idea:
        raise ValueError("请输入开书灵感")
    n = max(1, min(8, int(chapter_count)))
    llm = client or get_client(db_path)
    user_prompt = (
        f"作者灵感：{cleaned_idea}\n"
        f"偏好题材：{genre or '由你判断最出彩的方向'}\n"
        f"文风偏好：{style_hint or '画面冷冽鲜活、节奏凌厉、零 AI 味'}\n"
        f"请严格规划恰好 {n} 章递进细纲（chapter_no=1..{n}），不要只写 3 章。"
    )
    yield {"type": "stage", "stage": "brainstorming", "message": f"正在构思书本企划与前 {n} 章细纲…"}
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat_json(
        [
            {"role": "system", "content": BRAINSTORM_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.75,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev
    if done_ev is None:
        raise RuntimeError("AI 开书流意外结束")
    data = done_ev["data"]
    if not save:
        yield {
            "type": "done",
            "result": {
                "spec": data,
                "usage": done_ev["usage"],
                "duration_ms": done_ev["duration_ms"],
                "metrics": done_ev.get("metrics"),
            },
        }
        return
    conn = get_conn(db_path)
    try:
        bundle = init_book_bundle(conn, data)
        log_usage(
            conn, bundle["book"]["id"], None, "brainstorm", llm.model,
            done_ev["usage"], done_ev["duration_ms"], metrics=done_ev.get("metrics"),
        )
        conn.commit()
    finally:
        conn.close()
    yield {
        "type": "done",
        "result": {
            **bundle,
            "usage": done_ev["usage"],
            "duration_ms": done_ev["duration_ms"],
            "metrics": done_ev.get("metrics"),
        },
    }


def brainstorm_book(
    db_path: str,
    idea: str,
    *,
    genre: str = "",
    style_hint: str = "",
    chapter_count: int = 5,
    save: bool = True,
    client: LLMClient | None = None,
) -> dict[str, Any]:
    return _drain_stream_result(
        stream_brainstorm_book(
            db_path,
            idea,
            genre=genre,
            style_hint=style_hint,
            chapter_count=chapter_count,
            save=save,
            client=client,
        )
    )


def stream_plan_chapter(
    db_path: str,
    chapter_id: str,
    *,
    direction: str = "",
    client: LLMClient | None = None,
) -> Iterator[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        ch = get_chapter(conn, chapter_id)
        book = get_book(conn, ch["book_id"])
        brief = build_chapter_brief(conn, ch["book_id"], chapter_id, include_current_draft=False)
    finally:
        conn.close()

    llm = client or get_client(db_path)
    goal_words = int(book.get("target_chapter_words") or 2800)
    expand_note = ""
    if (ch.get("outline") or "").strip():
        expand_note = (
            f"\n注意：本章已有简略细纲，请保留其核心冲突与钩子并扩充为饱满的 6 板块场景节拍，"
            f"确保篇幅足够撑起约 {goal_words} 字正文（除非作者方向明确要求重写）。"
        )
    user_prompt = (
        f"{brief['brief_markdown']}\n\n---\n\n"
        f"作者额外方向：{direction.strip() or '沿主线与前情自然升级冲突，设计强爽点与钩子。'}"
        f"{expand_note}\n"
        "请直接输出本章 6 板块细纲。"
    )
    yield {"type": "stage", "stage": "planning", "message": "正在结合前情与上章尾段构思 6 板块细纲…"}
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat(
        [
            {"role": "system", "content": PLANNER_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.65,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev
    if done_ev is None:
        raise RuntimeError("单章细纲流意外结束")
    outline = strip_think(done_ev["text"])
    conn = get_conn(db_path)
    try:
        updated = update_chapter(conn, chapter_id, {"outline": outline})
        log_usage(
            conn, ch["book_id"], chapter_id, "plan", llm.model,
            done_ev["usage"], done_ev["duration_ms"], metrics=done_ev.get("metrics"),
        )
        conn.commit()
    finally:
        conn.close()
    yield {
        "type": "done",
        "result": {
            "chapter": updated,
            "usage": done_ev["usage"],
            "duration_ms": done_ev["duration_ms"],
            "metrics": done_ev.get("metrics"),
        },
    }


def plan_chapter(
    db_path: str,
    chapter_id: str,
    *,
    direction: str = "",
    client: LLMClient | None = None,
) -> dict[str, Any]:
    return _drain_stream_result(
        stream_plan_chapter(db_path, chapter_id, direction=direction, client=client)
    )


def stream_plan_chapters_batch(
    db_path: str,
    book_id: str,
    *,
    count: int = 5,
    direction: str = "",
    client: LLMClient | None = None,
) -> Iterator[dict[str, Any]]:
    n = max(1, min(15, int(count)))
    conn = get_conn(db_path)
    try:
        book = get_book(conn, book_id)
        chars = list_characters(conn, book_id)
        threads = [t for t in list_threads(conn, book_id) if t["status"] in ("open", "escalated")]
        existing = conn.execute(
            "SELECT chapter_no, title, summary, outline FROM chapters WHERE book_id = ? ORDER BY chapter_no ASC",
            (book_id,),
        ).fetchall()
        start_no = int(existing[-1]["chapter_no"]) + 1 if existing else 1
    finally:
        conn.close()

    existing_txt = "\n".join(
        f"- 第{r['chapter_no']}章《{r['title']}》：{(r['summary'] or r['outline'] or '')[:160]}"
        for r in existing[-8:]
    ) or "（尚无章节）"
    char_txt = "\n".join(f"- {c['name']}（{c['role']}）：{c['current_state'] or c['profile'][:80]}" for c in chars[:8])
    thread_txt = "\n".join(f"- [{t['kind']}] {t['title']}：{t['description'][:100]}" for t in threads[:10])
    prompt = (
        f"书名：《{book['title']}》\n题材：{book['genre']}\n核心卖点：{book['premise']}\n"
        f"写作铁律：{book['writing_rules']}\n\n"
        f"核心角色：\n{char_txt}\n\n未完伏笔：\n{thread_txt}\n\n"
        f"已有章节：\n{existing_txt}\n\n"
        f"请从第 {start_no} 章开始，连续规划接下来的 {n} 章（chapter_no={start_no}..{start_no + n - 1}）。\n"
        f"作者方向：{direction.strip() or '保持节奏递增、伏笔推进与爽点兑现。'}"
    )
    yield {
        "type": "stage",
        "stage": "planning_batch",
        "message": f"正在连续规划第 {start_no}–{start_no + n - 1} 章递进细纲…",
    }
    llm = client or get_client(db_path)
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat_json(
        [
            {"role": "system", "content": BATCH_PLANNER_SYSTEM},
            {"role": "user", "content": prompt},
        ],
        temperature=0.7,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev
    if done_ev is None:
        raise RuntimeError("批量规划流意外结束")
    data = done_ev["data"]
    created: list[dict[str, Any]] = []
    conn = get_conn(db_path)
    try:
        for idx, item in enumerate(data.get("chapters") or []):
            if not isinstance(item, dict):
                continue
            ch_no = int(item.get("chapter_no") or (start_no + idx))
            exists = conn.execute(
                "SELECT id FROM chapters WHERE book_id = ? AND chapter_no = ?",
                (book_id, ch_no),
            ).fetchone()
            if exists:
                updated = update_chapter(
                    conn,
                    exists["id"],
                    {
                        "title": item.get("title"),
                        "timeline_marker": item.get("timeline_marker"),
                        "outline": item.get("outline"),
                    },
                )
                created.append(updated)
            else:
                created.append(create_chapter(conn, book_id, {**item, "chapter_no": ch_no}))
        log_usage(
            conn, book_id, None, "plan_batch", llm.model,
            done_ev["usage"], done_ev["duration_ms"], metrics=done_ev.get("metrics"),
        )
        conn.commit()
    finally:
        conn.close()
    yield {
        "type": "done",
        "result": {
            "chapters": created,
            "usage": done_ev["usage"],
            "duration_ms": done_ev["duration_ms"],
            "metrics": done_ev.get("metrics"),
        },
    }


def plan_chapters_batch(
    db_path: str,
    book_id: str,
    *,
    count: int = 5,
    direction: str = "",
    client: LLMClient | None = None,
) -> dict[str, Any]:
    return _drain_stream_result(
        stream_plan_chapters_batch(db_path, book_id, count=count, direction=direction, client=client)
    )


def stream_draft_chapter(
    db_path: str,
    chapter_id: str,
    *,
    instruction: str = "",
    mode: str = "full",
    target_words: int | None = None,
    client: LLMClient | None = None,
) -> Iterator[dict[str, Any]]:
    if mode not in ("full", "continue", "revise"):
        raise ValueError(f"Unsupported draft mode: {mode}")
    is_continue = mode == "continue"
    is_revise = mode == "revise"
    conn = get_conn(db_path)
    try:
        ch = get_chapter(conn, chapter_id)
        if is_revise and not (ch.get("content") or "").strip():
            raise ValueError("当前章节正文为空，无法定向改稿")
        book = get_book(conn, ch["book_id"])
        brief = build_chapter_brief(
            conn,
            ch["book_id"],
            chapter_id,
            include_current_draft=(is_continue or is_revise),
        )
    finally:
        conn.close()

    goal_words = int(target_words or book.get("target_chapter_words") or 2800)
    if is_continue:
        system_prompt = WRITER_SYSTEM + "\n\n" + CONTINUE_WRITER_ADDON
        task_line = f"请无缝续写当前草稿的下文，建议再写约 {goal_words} 字，直达本章钩子收尾。"
        extra = f"\n\n作者本轮特别要求：{instruction.strip()}" if (instruction or "").strip() else ""
    elif is_revise:
        system_prompt = WRITER_SYSTEM + "\n\n" + REVISE_WRITER_ADDON
        task_line = (
            f"请严格按照下方修改意见对「当前已写草稿」进行保底定向精修，目标完整正文约 {goal_words} 字，"
            "修补全部指定问题并保持优秀段落原汁原味。"
        )
        extra = (
            f"\n\n【修改意见（请逐条落实）】\n{instruction.strip()}"
            if (instruction or "").strip()
            else "\n\n【修改意见】全面去 AI 味、修补物理空间/逻辑细节、恢复自然段落呼吸感并强化结尾钩子。"
        )
    else:
        system_prompt = WRITER_SYSTEM
        min_w = int(goal_words * 0.88)
        max_w = int(goal_words * 1.15)
        task_line = (
            f"请写出本章完整正文，目标约 {goal_words} 字"
            f"（建议落在 {min_w}–{max_w} 字之间，把每个节拍演透，不要提前草草收尾，重在节奏与画面，绝不注水）。"
        )
        extra = f"\n\n作者本轮特别要求：{instruction.strip()}" if (instruction or "").strip() else ""
    user_prompt = f"{brief['brief_markdown']}\n\n---\n\n{task_line}{extra}"

    llm = client or get_client(db_path)
    max_tok = max(llm.max_tokens, 16384)
    yield {"type": "meta", "brief_stats": brief["stats"], "model": llm.model}

    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        max_tokens=max_tok,
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev

    if done_ev is None:
        return
    generated = strip_think(done_ev["text"])
    existing = (ch.get("content") or "").rstrip()
    final_content = f"{existing}\n\n{generated}".strip() if (is_continue and existing) else generated

    if is_revise:
        save_source, save_note, usage_task = "ai_revise", "AI 定向精修", "revise"
    elif is_continue:
        save_source, save_note, usage_task = "ai_draft", "AI 续写", "continue"
    else:
        save_source, save_note, usage_task = "ai_draft", "AI 起草", "draft"

    conn = get_conn(db_path)
    try:
        updated = save_chapter_content(
            conn,
            chapter_id,
            final_content,
            source=save_source,
            note=save_note,
            snapshot_previous=True,
        )
        log_usage(
            conn,
            ch["book_id"],
            chapter_id,
            usage_task,
            llm.model,
            done_ev["usage"],
            done_ev["duration_ms"],
            metrics=done_ev.get("metrics"),
        )
        conn.commit()
    finally:
        conn.close()

    yield {
        "type": "done",
        "chapter": updated,
        "text": generated,
        "thinking": done_ev.get("thinking") or "",
        "usage": done_ev["usage"],
        "duration_ms": done_ev["duration_ms"],
        "metrics": done_ev.get("metrics"),
    }


def stream_rewrite_selection(
    db_path: str,
    chapter_id: str,
    *,
    selection: str,
    before_context: str = "",
    after_context: str = "",
    preset: str = "custom",
    instruction: str = "",
    client: LLMClient | None = None,
) -> Iterator[dict[str, Any]]:
    sel = (selection or "").strip()
    if not sel:
        raise ValueError("待改写片段不能为空")
    conn = get_conn(db_path)
    try:
        ch = get_chapter(conn, chapter_id)
        book = get_book(conn, ch["book_id"])
        characters = list_characters(conn, ch["book_id"])
    finally:
        conn.close()

    directive = REWRITE_PRESETS.get(preset, REWRITE_PRESETS["custom"])
    if (instruction or "").strip():
        directive = f"{directive}\n作者补充要求：{instruction.strip()}"
    style_hint = f"\n\n本书文风参考：\n{book['style_sample'][:500]}" if (book.get("style_sample") or "").strip() else ""
    rules_hint = f"\n\n本书铁律：\n{book['writing_rules'][:500]}" if (book.get("writing_rules") or "").strip() else ""

    match_blob = f"{before_context[-300:]}\n{sel}\n{after_context[:300]}"
    picked_chars = [c for c in characters if (c.get("name") or "").strip() and c["name"] in match_blob]
    if len(picked_chars) < 2:
        existing_ids = {c["id"] for c in picked_chars}
        for c in characters:
            if c.get("always_include") and c["id"] not in existing_ids:
                picked_chars.append(c)
                existing_ids.add(c["id"])
    char_lines = []
    for c in picked_chars[:5]:
        voice = str(c.get("voice") or "").strip()
        state = str(c.get("current_state") or "").strip()
        if voice or state:
            char_lines.append(
                f"- {c['name']}（{c.get('role') or '配角'}）："
                f"语气={voice or '自然贴合人设'}｜现状={state or '按前文承接'}"
            )
    char_hint = "\n\n【出场角色语气与当前状态】\n" + "\n".join(char_lines) if char_lines else ""
    outline_text = str(ch.get("outline") or "").strip()
    outline_hint = f"\n\n【本章细纲锚点】\n{outline_text[:400]}" if outline_text else ""

    user_prompt = (
        f"改写目标：\n{directive}{rules_hint}{style_hint}{char_hint}{outline_hint}\n\n"
        f"【前文参考（勿输出）】\n{before_context[-500:]}\n\n"
        f"【待改片段（只输出这段的新版本）】\n{sel}\n\n"
        f"【后文参考（勿输出）】\n{after_context[:500]}"
    )

    llm = client or get_client(db_path)
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat(
        [
            {"role": "system", "content": REWRITE_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.75,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev

    if done_ev is None:
        return
    rewritten = strip_think(done_ev["text"])
    _record_usage(
        db_path, ch["book_id"], chapter_id, f"rewrite:{preset}", llm.model,
        done_ev["usage"], done_ev["duration_ms"], metrics=done_ev.get("metrics"),
    )
    yield {
        "type": "done",
        "rewritten_text": rewritten,
        "thinking": done_ev.get("thinking") or "",
        "usage": done_ev["usage"],
        "duration_ms": done_ev["duration_ms"],
        "metrics": done_ev.get("metrics"),
    }


def stream_critique_chapter(
    db_path: str,
    chapter_id: str,
    *,
    focus: str = "",
    client: LLMClient | None = None,
) -> Iterator[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        ch = get_chapter(conn, chapter_id)
        if not (ch.get("content") or "").strip():
            raise ValueError("本章正文为空，无法审读")
        brief = build_chapter_brief(
            conn,
            ch["book_id"],
            chapter_id,
            include_current_draft=False,
            max_chars=10000,
        )
    finally:
        conn.close()

    yield {"type": "stage", "stage": "critiquing", "message": "主编正在通读正文并核对人设、上章衔接与细纲…"}
    llm = client or get_client(db_path)
    user_prompt = (
        f"【背景与设定参考（用于核对人设/时间线/上章衔接/细纲）】\n{brief['brief_markdown']}\n\n"
        f"---\n\n【待审读正文：第{ch['chapter_no']}章《{ch['title']}》】\n{ch['content']}\n\n"
        f"作者重点关注：{focus.strip() or '全面毒舌审读：开场钩子、AI味、对白活感、节奏爽点、连续性与章末钩子。'}"
    )
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat_json(
        [
            {"role": "system", "content": CRITIQUE_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.35,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev
    if done_ev is None:
        raise RuntimeError("毒舌审读流意外结束")
    data = done_ev["data"]
    conn = get_conn(db_path)
    try:
        critique_record = save_chapter_critique(
            conn, ch["book_id"], chapter_id, focus.strip(), data, llm.model, commit=False
        )
        log_usage(
            conn, ch["book_id"], chapter_id, "critique", llm.model,
            done_ev["usage"], done_ev["duration_ms"], metrics=done_ev.get("metrics"),
        )
        conn.commit()
    finally:
        conn.close()
    yield {
        "type": "done",
        "result": {
            "critique": data,
            "critique_record": critique_record,
            "usage": done_ev["usage"],
            "duration_ms": done_ev["duration_ms"],
            "metrics": done_ev.get("metrics"),
        },
    }


def critique_chapter(
    db_path: str,
    chapter_id: str,
    *,
    focus: str = "",
    client: LLMClient | None = None,
) -> dict[str, Any]:
    return _drain_stream_result(
        stream_critique_chapter(db_path, chapter_id, focus=focus, client=client)
    )


def stream_extract_chapter_memory(
    db_path: str,
    chapter_id: str,
    *,
    client: LLMClient | None = None,
) -> Iterator[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        ch = get_chapter(conn, chapter_id)
        if not (ch.get("content") or "").strip():
            raise ValueError("本章正文为空，无法提炼记忆")
        chars = list_characters(conn, ch["book_id"])
        threads = list_threads(conn, ch["book_id"])
        lore = list_lore(conn, ch["book_id"])
    finally:
        conn.close()

    char_lines = "\n".join(f"- {c['name']}（当前状态：{c['current_state'] or '无'}）" for c in chars) or "（无）"
    thread_lines = "\n".join(f"- [{t['status']}] {t['title']}：{t['description'][:80]}" for t in threads) or "（无）"
    lore_lines = "\n".join(f"- [{item['category']}] {item['title']}" for item in lore[:20]) or "（无）"
    user_prompt = (
        f"已有角色清单：\n{char_lines}\n\n"
        f"已有伏笔/主线清单：\n{thread_lines}\n\n"
        f"已有世界观设定：\n{lore_lines}\n\n"
        f"---\n\n【第{ch['chapter_no']}章《{ch['title']}》正文】\n{ch['content']}"
    )
    yield {"type": "stage", "stage": "extracting", "message": "正在通读正文提炼角色变化、伏笔与时间锚点…"}
    llm = client or get_client(db_path)
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat_json(
        [
            {"role": "system", "content": MEMORY_EXTRACT_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.2,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev
    if done_ev is None:
        raise RuntimeError("提炼记忆流意外结束")
    data = done_ev["data"]
    conn = get_conn(db_path)
    try:
        result = commit_memory(conn, chapter_id, data, mode="propose")
        log_usage(
            conn, ch["book_id"], chapter_id, "memory_extract", llm.model,
            done_ev["usage"], done_ev["duration_ms"], metrics=done_ev.get("metrics"),
        )
        conn.commit()
    finally:
        conn.close()
    yield {
        "type": "done",
        "result": {
            **result,
            "usage": done_ev["usage"],
            "duration_ms": done_ev["duration_ms"],
            "metrics": done_ev.get("metrics"),
        },
    }


def extract_chapter_memory(
    db_path: str,
    chapter_id: str,
    *,
    client: LLMClient | None = None,
) -> dict[str, Any]:
    return _drain_stream_result(
        stream_extract_chapter_memory(db_path, chapter_id, client=client)
    )


def stream_mashup_trend_pitches(
    db_path: str,
    *,
    platform: str = "番茄男频",
    selected_ids: list[str] | None = None,
    tags: list[str] | None = None,
    user_idea: str = "",
    use_web_search: bool = False,
    exclude_titles: list[str] | None = None,
    client: LLMClient | None = None,
    http_client: Any | None = None,
) -> Iterator[dict[str, Any]]:
    picked_lines: list[str] = []
    picked_titles: list[str] = []
    conn = get_conn(db_path)
    try:
        for tid in (selected_ids or [])[:5]:
            try:
                t = get_trend(conn, str(tid))
            except KeyError:
                continue
            picked_titles.append(t["title"])
            gf_part = f"金手指：{t['golden_finger']}｜" if t.get("golden_finger") else ""
            gn_part = f"题材：{t['genre']}｜" if t.get("genre") else ""
            picked_lines.append(
                f"- [{t['platform']}/{t['category']}] {t['title']}（{gf_part}{gn_part}标签：{t['tags']}）"
                + (f"｜公式：{t['hook_formula'][:90]}" if t.get("hook_formula") else "")
            )
        search_settings, search_key, _ks = resolve_search_credentials(conn)
    finally:
        conn.close()

    cleaned_tags = [str(x).strip() for x in (tags or []) if str(x).strip()]
    cleaned_idea = (user_idea or "").strip()
    cleaned_excludes = [str(x).strip() for x in (exclude_titles or []) if str(x).strip()][:20]
    if not picked_lines and not cleaned_tags and not cleaned_idea:
        raise ValueError("请至少选择一个爆款赛道、标签，或输入一句你的灵感")

    search_sources: list[dict[str, Any]] = []
    search_provider_used = ""
    search_note = ""
    if use_web_search and search_settings.get("enabled"):
        yield {"type": "stage", "stage": "searching", "message": "正在联网检索最新风向…"}
        cand_provider = str(search_settings.get("provider") or "minimax").lower()
        preset = SEARCH_PROVIDER_PRESETS.get(cand_provider, {})
        query_parts = [platform or "男频", "2026 爆款网文"]
        if picked_titles:
            query_parts.append(picked_titles[0][:18])
        if cleaned_tags:
            query_parts.extend(cleaned_tags[:2])
        elif cleaned_idea:
            query_parts.append(cleaned_idea[:18])
        if cleaned_excludes:
            query_parts.append("新题材 黑马")
        query = " ".join(query_parts)
        try:
            eff_settings = search_settings
            eff_key = search_key
            if preset.get("needs_key") and not search_key:
                eff_settings = {**search_settings, "provider": "bing_rss", "base_url": "https://www.bing.com/news/search"}
                eff_key = ""
                search_note = f"{preset.get('label', cand_provider)} 未配置 API Key，已回退 Bing RSS"
            hits = run_web_search(eff_settings, eff_key, query, max_results=5, client=http_client)
            search_sources = hits
            search_provider_used = str(eff_settings.get("provider") or cand_provider)
        except Exception as exc:
            search_note = f"联网搜索未命中（{exc}），已基于内置风向与模型推理碰撞"

    search_block = ""
    if search_sources:
        lines = [
            f"- {s['title']}"
            + (f"（{s['published_at']}）" if s.get("published_at") else "")
            + f"：{s['snippet'][:120]}"
            for s in search_sources[:5]
        ]
        search_block = f"\n\n【最新联网搜索参考（来源：{search_provider_used}）】\n" + "\n".join(lines)

    exclude_block = ""
    if cleaned_excludes:
        exclude_block = (
            "\n\n【以下书名与方案用户已看过且不满意，严禁重复书名、主角职业或雷同金手指，"
            "请彻底换 3 个反差更大的全新切口】\n"
            + "、".join(cleaned_excludes)
        )

    prompt = (
        f"目标平台：{platform or '番茄男频'}\n"
        f"选中的风向赛道：\n{chr(10).join(picked_lines) if picked_lines else '（未指定）'}\n"
        f"附加爆款元素标签：{', '.join(cleaned_tags) if cleaned_tags else '（无）'}\n"
        f"作者原始脑洞：{cleaned_idea or '（由你结合上述赛道碰撞出 3 个反差最强的新书切口）'}"
        f"{search_block}{exclude_block}\n"
        "请给出恰好 3 个差异化爆款新书方案。"
    )
    yield {"type": "stage", "stage": "mashing", "message": "正在碰撞 3 个差异化新书方案…"}
    llm = client or get_client(db_path)
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat_json(
        [
            {"role": "system", "content": TREND_MASHUP_SYSTEM},
            {"role": "user", "content": prompt},
        ],
        temperature=0.9 if cleaned_excludes else 0.8,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev
    if done_ev is None:
        raise RuntimeError("选题碰撞流意外结束")
    data = done_ev["data"]
    pitches = [
        _normalize_formula_item(item, is_pitch=True)
        for item in (data.get("pitches") or [])
        if isinstance(item, dict)
    ][:3]
    _record_usage(
        db_path, None, None, "trend_mashup", llm.model,
        done_ev["usage"], done_ev["duration_ms"], metrics=done_ev.get("metrics"),
    )
    yield {
        "type": "done",
        "result": {
            "pitches": pitches,
            "search_provider": search_provider_used,
            "search_sources": search_sources,
            "search_note": search_note,
            "usage": done_ev["usage"],
            "duration_ms": done_ev["duration_ms"],
            "metrics": done_ev.get("metrics"),
        },
    }


def mashup_trend_pitches(
    db_path: str,
    *,
    platform: str = "番茄男频",
    selected_ids: list[str] | None = None,
    tags: list[str] | None = None,
    user_idea: str = "",
    use_web_search: bool = False,
    exclude_titles: list[str] | None = None,
    client: LLMClient | None = None,
    http_client: Any | None = None,
) -> dict[str, Any]:
    return _drain_stream_result(
        stream_mashup_trend_pitches(
            db_path,
            platform=platform,
            selected_ids=selected_ids,
            tags=tags,
            user_idea=user_idea,
            use_web_search=use_web_search,
            exclude_titles=exclude_titles,
            client=client,
            http_client=http_client,
        )
    )



def stream_refresh_live_trends(
    db_path: str,
    *,
    platforms: list[str] | None = None,
    custom_query: str = "",
    synthesize: bool = True,
    batch_index: int = 0,
    exclude_titles: list[str] | None = None,
    client: LLMClient | None = None,
    http_client: Any | None = None,
) -> Iterator[dict[str, Any]]:
    cleaned_query = (custom_query or "").strip()[:80]
    cleaned_excludes = [str(x).strip() for x in (exclude_titles or []) if str(x).strip()][:25]
    yield {
        "type": "stage",
        "stage": "searching",
        "message": f"正在联网搜索「{cleaned_query}」最新风向…" if cleaned_query else "正在联网并发检索最新网文风向…",
    }
    conn = get_conn(db_path)
    try:
        if batch_index > 0 and not cleaned_excludes:
            cleaned_excludes = [
                str(t.get("title") or "").strip()
                for t in list_trends(conn)[:25]
                if str(t.get("title") or "").strip()
            ]
        fetched = fetch_trends_with_search(
            conn,
            platforms=platforms,
            custom_query=cleaned_query,
            batch_index=batch_index,
            exclude_titles=cleaned_excludes,
            client=http_client,
        )
    finally:
        conn.close()
    signals = fetched["signals"]
    errors = fetched["errors"]
    search_provider = str(fetched.get("provider") or "bing_rss")
    search_note = str(fetched.get("note") or "")
    search_sources = [
        {
            "title": s["title"],
            "url": s["source_url"],
            "snippet": s["hook_formula"][:160],
            "published_at": s["published_at"],
            "provider": search_provider,
        }
        for s in signals[:8]
    ]
    if not signals:
        detail = f"（{'; '.join(errors[:2])}）" if errors else ""
        raise ValueError(f"未能拉取到公开联网风向，请检查网络或搜索配置后重试{detail}")

    if not synthesize:
        conn = get_conn(db_path)
        try:
            saved = save_raw_rss_signals(conn, signals, limit=8)
        finally:
            conn.close()
        yield {
            "type": "done",
            "result": {
                "mode": "rss_only",
                "custom_query": cleaned_query,
                "batch_index": int(batch_index),
                "search_provider": search_provider,
                "search_note": search_note,
                "search_sources": search_sources,
                "fetched_count": len(signals),
                "saved": saved,
                "errors": errors,
                "usage": None,
                "duration_ms": 0,
                "metrics": None,
            },
        }
        return

    digest_lines = [
        f"{idx}. [{s['platform']}] ({s['published_at'] or '未知日期'}) {s['title']} | "
        f"{(s['hook_formula'] or '')[:140]} | {s['source_url']}"
        for idx, s in enumerate(signals[:12], start=1)
    ]
    focus_block = ""
    if cleaned_query:
        focus_block = (
            f"\n用户指定聚焦方向/关键词：「{cleaned_query}」，请紧扣该方向提炼 3 条差异化爆款风向卡。"
        )
    exclude_block = ""
    if cleaned_excludes:
        exclude_block = (
            "\n\n【以下选题已存在或用户已看过，严禁重复标题、同质化换壳或雷同题材，"
            "请务必提炼 3 条全新切口】\n"
            + "、".join(cleaned_excludes)
        )
    yield {
        "type": "stage",
        "stage": "synthesizing",
        "message": f"已命中 {len(signals)} 条联网资讯，正在提炼「金手指 + 题材」风向卡…",
    }
    llm = client or get_client(db_path)
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat_json(
        [
            {"role": "system", "content": TREND_SYNTHESIS_SYSTEM},
            {
                "role": "user",
                "content": f"以下是通过 {search_provider} 联网搜索到的最新网文行业资讯：\n"
                + "\n".join(digest_lines)
                + focus_block
                + exclude_block
                + "\n请提炼 3 条可直接用于开新书的爆款风向卡。",
            },
        ],
        temperature=0.65 if (batch_index > 0 or cleaned_excludes) else 0.45,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev
    if done_ev is None:
        raise RuntimeError("风向提炼流意外结束")
    data = done_ev["data"]
    items = [
        _normalize_formula_item(it)
        for it in (data.get("trends") or [])
        if isinstance(it, dict) and (
            str(it.get("title") or "").strip() or str(it.get("golden_finger") or "").strip()
        )
    ]
    conn = get_conn(db_path)
    try:
        if items:
            saved = [
                upsert_trend(conn, {**it, "source": "live_rss"}, commit=False)
                for it in items[:5]
            ]
            conn.commit()
        else:
            saved = save_raw_rss_signals(conn, signals, limit=6)
        log_usage(
            conn, None, None, "trend_refresh", llm.model,
            done_ev["usage"], done_ev["duration_ms"], metrics=done_ev.get("metrics"),
        )
        conn.commit()
    finally:
        conn.close()
    yield {
        "type": "done",
        "result": {
            "mode": "rss_ai",
            "custom_query": cleaned_query,
            "batch_index": int(batch_index),
            "search_provider": search_provider,
            "search_note": search_note,
            "search_sources": search_sources,
            "fetched_count": len(signals),
            "saved": saved,
            "errors": errors,
            "usage": done_ev["usage"],
            "duration_ms": done_ev["duration_ms"],
            "metrics": done_ev.get("metrics"),
        },
    }


def refresh_live_trends(
    db_path: str,
    *,
    platforms: list[str] | None = None,
    custom_query: str = "",
    synthesize: bool = True,
    batch_index: int = 0,
    exclude_titles: list[str] | None = None,
    client: LLMClient | None = None,
    http_client: Any | None = None,
) -> dict[str, Any]:
    return _drain_stream_result(
        stream_refresh_live_trends(
            db_path,
            platforms=platforms,
            custom_query=custom_query,
            synthesize=synthesize,
            batch_index=batch_index,
            exclude_titles=exclude_titles,
            client=client,
            http_client=http_client,
        )
    )



def stream_expand_trend_derivatives(
    db_path: str,
    *,
    trend_id: str = "",
    expand_mode: str = "both",
    seed_golden_finger: str = "",
    seed_genre: str = "",
    seed_keyword: str = "",
    seed_title: str = "",
    seed_hook: str = "",
    platform: str = "",
    direction: str = "",
    use_web_search: bool = True,
    exclude_titles: list[str] | None = None,
    client: LLMClient | None = None,
    http_client: Any | None = None,
) -> Iterator[dict[str, Any]]:
    mode = expand_mode if expand_mode in ("both", "keep_gf", "keep_genre") else "both"
    seed_trend: dict[str, Any] | None = None
    tid = (trend_id or "").strip()
    kw = (seed_keyword or "").strip()
    st = (seed_title or "").strip()
    sh = (seed_hook or "").strip()
    conn = get_conn(db_path)
    try:
        if tid:
            try:
                seed_trend = get_trend(conn, tid)
            except KeyError:
                if not kw and not st and not seed_golden_finger.strip() and not seed_genre.strip():
                    raise
        search_settings, search_key, _ks = resolve_search_credentials(conn)
    finally:
        conn.close()

    eff_gf = (seed_golden_finger or "").strip() or (
        str(seed_trend.get("golden_finger") or "").strip() if seed_trend else ""
    )
    eff_genre = (seed_genre or "").strip() or (
        str(seed_trend.get("genre") or "").strip() if seed_trend else ""
    )

    if mode == "keep_gf" and eff_gf:
        seed_label = f"金手指「{eff_gf}」换题材"
    elif mode == "keep_genre" and eff_genre:
        seed_label = f"题材「{eff_genre}」换金手指"
    else:
        trend_title = str(seed_trend.get("title") or "").strip() if seed_trend else ""
        seed_label = kw or trend_title or st or eff_gf or eff_genre
    if not seed_label:
        raise ValueError("请指定要探索衍生的题材卡片或关键词")

    cleaned_excludes = [str(x).strip() for x in (exclude_titles or []) if str(x).strip()][:20]
    cleaned_dir = (direction or "").strip()

    search_sources: list[dict[str, Any]] = []
    search_provider_used = ""
    search_note = ""
    if use_web_search and search_settings.get("enabled"):
        yield {"type": "stage", "stage": "searching", "message": f"正在联网检索「{seed_label[:24]}」相关玩法…"}
        cand_provider = str(search_settings.get("provider") or "minimax").lower()
        preset = SEARCH_PROVIDER_PRESETS.get(cand_provider, {})
        if mode == "keep_gf" and eff_gf:
            query = f"{eff_gf[:20]} 网文 题材 组合 2026"
        elif mode == "keep_genre" and eff_genre:
            query = f"{eff_genre[:20]} 网文 创新 金手指 外挂 2026"
        else:
            query = f"{seed_label[:24]} 网文 爆款 玩法 组合 2026"
        if cleaned_excludes:
            query += " 新脑洞"
        try:
            eff_settings = search_settings
            eff_key = search_key
            if preset.get("needs_key") and not search_key:
                eff_settings = {
                    **search_settings,
                    "provider": "bing_rss",
                    "base_url": "https://www.bing.com/news/search",
                }
                eff_key = ""
                search_note = f"{preset.get('label', cand_provider)} 未配置 API Key，已回退 Bing RSS"
            hits = run_web_search(eff_settings, eff_key, query, max_results=5, client=http_client)
            search_sources = hits
            search_provider_used = str(eff_settings.get("provider") or cand_provider)
        except Exception as exc:
            search_note = f"联网搜索未命中（{exc}），已基于种子题材与模型推理衍生"

    lines = [f"探索模式：{mode}"]
    if mode == "keep_gf" and eff_gf:
        lines.append(
            f"【锁定金手指】严格保留「{eff_gf}」这一核心外挂机制，"
            "把它放进 3 个截然不同的小说题材/世界观里（例如都市/修仙/末世/民俗/历史/科幻等不同赛道）。"
        )
    elif mode == "keep_genre" and eff_genre:
        lines.append(
            f"【锁定小说题材】严格保留「{eff_genre}」这一世界观与题材赛道，"
            "为它匹配 3 种截然不同的创新金手指/外挂机制。"
        )
    else:
        lines.append(f"核心种子题材/标签：{seed_label}")
    if platform.strip():
        lines.append(f"目标平台偏好：{platform.strip()}")
    if seed_trend:
        lines.append(
            f"参考原卡片：[{seed_trend['platform']}/{seed_trend['category']}] {seed_trend['title']}"
            + (f"（标签：{seed_trend['tags']}）" if seed_trend.get("tags") else "")
        )
        if seed_trend.get("hook_formula"):
            lines.append(f"原卡片卖点：{seed_trend['hook_formula'][:160]}")
        if seed_trend.get("sample_idea"):
            lines.append(f"原卡片脑洞：{seed_trend['sample_idea'][:140]}")
    elif st:
        lines.append(f"参考组合：{st}" + (f"（{sh[:160]}）" if sh else ""))
    if cleaned_dir:
        lines.append(f"用户补充方向：{cleaned_dir}")
    if search_sources:
        s_lines = [
            f"- {s['title']}"
            + (f"（{s['published_at']}）" if s.get("published_at") else "")
            + f"：{s['snippet'][:120]}"
            for s in search_sources[:5]
        ]
        lines.append(f"\n【最新联网搜索参考（来源：{search_provider_used}）】\n" + "\n".join(s_lines))
    if cleaned_excludes:
        lines.append(
            "\n【以下衍生玩法用户已看过且不满意，严禁重复标题或雷同机制，请换 3 个差异更大的新组合】\n"
            + "、".join(cleaned_excludes)
        )
    lines.append("\n请严格按探索模式输出恰好 3 条「金手指 + 小说题材」衍生组合玩法。")

    yield {"type": "stage", "stage": "expanding", "message": "正在推演 3 组差异化衍生组合…"}
    llm = client or get_client(db_path)
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat_json(
        [
            {"role": "system", "content": TREND_EXPAND_SYSTEM},
            {"role": "user", "content": "\n".join(lines)},
        ],
        temperature=0.9 if cleaned_excludes else 0.82,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev
    if done_ev is None:
        raise RuntimeError("衍生探索流意外结束")
    data = done_ev["data"]
    derivatives = [
        _normalize_formula_item(item)
        for item in (data.get("derivatives") or [])
        if isinstance(item, dict) and (
            str(item.get("title") or "").strip() or str(item.get("golden_finger") or "").strip()
        )
    ][:3]
    _record_usage(
        db_path, None, None, "trend_expand", llm.model,
        done_ev["usage"], done_ev["duration_ms"], metrics=done_ev.get("metrics"),
    )
    yield {
        "type": "done",
        "result": {
            "seed_label": seed_label,
            "expand_mode": mode,
            "derivatives": derivatives,
            "search_provider": search_provider_used,
            "search_sources": search_sources,
            "search_note": search_note,
            "usage": done_ev["usage"],
            "duration_ms": done_ev["duration_ms"],
            "metrics": done_ev.get("metrics"),
        },
    }


def expand_trend_derivatives(
    db_path: str,
    *,
    trend_id: str = "",
    expand_mode: str = "both",
    seed_golden_finger: str = "",
    seed_genre: str = "",
    seed_keyword: str = "",
    seed_title: str = "",
    seed_hook: str = "",
    platform: str = "",
    direction: str = "",
    use_web_search: bool = True,
    exclude_titles: list[str] | None = None,
    client: LLMClient | None = None,
    http_client: Any | None = None,
) -> dict[str, Any]:
    return _drain_stream_result(
        stream_expand_trend_derivatives(
            db_path,
            trend_id=trend_id,
            expand_mode=expand_mode,
            seed_golden_finger=seed_golden_finger,
            seed_genre=seed_genre,
            seed_keyword=seed_keyword,
            seed_title=seed_title,
            seed_hook=seed_hook,
            platform=platform,
            direction=direction,
            use_web_search=use_web_search,
            exclude_titles=exclude_titles,
            client=client,
            http_client=http_client,
        )
    )


def stream_summarize_volume(
    db_path: str,
    volume_id: str,
    *,
    client: LLMClient | None = None,
) -> Iterator[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        vol = get_volume(conn, volume_id)
        book = get_book(conn, vol["book_id"])
        rows = conn.execute(
            """
            SELECT chapter_no, title, summary, outline, content
            FROM chapters
            WHERE book_id = ? AND volume_id = ?
            ORDER BY chapter_no ASC
            """,
            (vol["book_id"], volume_id),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        raise ValueError("本卷下暂无章节，无法生成卷级摘要")

    chapter_lines: list[str] = []
    for r in rows:
        sm = (r["summary"] or "").strip()
        if not sm:
            ol = (r["outline"] or "").strip()
            ct = (r["content"] or "").strip()
            if ol:
                sm = f"（细纲）{ol[:220]}"
            elif ct:
                sm = f"（正文节选）{ct[:120]} …… {ct[-120:]}" if len(ct) > 260 else f"（正文节选）{ct}"
            else:
                sm = "（暂无内容）"
        chapter_lines.append(f"- 第{r['chapter_no']}章《{r['title'] or '未命名'}》：{sm}")

    user_prompt = (
        f"书名：《{book['title']}》\n"
        f"分卷：第{vol['volume_no']}卷《{vol['title'] or '未命名'}》\n"
        + (f"本卷主线目标：{vol['goal'].strip()}\n" if (vol.get("goal") or "").strip() else "")
        + "\n本卷章节脉络：\n"
        + "\n".join(chapter_lines)
        + "\n\n请提炼 180-320 字精炼【分卷总览摘要】。"
    )
    yield {"type": "stage", "stage": "summarizing_volume", "message": f"正在提炼第 {vol['volume_no']} 卷总览摘要…"}
    llm = client or get_client(db_path)
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat(
        [
            {"role": "system", "content": VOLUME_SUMMARY_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.35,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev
    if done_ev is None:
        raise RuntimeError("分卷摘要流意外结束")
    summary_text = strip_think(done_ev["text"])
    conn = get_conn(db_path)
    try:
        updated = upsert_volume(
            conn,
            vol["book_id"],
            {"id": volume_id, "summary": summary_text},
            commit=False,
        )
        log_usage(
            conn, vol["book_id"], None, "volume_summary", llm.model,
            done_ev["usage"], done_ev["duration_ms"], metrics=done_ev.get("metrics"),
        )
        conn.commit()
    finally:
        conn.close()
    yield {
        "type": "done",
        "result": {
            "volume": updated,
            "usage": done_ev["usage"],
            "duration_ms": done_ev["duration_ms"],
            "metrics": done_ev.get("metrics"),
        },
    }


def summarize_volume(
    db_path: str,
    volume_id: str,
    *,
    client: LLMClient | None = None,
) -> dict[str, Any]:
    return _drain_stream_result(stream_summarize_volume(db_path, volume_id, client=client))


def stream_bootstrap_book_memory(
    db_path: str,
    book_id: str,
    *,
    max_chapters: int = 6,
    overwrite_book_meta: bool = False,
    client: LLMClient | None = None,
) -> Iterator[dict[str, Any]]:
    """Reverse-engineer bible, characters, lore, threads, and chapter summaries from prose."""
    limit_n = max(1, min(int(max_chapters or 6), 12))
    conn = get_conn(db_path)
    try:
        book = get_book(conn, book_id)
        chars = list_characters(conn, book_id)
        lore = list_lore(conn, book_id)
        threads = list_threads(conn, book_id)
        rows = conn.execute(
            """
            SELECT id, chapter_no, title, content, summary, timeline_marker
            FROM chapters
            WHERE book_id = ? AND TRIM(COALESCE(content, '')) != ''
            ORDER BY chapter_no ASC
            LIMIT ?
            """,
            (book_id, limit_n),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        raise ValueError("该书尚无正文内容，请先写入或导入章节后再执行逆向建档")

    target_chs = [dict(r) for r in rows]
    per_ch_budget = max(1500, 18000 // len(target_chs))
    sections: list[str] = []
    for ch in target_chs:
        text = str(ch["content"] or "").strip()
        if len(text) > per_ch_budget:
            head_len = int(per_ch_budget * 0.6)
            tail_len = per_ch_budget - head_len
            excerpt = f"{text[:head_len]}\n……（中间略）……\n{text[-tail_len:]}"
        else:
            excerpt = text
        sections.append(f"### 第{ch['chapter_no']}章《{ch['title'] or '未命名'}》\n{excerpt}")

    existing_info = [
        f"书名：《{book['title']}》",
        f"当前题材：{book.get('genre') or '（空）'}",
        f"已有角色：{'、'.join(c['name'] for c in chars) if chars else '无'}",
        f"已有设定：{'、'.join(x['title'] for x in lore) if lore else '无'}",
        f"已有伏笔：{'、'.join(t['title'] for t in threads) if threads else '无'}",
    ]
    user_prompt = (
        "\n".join(existing_info)
        + "\n\n【待分析正文】\n"
        + "\n\n".join(sections)
        + "\n\n请严格基于以上正文反推书本档案并输出 JSON。"
    )

    yield {
        "type": "stage",
        "stage": "bootstrapping",
        "message": f"正在分析前 {len(target_chs)} 章正文，反推设定与人物档案…",
    }
    llm = client or get_client(db_path)
    done_ev: dict[str, Any] | None = None
    for ev in llm.stream_chat_json(
        [
            {"role": "system", "content": BOOTSTRAP_MEMORY_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.3,
        max_tokens=max(llm.max_tokens, 16384),
    ):
        if ev["type"] == "done":
            done_ev = ev
        else:
            yield ev
    if done_ev is None:
        raise RuntimeError("逆向建档流意外结束")

    data = done_ev["data"]
    last_ch_no = int(target_chs[-1]["chapter_no"])
    by_ch_no = {int(c["chapter_no"]): c for c in target_chs}
    applied = {
        "book_fields_updated": 0,
        "characters": 0,
        "lore": 0,
        "threads": 0,
        "chapter_summaries": 0,
    }

    conn = get_conn(db_path)
    try:
        meta_patch: dict[str, Any] = {}
        for field in ("genre", "premise", "writing_rules", "style_sample"):
            val = str(data.get(field) or "").strip()
            if val and (overwrite_book_meta or not str(book.get(field) or "").strip()):
                meta_patch[field] = val
        if meta_patch:
            update_book(conn, book_id, meta_patch)
            applied["book_fields_updated"] = len(meta_patch)

        for item in data.get("characters") or []:
            if not isinstance(item, dict) or not str(item.get("name") or "").strip():
                continue
            saved_char = upsert_character(conn, book_id, item, commit=False)
            applied["characters"] += 1
            cur_state = str(saved_char.get("current_state") or "").strip()
            if cur_state:
                upsert_character_state_snapshot(
                    conn,
                    book_id,
                    saved_char["id"],
                    last_ch_no,
                    cur_state,
                    reason="逆向建档",
                )

        for item in data.get("lore") or []:
            if not isinstance(item, dict) or not str(item.get("title") or "").strip():
                continue
            upsert_lore(conn, book_id, item, commit=False)
            applied["lore"] += 1

        for item in data.get("threads") or []:
            if not isinstance(item, dict) or not str(item.get("title") or "").strip():
                continue
            upsert_thread(conn, book_id, item, commit=False)
            applied["threads"] += 1

        for item in data.get("chapter_summaries") or []:
            if not isinstance(item, dict):
                continue
            try:
                cno = int(item.get("chapter_no") or 0)
            except (TypeError, ValueError):
                continue
            target = by_ch_no.get(cno)
            if not target:
                continue
            sm = str(item.get("summary") or "").strip()
            tm = str(item.get("timeline_marker") or "").strip()
            sets: list[str] = []
            params: list[Any] = []
            if sm and (overwrite_book_meta or not str(target.get("summary") or "").strip()):
                sets.append("summary = ?")
                params.append(sm)
            if tm and (overwrite_book_meta or not str(target.get("timeline_marker") or "").strip()):
                sets.append("timeline_marker = ?")
                params.append(tm)
            if sets:
                params.append(target["id"])
                conn.execute(f"UPDATE chapters SET {', '.join(sets)} WHERE id = ?", params)
                applied["chapter_summaries"] += 1

        log_usage(
            conn,
            book_id,
            None,
            "bootstrap_memory",
            llm.model,
            done_ev["usage"],
            done_ev["duration_ms"],
            metrics=done_ev.get("metrics"),
        )
        conn.commit()
        overview = get_book_overview(conn, book_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    yield {
        "type": "done",
        "result": {
            "book_id": book_id,
            "scanned_chapters": [int(c["chapter_no"]) for c in target_chs],
            "applied": applied,
            "overview": overview,
            "usage": done_ev["usage"],
            "duration_ms": done_ev["duration_ms"],
            "metrics": done_ev.get("metrics"),
        },
    }


def bootstrap_book_memory(
    db_path: str,
    book_id: str,
    *,
    max_chapters: int = 6,
    overwrite_book_meta: bool = False,
    client: LLMClient | None = None,
) -> dict[str, Any]:
    return _drain_stream_result(
        stream_bootstrap_book_memory(
            db_path,
            book_id,
            max_chapters=max_chapters,
            overwrite_book_meta=overwrite_book_meta,
            client=client,
        )
    )
