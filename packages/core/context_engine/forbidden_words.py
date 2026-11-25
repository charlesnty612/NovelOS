"""写路径禁词单点（S2，2026-11-25）。

背景（竞品 QianBi-Novel 的警示）：同一条写作链上「初稿 / 场景扩写 / 润色 / 改稿」
各自带一份禁词表，三处字面值互不相同（``["仿佛","如同","本章目标"]`` 与
``["仿佛","如同","宛如"]`` 并存）——模型在不同阶段收到不同硬约束，作者看到的
「禁词违规」时有时无，无从归因。

本模块把禁词来源收敛为**唯一入口**：

- :data:`DEFAULT_FORBIDDEN_WORDS`：全链默认（覆盖历史上三处硬编码的并集）；
- :func:`merge_forbidden_words`：保序去重合并（只接受字符串，过滤空/非 str）；
- :func:`load_forbidden_words_for_chapter`：默认 ∪ 项目绑定题材包的
  ``style_constraints.forbidden_words``（题材库 P1b 读侧投影，与
  ``chapter_review`` / ``polish_precheck`` 同源同函数 ``genre.consumers.forbidden_words``）。

降级口径：题材包未绑定 / 读库失败 / 极老库 → 返回默认集合（不阻断写作链，
但也不静默丢默认约束）。
"""

from __future__ import annotations

import logging
from typing import Any, Iterable

from packages.core.db import get_connection
from packages.core.genre.consumers import forbidden_words as genre_forbidden_words
from packages.core.genre.service import GenrePackService

_log = logging.getLogger(__name__)

#: 全链默认禁词（2026-11-25 取三处历史硬编码的并集：common/planner 的
#: 「仿佛/如同/本章目标」+ polisher 的「宛如」）。**改这里即改全链**。
DEFAULT_FORBIDDEN_WORDS: tuple[str, ...] = ("仿佛", "如同", "本章目标", "宛如")


def merge_forbidden_words(*sources: Any) -> list[str]:
    """保序去重合并禁词来源（``str`` / 可迭代 / ``None`` 均可）。

    只保留**去空白后非空**的字符串；非字符串元素静默跳过（题材包 payload 是
    外部数据，可能混入数字 / 空串——与 ``genre.consumers.forbidden_words`` 的
    过滤口径一致）。
    """
    out: list[str] = []
    for src in sources:
        if isinstance(src, str):
            values: Iterable[Any] = (src,)
        elif isinstance(src, Iterable) and not isinstance(src, (bytes, dict)):
            values = src
        else:
            continue
        for value in values:
            if not isinstance(value, str):
                continue
            word = value.strip()
            if word and word not in out:
                out.append(word)
    return out


def load_forbidden_words_for_chapter(db_path: str, chapter_id: str | None) -> list[str]:
    """默认 ∪ 项目绑定题材包禁词（按 ``chapters.project_id`` 解析）。

    这是「写路径」（初稿 / 润色 / 改稿）的统一取数入口；审校侧仍用
    ``chapter_review`` 自己的题材包投影（同一份 ``genre.consumers.forbidden_words``）。
    任何失败都回退默认集合并记 WARNING——写作链不因题材包读失败而中断。
    """
    base = list(DEFAULT_FORBIDDEN_WORDS)
    if not chapter_id:
        return base
    try:
        conn = get_connection(db_path)
        try:
            row = conn.execute(
                "SELECT project_id FROM chapters WHERE chapter_id = ?",
                (chapter_id,),
            ).fetchone()
        finally:
            conn.close()
        project_id = row["project_id"] if row is not None else None
        if not project_id:
            return base
        binding = GenrePackService(db_path).get_project_binding(project_id)
        if not binding or not binding.get("bound"):
            return base
        pack_words = genre_forbidden_words(((binding.get("pack") or {}).get("payload")) or {})
        return merge_forbidden_words(base, pack_words)
    except Exception as exc:  # noqa: BLE001 —— 题材包读失败不阻断写作链
        _log.warning(
            "context_engine.forbidden_words load failed: chapter_id=%s err=%s",
            chapter_id, exc,
        )
        return base


__all__ = [
    "DEFAULT_FORBIDDEN_WORDS",
    "load_forbidden_words_for_chapter",
    "merge_forbidden_words",
]
