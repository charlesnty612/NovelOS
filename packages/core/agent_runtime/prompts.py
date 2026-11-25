r"""Prompt Registry（Sprint 3）。

职责：
- 从 ``docs/agents/prompts`` 扫描所有 ``<agent>-v<N>.md`` 文件，upsert 到
  ``agents`` / ``prompts`` 表。
- 按 agent 名取 ACTIVE 行最高版本号。

设计要点：
- 幂等：同名同 ``version`` 重复 sync 不新建行；content 变化才 UPDATE。V3.9 检修：
  content 完全相同 → **完全跳过 UPDATE**（不刷 ``updated_at``、不强制把行改回 ACTIVE），
  避免每次启动把全部 prompt 行刷成新时间戳、覆盖人工审计信息。
- 全部 prompt 都注册（director / writer / observer / arbiter / deconstructor_chapter /
  deconstructor_aggregate 等）。
- 文件名解析正则：``^(?P<agent>[a-zA-Z][a-zA-Z_-]*)-v(?P<n>\d+)\.md$``；含连字符的
  agent 名（如 ``deconstructor-chapter``）注册时**规范化**为下划线
  （``deconstructor_chapter``），与文件内 Prompt 声明的 ``"agent": "..."`` 字段一致。
- ``get_active_prompt(agent_name)``：取该 agent 所有 ACTIVE 行的最高 ``version``，按
  ``CAST(substr(version, 2) AS INTEGER) DESC`` 数字排序（而非字典序），确保
  ``v9 > v10`` 不被字典误判。
  ``version`` 字段形如 ``"v9"`` / ``"v10"``（DB prompts.version 列存数字形式）；
  ``prompt_version`` 字段（在 ai_call_logs 中使用）拼接为 ``f"{agent_name}:v{n}"``。
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from packages.core.db import get_connection
from packages.core.ids import new_id, now_iso

from .exceptions import PromptNotFoundError

# 仓内提示词目录（**源码唯一权威**）：<repo>/docs/agents/prompts
# 本文件位于 <repo>/packages/core/agent_runtime/prompts.py ⇒ parents[3] == <repo>
# （与 packages/core/api/main.py 的 _REPO_ROOT 取法一致）。
_DEFAULT_PROMPTS_DIR = Path(__file__).resolve().parents[3] / "docs" / "agents" / "prompts"

# agents 表 status / role 列无 CHECK；capability 来自 agents.config_json
_FILE_RE = re.compile(r"^(?P<agent>[a-zA-Z][a-zA-Z_-]*)-v(?P<n>\d+)\.md$")

# Agent → Capability 映射（与 model_router.AGENT_CAPABILITY 保持一致；这里独立维护避免循环依赖）
# V3 P0-2：critic / summarizer 改为 "light"（结构化提取 / 评审类任务）。
# V3.7 project-init 四 agent 显式映射独立 capability。
# V3.9.3：observer 从 reasoning 拆为独立 "observer" capability；迁移 0018 同步绑定。
_AGENT_TO_CAPABILITY: dict[str, str] = {
    "director": "reasoning",
    "observer": "observer",  # V3.9.3：从 reasoning 拆出
    "writer": "creative_writing",
    "polisher": "creative_writing",  # P1：润色走 creative_writing，与 writer 同 capability
    "arbiter": "reasoning",
    "deconstructor_chapter": "reasoning",
    "deconstructor_aggregate": "reasoning",
    "summarizer": "light",      # V3 P0-2
    "critic": "light",          # V3 P0-2
    "deep_reviewer": "reasoning",  # V1.3 二审 AI：三层清单核销（设定一致性→节拍核销→行为链连续性），推理型
    "scene_planner": "creative_writing",  # V3.9.2+：运行于 chapter-write 管线，归入正文写作（V3.9.2 前归 reasoning）
    # P1 合并调用（2026-09-14）：chapter-plan 的单 AI 节点，一次产出导演计划 + 场景计划，
    # 与 writer / polisher / scene_planner 同属创作档（prompt 25.5KB、输出 11~14KB JSON）。
    "director_planner": "creative_writing",
    "premise_designer": "premise_design",       # V3.7 project-init
    "world_builder": "world_building",          # V3.7 project-init
    "character_designer": "character_design",   # V3.7 project-init
    "volume_outliner": "volume_outline",        # V3.7 project-init
    # outline-batch 工作流的 planner agent（2026-10-25 登记）：与
    # model_router.AGENT_CAPABILITY 逐字一致（两份名册必须全等，见
    # tests/unit/test_capability_registry.py 的名册全等断言）。
    "outline_batch_planner": "reasoning",
    # 写前叙事预报（2026-11-25 · Wave 4 / A1）；与 model_router.AGENT_CAPABILITY
    # 逐字一致（两份名册必须全等，见 tests/unit/test_capability_registry.py）。
    "narrative_forecaster": "reasoning",
    # 其它 agent 默认 reasoning（Sprint 3 MVP 不细化）
}


def _capability_for(agent_name: str) -> str:
    return _AGENT_TO_CAPABILITY.get(agent_name, "reasoning")


def _normalize_agent_name(raw: str) -> str:
    """把文件名解析出的 agent 名（可能含连字符）规范化为下划线形式。

    例：``deconstructor-chapter`` → ``deconstructor_chapter``，
    ``deconstructor-aggregate`` → ``deconstructor_aggregate``。
    """
    return raw.replace("-", "_")


def _version_number(version_label: str) -> int:
    """``"v4"`` → ``4``；非 ``v<N>`` 形态 → ``0``（视作不可比 ⇒ 绝不推进）。

    只认纯数字版本号：``v10`` → 10（数字序，不是字典序）。
    """
    m = re.fullmatch(r"v(\d+)", version_label.strip())
    return int(m.group(1)) if m else 0


# ---------------------------------------------------------------------------
# PromptRegistry
# ---------------------------------------------------------------------------


class PromptRegistry:
    """管理 ``agents`` / ``prompts`` 表的 upsert 与查询。"""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = str(db_path)

    # -------------------------------------------------------------- sync_from_docs
    def sync_from_docs(self, docs_dir: Path | str = "docs/agents/prompts") -> dict[str, Any]:
        """扫描 ``docs_dir`` 下 ``*-v<N>.md``，upsert agents / prompts。

        返回：
        - ``scanned``：扫到的 (agent, version) 元组列表（agent 名已规范化）。
        - ``registered``：(agent, version) 元组列表（含已有 / 新增）。
        - ``updated``：(agent, version) 元组列表（content 变化的子集）。
        - ``agents``：agent 名列表（去重，按字母升序）。
        """
        docs_path = Path(docs_dir)
        scanned: list[tuple[str, int]] = []
        registered: list[tuple[str, int]] = []
        updated: list[tuple[str, int]] = []
        agents_set: set[str] = set()

        if docs_path.exists():
            for entry in sorted(docs_path.iterdir()):
                if not entry.is_file():
                    continue
                m = _FILE_RE.match(entry.name)
                if not m:
                    continue
                agent = _normalize_agent_name(m.group("agent"))
                n = int(m.group("n"))
                content = entry.read_text(encoding="utf-8")
                scanned.append((agent, n))
                agents_set.add(agent)
                reg, was_update = self._upsert_prompt(agent, n, content)
                registered.append(reg)
                if was_update:
                    updated.append(reg)

        return {
            "scanned": scanned,
            "registered": registered,
            "updated": updated,
            "agents": sorted(agents_set),
        }

    # -------------------------------------------------------------- get_active_prompt
    def get_active_prompt(self, agent_name: str) -> tuple[str, str, str]:
        """返回 ``(prompt_id, version_label, content)``：取该 agent 的 ACTIVE 行最高版本。

        ``version`` 形如 ``"v3"`` / ``"v10"``，按 ``CAST(substr(version,2) AS INTEGER)``
        数字排序取最大——避免字典序下 ``"v9" > "v10"`` 的误判。

        ``version_label`` 形如 ``"director:v3"``，与 ai_call_logs.prompt_version 一致。
        无任何 ACTIVE 行 → :class:`PromptNotFoundError`。
        """
        conn = get_connection(self.db_path)
        try:
            agent_id = self._get_agent_id(conn, agent_name)
            if agent_id is None:
                raise PromptNotFoundError(agent_name)
            row = conn.execute(
                """
                SELECT prompt_id, version, content
                FROM prompts
                WHERE agent_id = ? AND status = 'ACTIVE'
                ORDER BY CAST(substr(version, 2) AS INTEGER) DESC
                LIMIT 1
                """,
                (agent_id,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            raise PromptNotFoundError(agent_name)
        return row["prompt_id"], f"{agent_name}:{row['version']}", row["content"]

    # -------------------------------------------------------------- list_agents
    def list_agents(self) -> list[dict[str, Any]]:
        """列出所有已注册的 agents（按 name 升序）。"""
        conn = get_connection(self.db_path)
        try:
            rows = conn.execute(
                """
                SELECT agent_id, name, role, config_json, created_at, updated_at
                FROM agents
                ORDER BY name ASC
                """
            ).fetchall()
        finally:
            conn.close()
        return [dict(r) for r in rows]

    # -------------------------------------------------------------- list_prompts
    def list_prompts(self, agent_name: str) -> list[dict[str, Any]]:
        """列出指定 agent 的所有 prompts（按 version 数字降序）。"""
        conn = get_connection(self.db_path)
        try:
            agent_id = self._get_agent_id(conn, agent_name)
            if agent_id is None:
                return []
            rows = conn.execute(
                """
                SELECT prompt_id, agent_id, version, content, status, created_at, updated_at
                FROM prompts
                WHERE agent_id = ?
                ORDER BY CAST(substr(version, 2) AS INTEGER) DESC
                """,
                (agent_id,),
            ).fetchall()
        finally:
            conn.close()
        return [dict(r) for r in rows]

    # ------------------------------------------------- ensure_agent_prompt_current
    def ensure_agent_prompt_current(
        self, agent_name: str, docs_dir: Path | str | None = None
    ) -> str | None:
        """自愈「DB 提示词镜像落后于仓内源码」：把该 agent 的 ACTIVE 行推进到仓内最新版本。

        为什么需要（2026-10-23 实证，缺陷形状＝「长驻服务的提示词镜像会陈旧」）：
        ``prompts`` 表是 ``docs/agents/prompts/*.md`` 的**运行时镜像**，但它只在
        **服务启动时**同步一次（``packages/core/api/main.py`` lifespan）。长驻服务不重启
        ⇒ 仓内新增的提示词版本**永远到不了运行时**。

        实测事故（用户报「新增章节 → 生成计划 → 章名不生成」）：
        仓内已有 ``director_planner-v4.md``（§7 输出契约新增顶层 ``title``），落库侧
        回填代码也已就位；但活库 ``prompts`` 表里 director_planner 只到 **v2**，
        而 v2/v3 的 §7 **都没有**顶层 ``title`` ⇒ 模型不可能产出该键 ⇒
        ``director_output.get("title")`` 恒 None ⇒ **回填的 UPDATE 根本不执行**
        ⇒ 章名永远为空，且**全程零告警**。

        返回值：新版本标签（如 ``"director_planner:v4"``）；**没有推进则返回 None**
        （含「推进后 ACTIVE 版本实际未变」的情形，见下）。调用方据此决定是否重新取提示词。

        推进条件（全部满足才动手，否则一律不动）：
        1. DB 里该 agent **有** ACTIVE 行（没有 ⇒ 交由启动 sync 建库，本方法不越权建库）；
        2. 仓内存在**同名同版本**的文件，且其内容与 DB 当前 ACTIVE 行**逐字一致**
           —— 这是「忠实镜像」守卫：一旦不一致，说明这一行被人改过或换过
           （测试库的自造提示词、作者手改的提示词），**一律不覆盖**；
        3. 仓内存在**版本号更高**的文件（单调推进：绝不降级，绝不把高版本换回低版本）。
        """
        docs_path = Path(docs_dir) if docs_dir is not None else _DEFAULT_PROMPTS_DIR
        if not docs_path.is_dir():
            return None
        try:
            _, before_label, before_content = self.get_active_prompt(agent_name)
        except PromptNotFoundError:
            return None
        cur_n = _version_number(before_label.rsplit(":", 1)[-1])
        if cur_n <= 0:
            return None

        current_file: Path | None = None
        newer: list[tuple[int, Path]] = []
        try:
            entries = sorted(docs_path.iterdir())
        except OSError:
            return None
        for entry in entries:
            if not entry.is_file():
                continue
            m = _FILE_RE.match(entry.name)
            if not m:
                continue
            # 文件名里的 agent 名可能是连字符形态（deconstructor-chapter）⇒ 归一后再比
            if _normalize_agent_name(m.group("agent")) != agent_name:
                continue
            n = int(m.group("n"))
            if n == cur_n:
                current_file = entry
            elif n > cur_n:
                newer.append((n, entry))
        if current_file is None or not newer:
            return None
        try:
            if current_file.read_text(encoding="utf-8") != before_content:
                # 忠实镜像守卫：当前行不是仓内文件的忠实拷贝 ⇒ 不动
                return None
        except OSError:
            return None

        for n, entry in newer:
            try:
                text = entry.read_text(encoding="utf-8")
            except OSError:
                continue
            self._upsert_prompt(agent_name, n, text)

        # 推进后**重新解析真实生效版本**：仓内该版本可能早已存在但被人工置为非 ACTIVE
        # （_upsert_prompt 对内容相同的行完全跳过 UPDATE ⇒ 不强制改回 ACTIVE），
        # 此时真实生效版本没变 ⇒ 必须如实返回「没推进」，不能谎报新标签。
        try:
            _, after_label, _ = self.get_active_prompt(agent_name)
        except PromptNotFoundError:
            return None
        return after_label if after_label != before_label else None

    # -------------------------------------------------------------- helpers
    def _get_agent_id(self, conn: sqlite3.Connection, agent_name: str) -> str | None:
        row = conn.execute(
            "SELECT agent_id FROM agents WHERE name = ?", (agent_name,)
        ).fetchone()
        return row["agent_id"] if row else None

    def _upsert_agent(self, conn: sqlite3.Connection, agent_name: str) -> str:
        """确保 agent 行存在；返回 agent_id。

        V3.9.4：已存在行同步刷新 ``role``（来自当前 capability 映射）。
        修复 observer 拆为独立 capability 后（迁移 0018）生产库旧行 ``role='reasoning'``
        仍残留的观测性失真：启动时 prompt sync 会对全部 agent 跑一遍本函数，因此
        下次启动即可自动对齐 ``role`` 与 ``config_json['capability']``。``created_at``
        维持原值不动（避免审计漂移），仅 ``updated_at`` 刷新。
        """
        existing = self._get_agent_id(conn, agent_name)
        cap = _capability_for(agent_name)
        if existing is not None:
            # 已存在：刷新 role + config_json + updated_at；created_at 保持原值。
            conn.execute(
                """
                UPDATE agents
                SET role = ?, config_json = ?, updated_at = ?
                WHERE agent_id = ?
                """,
                (
                    cap,
                    json.dumps({"capability": cap}, ensure_ascii=False),
                    now_iso(),
                    existing,
                ),
            )
            return existing
        agent_id = new_id("ag")
        now = now_iso()
        conn.execute(
            """
            INSERT INTO agents (agent_id, name, role, config_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (agent_id, agent_name, cap, json.dumps({"capability": cap}, ensure_ascii=False), now, now),
        )
        return agent_id

    def _upsert_prompt(
        self, agent_name: str, version_n: int, content: str
    ) -> tuple[tuple[str, int], bool]:
        """upsert 一个 (agent, version) → prompt 行。

        返回 ``((agent_name, version_n), was_updated)``：
        - 新增 → ``was_updated=False``。
        - content 变化（已存在）→ ``was_updated=True``，content 与 updated_at 已刷新。
        - content 完全相同 → ``was_updated=False``，且**完全跳过 UPDATE**（V3.9 检修：
          不刷 updated_at、不强制回 ACTIVE；启动 sync 不得覆盖人工审计信息）。
        """
        version_label = f"v{version_n}"
        now = now_iso()
        conn = get_connection(self.db_path)
        try:
            agent_id = self._upsert_agent(conn, agent_name)
            row = conn.execute(
                """
                SELECT prompt_id, content FROM prompts
                WHERE agent_id = ? AND version = ?
                """,
                (agent_id, version_label),
            ).fetchone()
            if row is None:
                prompt_id = new_id("prm")
                conn.execute(
                    """
                    INSERT INTO prompts
                        (prompt_id, agent_id, version, content, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 'ACTIVE', ?, ?)
                    """,
                    (prompt_id, agent_id, version_label, content, now, now),
                )
                conn.commit()
                return ((agent_name, version_n), False)
            if row["content"] == content:
                # V3.9 检修：内容未变 → 完全跳过 UPDATE。此前无条件 UPDATE 会每次
                # 启动把 updated_at 刷成当前时间、并把人工置为非 ACTIVE 的行强制改回
                # ACTIVE，与「幂等 sync」语义相悖（updated_at 失去审计价值）。
                #
                # ⚠️ C-12（2026-11-05）：这里必须 commit —— 本方法开头的
                # ``_upsert_agent`` 已经 UPDATE 了 agents.role / config_json /
                # updated_at（V3.9.4「启动 sync 自动对齐 role」）。若在「prompt 内容
                # 未变」这条最常走的路径上直接 return，``finally: conn.close()``
                # 会**隐式回滚**那次 agent 刷新 ⇒ role 对齐只在「提示词内容恰好变了」
                # 时才生效（实测：把 role 改脏后再 sync，内容未变分支跑完 DB 仍脏）。
                conn.commit()
                return ((agent_name, version_n), False)
            conn.execute(
                "UPDATE prompts SET content = ?, updated_at = ?, status = 'ACTIVE' WHERE prompt_id = ?",
                (content, now, row["prompt_id"]),
            )
            conn.commit()
            return ((agent_name, version_n), True)
        finally:
            conn.close()


__all__ = ["PromptRegistry", "AGENT_TO_CAPABILITY", "capability_for", "normalize_agent_name"]


def capability_for(agent_name: str) -> str:
    """公开接口：按 agent 名取 capability（与 :func:`packages.core.model_router.capability_for` 对齐）。"""
    return _capability_for(agent_name)


def normalize_agent_name(raw: str) -> str:
    """公开接口：把文件名解析出的 agent 名（可能含连字符）规范化为下划线形式。"""
    return _normalize_agent_name(raw)


AGENT_TO_CAPABILITY: dict[str, str] = dict(_AGENT_TO_CAPABILITY)
"""Agent 名 → capability 名（与 :data:`packages.core.model_router.AGENT_CAPABILITY` 必须相等）。"""


def active_prompt_label(db_path: Any, agent_name: str, *, fallback: str) -> str:
    """取该 agent 当前 ACTIVE 提示词的版本标签（如 ``"writer:v2"``）。

    为什么需要它（2026-09-16 实证，缺陷形状＝「硬编码标签漂移」）：payload 里声明的
    ``prompt_version`` 与 ``drafts.created_by`` 此前都是**硬编码字面量**，提示词一升版
    就漂移。writer v1→v2 当天的四处口径——

    - payload 仍声明 ``writer:v1``（模型据此照抄回声）；
    - ``drafts.prompt_version`` 采信模型回声 ⇒ ``writer:v1``；
    - ``drafts.created_by`` 硬编码 ⇒ ``writer:v1``；
    - ``ai_call_logs.prompt_version`` 记真值 ⇒ ``writer:v2``。

    同一条链上两个值，**没有任何一处报错**。权威口径只有一处：prompts 表里该 agent
    最高 ACTIVE 行的 ``version`` 列（与 run_agent 落 ``ai_call_logs.prompt_version`` 同源）。

    表空 / 无 ACTIVE / 库不可读 → 返回 ``fallback``（调用方给自身的历史默认值，
    保证测试临时库与未 sync 的场景仍可装配）。
    """
    try:
        return PromptRegistry(db_path).get_active_prompt(agent_name)[1]
    except (PromptNotFoundError, sqlite3.Error, OSError):
        return fallback
