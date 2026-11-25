"""End-to-end HTTP smoke for NovelOS（PRD §110 全链路的 HTTP 版本）。

目标：用临时数据库真实启动 ``python -m packages.core.api.main``，走完
project → character → model_config → chapter → 四工作流
（plan → write → review → commit）的端到端链路，断言：

1. GET /                                        → 200 + HTML（SPA 托管 apps/web/dist）
2. GET /api/health                              → 200，tables=45（业务表 45；含 _migrations 共 46）
3. POST /api/projects                           → 201 + project_id
4. POST /api/projects/{pid}/characters          → 201 + character_id（1 个主角）
5. POST /api/projects/{pid}/world-rules         → 201 + world_rule_id（1 条世界规则；PRD §110 第 3 步「创建世界」）
6. POST /api/model-configs                      → 201（capability=reasoning 与 creative_writing 各 1 条 mock）
7. POST /api/projects/{pid}/chapters            → 201 + chapter_id（第 1 章）
8. 四条工作流端点（plan → write → review → commit）→ 201；V3.5 起 start 异步化
   （响应固定 ``status=RUNNING``），每步必须轮询 ``GET /api/runs/{rid}`` 到终态
   （COMPLETED/FAILED/CANCELLED）后才 start 下一步——否则同 chapter 尚有活跃 run 时
   会被 409 拒绝（routers/workflows.py ``_check_active_run_for_chapter``）；
   review / commit 停在 Human 节点时返回 PAUSED → POST
   /runs/{rid}/resume {"human_input":{"approved":true}} 后继续轮询到 COMPLETED。
9. 最终断言：
   - chapters.status == "COMMITTED"
   - GET /projects/{pid}/state 快照含 observer 新增内容（hook / event / character state）
   - GET /projects/{pid}/state 快照含 world_rules（创建的世界规则进入快照）
   - GET /chapters/{cid}/drafts 至少 1 条 AI 草稿
   - GET /chapters/{cid}/quality 200 + report（report 模式）
10. **挂卷后再装配**（2026-10-23 C-6 补：``volume_scope`` 缓存键维度的 e2e，此前**零 e2e**）：
    建第 2 章 → ``GET /api/chapters/{cid}/context-preview`` 断言 L1 里**有**「前章尾段」
    （第 1 章有草稿且未挂卷 ⇒ 同卷过滤不过滤）→ 建卷并把第 2 章挂上去 →
    再预览一次，断言 L1 里**没有**「前章尾段」（第 1 章不在同卷 ⇒ 被滤掉）。
    ⇒ 若 ``volume_scope`` 没进装配缓存键，第二次预览会**命中挂卷前的旧装配**（尾段仍在）
    ⇒ 必红；这正是批次二十四加该维度的目标形状（先装配、后挂卷 ⇒ 不得沿用旧卷窗口）。
    另：挂卷后跑一次**生产装配**（第 2 章的 plan workflow，mock provider）⇒ 断言 COMPLETED
    （覆盖生产命名空间下「非空 volume_scope」的装配路径本身不炸）。
11. 状态同步巡检：在临时 db 上跑 `python -m scripts.check_state_sync --db <tmp_db> --json`，
    漂移（exit=1）或校验异常（exit=2）→ smoke 整体失败；OK → 打印 `[state-sync] SYNC OK`。

执行：``python scripts/smoke_e2e.py``
- 默认端口 18081；若被占，自动回退 18099（NOVELOS_PORT 透传子进程）。
- 默认数据库 ./data/smoke_e2e_<pid>_<ts>.db；结束后删除（-wal/-shm 一并清理）。
- 服务端日志 ./data/smoke_e2e_<pid>_<ts>.log：绿跑随手删，失败/异常保留并打印路径。
- 每步轮询 run 终态，超时（plan/write 120s，review/commit 180s）或 FAILED/CANCELLED
  即该步失败，错误信息携带 run.error 与 current_node。
- 失败抛 SystemExit(1)，成功打印 PASS 并 exit 0。

可重复：每次以 pid+时间戳后缀的临时 db + 子进程 uvicorn 隔离，幂等。

实现说明（关键契约，与 packages/core 对齐）：
- mock_providers 透传：``{agent_name: [json_str, ...]}``（engine 的 ctx["mock_providers"]，
  节点 fn 取出后交给 run_agent 的 mock_script → MockProvider.scripted，耗尽重复末条）。
- director 契约：schema_version == "director-plan.v1"（runner 最小校验）。
- writer 契约：schema_version == "writer-output.v1" + prose + self_report。
- observer 契约：顶层恰为 7 个 change 数组；条目受 docs/state-model/schemas/state-delta.schema.json
  约束（evidence 必含 chapter_id/excerpt，op=add 必含 after，change_id 全局唯一；
  risk_level=HIGH 会触发 high_risk_approval Human 暂停 → 全用 LOW 避免多余审批）。
- review 的 author_review / commit 的 high_risk_approval 均为 Human 节点 → PAUSED 后
  resume（human_input={"approved": true}），再轮询到 COMPLETED 才算该步完成。
  （本次 mock observer delta 全 LOW 且无 world_changes，commit 不会真的 PAUSED；
  脚本仍按同一契约处理，防 fixture 变化后回退成静默挂起。）
- 每步 start 后必须轮询到终态：start/resume 端点 V3.5 起异步化，响应恒为 RUNNING，
  真实终态只在 ``GET /api/runs/{run_id}`` 上（COMPLETED / FAILED / CANCELLED）。
- health.tables = 业务表数（42）；含 _migrations 共 43。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18081
FALLBACK_PORT = 18099
SERVER_START_TIMEOUT_S = 30
ENDPOINT_READY_TIMEOUT_S = 30
HTTP_TIMEOUT_S = 60.0

# health.tables = 业务表数（业务表 41；含 _migrations 物理共 42，health 返回减 1 后的业务表数）
# 真值核对：``count_tables()`` 排除 sqlite_% 与 chapter_fts% 影子表后返回 42（含 _migrations），
# 与 README §健康检查、packages/core/db.py docstring、tests/integration/test_health.py 同口径。
EXPECTED_BUSINESS_TABLES = 45  # 0033 model_connections（连接层）后 41→42；0039/0040/0041 竞品对标 Wave 3/4 后 42→45
# V2.0 Wave B 任务一：0009_branch_snapshots.sql 加 branch_snapshots → 34 业务表
# V2.0 Wave B 任务二：0010_trigger_keys.sql 仅 ALTER TABLE 加列，不增表 → 仍 34 业务表
# V3.3：0014_knowledge_reveal.sql 重建 reveal_policies（表早已存在于基线，不增数）→ 仍 34 业务表
# V3.4：0015_volumes.sql 加 volumes → 35 业务表
# V3.7：0016_model_profiles.sql 加 model_profiles + capability_bindings → 37 业务表
# 题材库 P1a：0025_genre_packs.sql 加 genre_packs → 38 业务表
# 内部消费外部 skill：0032_skills.sql 加 skills + project_skills → 39→41 业务表

# run 终态（引擎状态机；PAUSED 是「等人工决议」的中间态，resume 后继续推进）。
RUN_TERMINAL_STATUSES = ("COMPLETED", "FAILED", "CANCELLED")
RUN_POLL_INTERVAL_S = 0.5
# 每步「start/resume → 终态」总超时（秒）：plan/write 各 1 个 mock AI 节点，余量充足；
# review（basic_checks → critic → deep_review → author_review 暂停 → mark_reviewed）与
# commit（observer 校验 + 快照落库 + 可能的高风险审批）给更宽裕的余量。
RUN_TIMEOUTS_S = {"plan": 120.0, "write": 120.0, "review": 180.0, "commit": 180.0}
# 单个 run 最多 resume 次数（同一 workflow 连续多个 Human 节点的防御上限）。
MAX_RESUMES_PER_RUN = 5


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _wait_for_port(host: str, port: int, timeout: float = 10.0) -> None:
    """阻塞等待 host:port 可连；超时抛 RuntimeError。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            try:
                s.connect((host, port))
                return
            except OSError:
                time.sleep(0.2)
    raise RuntimeError(f"server not reachable at {host}:{port} within {timeout}s")


def _wait_for_http(url: str, timeout: float) -> None:
    """阻塞等待 url GET 200；超时抛 RuntimeError。"""
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code < 500:
                return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
        time.sleep(0.3)
    raise RuntimeError(f"GET {url} not ready within {timeout}s: {last_err}")


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _kill_proc(proc: subprocess.Popen[bytes]) -> None:
    """终止 uvicorn 子进程（Windows 下连同进程树）。

    注意 1：Windows 下 ``CTRL_BREAK_EVENT`` 发给共享控制台会连带杀掉父进程
    （0xC000013A），因此这里不做控制台信号。
    注意 2：``.venv\\Scripts\\python.exe`` 是启动器 stub，真正的解释器（uvicorn
    服务）是它的**子进程**：只 ``terminate()`` stub 会留下孤儿服务进程继续持有
    临时 db 句柄，紧随其后的 unlink 报 WinError 32（临时 db 残留）。故 Windows
    上先用 ``taskkill /T /F`` 连树一起杀；失败再回落 terminate → kill。
    """
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
                check=False,
            )
        except Exception:  # noqa: BLE001 —— taskkill 不可用/超时不阻断后续兜底
            pass
        if proc.poll() is not None:
            return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def _port_busy(port: int, host: str = DEFAULT_HOST) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        try:
            s.connect((host, port))
            return True
        except OSError:
            return False


# ---------------------------------------------------------------------------
# Mock payloads（observer 需产出合法 delta：evidence.chapter_id 与 chapter 一致、
# op=add 必含 after、change_id 全局唯一、risk_level 全 LOW）
# ---------------------------------------------------------------------------


def _build_mock_payloads(chapter_id: str, character_id: str) -> dict[str, list[dict]]:
    """构造最小可执行的 mock 脚本（director / writer / observer）。"""
    director_payload = {
        "schema_version": "director-plan.v1",
        "prompt_version": "director:v1",
        "chapter_id": chapter_id,
        "chapter_goal": "识海古镜觉醒",
        "core_conflict": "林轩 vs 自身血脉枷锁",
        "turning_point": "林轩握碎古镜外层封印的瞬间",
        "expected_role": "setup",
        "key_beats": [
            {
                "beat_id": "beat_001",
                "purpose": "夜入禁地",
                "involved_characters": [character_id],
                "involved_locations": [],
                "involved_hooks": [],
                "involved_debts": [],
                "risk_level": "LOW",
            },
            {
                "beat_id": "beat_002",
                "purpose": "古镜觉醒",
                "involved_characters": [character_id],
                "involved_locations": [],
                "involved_hooks": [],
                "involved_debts": [],
                "risk_level": "LOW",
            },
        ],
        "character_changes_planned": [],
        "information_releases": [],
        "hook_handling": [],
        "debt_handling": [],
        "proposed_new_entities": [],
        "deviations": [],
        "knowledge_leakage_check": {"uses_hidden_knowledge": False, "leakage_details": None},
        "open_questions": [],
        "notes_for_planner": "smoke_e2e mock",
    }

    # prose 字数对齐 target_word_count=300（±15% 阈值；字数过低只记 warning 不阻断）
    writer_payload = {
        "schema_version": "writer-output.v1",
        "prompt_version": "writer:v1",
        "chapter_id": chapter_id,
        "prose": (
            "夜雨落入禁地。林轩伸手握住古镜，识海剧痛自血脉深处涌来。"
            "镜面浮现第一重残篇，他咬牙将体内灵气压入掌心。"
            "古镜外层封印炸裂，青光直冲云霄，禁地异象惊动巡夜弟子。"
            "林轩收摄心神，把残篇内容逐一记下，血脉中似有古音低鸣。"
            "他望向山下宗门灯火，握紧双拳：这具肉身，终于有了答案。"
            "雨势渐歇，林轩的身影消失在禁地深处。"
        ),
        "self_report": {
            "slots_filled": ["slot_001", "slot_002"],
            "word_count": 95,
            "scene_count": 1,
            "deviations": [],
            "forbidden_word_hits": [],
            "self_check_notes": "smoke mock",
        },
    }

    observer_payload = {
        "character_changes": [
            {
                "change_id": "cc_smoke_001",
                "op": "add",
                "target_id": character_id,
                "character_id": character_id,
                "facet": "state",
                "field": "goal",
                "before": None,
                "after": "觉醒血脉传承",
                "confidence": 0.9,
                "evidence": {
                    "chapter_id": chapter_id,
                    "scene_id": "scene_001",
                    "excerpt": "识海剧痛自血脉深处涌来",
                    "span": {"start": 10, "end": 30},
                },
                "risk_level": "LOW",
                "notes": "smoke observer",
                "visibility": "VISIBLE",
                "who_knows": [character_id],
                "reason": None,
            }
        ],
        "world_changes": [],
        "relationship_changes": [],
        "new_events": [
            {
                "change_id": "ev_smoke_001",
                "op": "add",
                "target_id": "evt_smoke_ancient_mirror",
                "event_id": "evt_smoke_ancient_mirror",
                "type": "revelation",
                "cause": [],
                "effects": [],
                "participants": [character_id],
                "location": None,
                "time": {"timeline_day": 1, "in_story_date": "smoke_day_one"},
                "status": "recorded",
                "description": "smoke: 古镜外层封印炸裂",
                "confidence": 0.9,
                "evidence": {
                    "chapter_id": chapter_id,
                    "scene_id": "scene_001",
                    "excerpt": "古镜外层封印炸裂，青光直冲云霄",
                    "span": {"start": 60, "end": 80},
                },
                "risk_level": "LOW",
                "notes": "smoke observer",
                "visibility": "VISIBLE",
                "who_knows": [character_id],
            }
        ],
        "resolved_hooks": [],
        "new_hooks": [
            {
                "change_id": "nh_smoke_001",
                "op": "add",
                "target_id": "hook_smoke_ancient_mirror",
                "hook_id": "hook_smoke_ancient_mirror",
                "name": "识海古镜传承",
                "importance": 0.8,
                "expected_payoff_chapter_id": chapter_id,
                "description": "smoke: 林轩握碎外层封印，后续代价未明",
                "confidence": 0.85,
                "evidence": {
                    "chapter_id": chapter_id,
                    "scene_id": "scene_001",
                    "excerpt": "镜面浮现第一重残篇",
                    "span": {"start": 30, "end": 50},
                },
                "risk_level": "LOW",
                "notes": "smoke observer",
                "visibility": "RESTRICTED",
                "who_knows": [character_id],
            }
        ],
        "debt_changes": [],
    }
    return {
        "director": [director_payload],
        "writer": [writer_payload],
        "observer": [observer_payload],
    }


# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------


def run_smoke() -> int:
    # 1. 选端口（默认 18081，被占则用 18099）。
    port = FALLBACK_PORT if _port_busy(DEFAULT_PORT) else DEFAULT_PORT

    # 2. 临时数据库（pid+时间戳后缀保证幂等）。
    data_dir = REPO_ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{os.getpid()}_{int(time.time())}"
    tmp_db = data_dir / f"smoke_e2e_{tag}.db"
    for ext in ("", "-wal", "-shm"):
        p = Path(str(tmp_db) + ext)
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass

    # 3. 环境变量：临时 db + quality_gate=report（避免 enforce 阻断）。
    env = os.environ.copy()
    env["NOVELOS_DB_PATH"] = str(tmp_db)
    env["NOVELOS_PORT"] = str(port)
    env["NOVELOS_QUALITY_GATE"] = "report"
    env["PYTHONPATH"] = str(REPO_ROOT)

    log_path = data_dir / f"smoke_e2e_{tag}.log"
    log_file = open(log_path, "w", encoding="utf-8")

    # 4. 后台启动服务。
    cmd = [sys.executable, "-m", "packages.core.api.main"]
    print(f"[smoke] starting server: {' '.join(cmd)} (port={port}, db={tmp_db})")
    proc = subprocess.Popen(
        cmd,
        cwd=str(REPO_ROOT),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )

    base_url = f"http://{DEFAULT_HOST}:{port}"
    api_base = f"{base_url}/api"

    failures: list[str] = []
    succeeded = False
    try:
        # 等待端口 + health 可读
        _wait_for_port(DEFAULT_HOST, port, timeout=SERVER_START_TIMEOUT_S)
        _wait_for_http(f"{api_base}/health", timeout=ENDPOINT_READY_TIMEOUT_S)
        print(f"[smoke] server ready at {base_url}")

        client = httpx.Client(base_url=base_url, timeout=HTTP_TIMEOUT_S)

        # ---- (1) GET /：**两种合法形态**，按实际部署断言
        #   · SPA 托管（``apps/web/dist`` 存在）⇒ text/html 的 index.html；
        #   · 纯后端模式（dist 缺失——干净 clone / CI 的常态，因为 dist/ 不在版本库）
        #     ⇒ application/json 的服务信息端点（``packages/core/api/main.py`` 的 ``else`` 分支）。
        # 两种都是**成文契约**，但**只能按实际形态断言**：此处早先写死 "expected text/html"，
        # 于是 dist 缺失的环境（CI）必红，而链路的其余步骤全绿 ⇒ 典型的假红
        # （2026-10-19 修；同一根因另有一条：活 OpenAPI 多了 ``/``，见 main.py 的注释）。
        try:
            r = client.get("/")
            ct = r.headers.get("content-type", "")
            _assert(r.status_code == 200, f"GET / status={r.status_code}")
            is_html = "text/html" in ct
            is_json = "application/json" in ct
            _assert(
                is_html or is_json,
                f"GET / content-type={ct!r} 既非 SPA 的 text/html、也非纯后端的 application/json",
            )
            if is_html:
                _assert(
                    "<html" in r.text.lower() or "<!doctype" in r.text.lower(),
                    "GET / 声称 text/html 但正文不是 HTML",
                )
            else:
                try:
                    body = r.json()
                except ValueError as e:
                    _assert(False, f"GET / 声称 application/json 但正文解析失败: {e}")
                    body = {}
                _assert(
                    body.get("service") == "novelos",
                    f"GET / 声称 application/json 但正文不像服务信息端点: {body}",
                )
            print(f"[smoke] OK GET /  (status=200, content-type={ct})")
        except AssertionError as e:
            failures.append(f"GET /: {e}")

        # ---- (2) GET /api/health → 200，tables=45（业务表 45；含 _migrations 共 46）
        try:
            r = client.get("/api/health")
            _assert(r.status_code == 200, f"/api/health status={r.status_code}")
            body = r.json()
            _assert(body.get("status") == "ok", f"/api/health status field={body.get('status')!r}")
            _assert(
                body.get("tables") == EXPECTED_BUSINESS_TABLES,
                f"/api/health tables={body.get('tables')} != {EXPECTED_BUSINESS_TABLES}",
            )
            print(f"[smoke] OK GET /api/health  (tables={body['tables']})")
        except AssertionError as e:
            failures.append(f"/api/health: {e}")

        # ---- (3) POST /api/projects
        project_id = None
        try:
            r = client.post(
                "/api/projects",
                json={"name": "smoke_e2e", "premise": "smoke", "genre": "xianxia", "target_words": 100000},
            )
            _assert(r.status_code == 201, f"create project status={r.status_code} body={r.text[:200]}")
            project_id = r.json()["project_id"]
            _assert(project_id.startswith("prj_"), f"project_id format: {project_id!r}")
            print(f"[smoke] OK POST /api/projects  (project_id={project_id})")
        except AssertionError as e:
            failures.append(f"create project: {e}")

        # ---- (4) POST /api/projects/{pid}/characters（1 个主角）
        character_id = None
        if project_id:
            try:
                r = client.post(
                    f"/api/projects/{project_id}/characters",
                    json={"name": "林轩", "role": "protagonist", "core_json": {"background": "青云宗弟子"}},
                )
                _assert(r.status_code == 201, f"create character status={r.status_code} body={r.text[:200]}")
                character_id = r.json()["character_id"]
                print(f"[smoke] OK POST .../characters  (character_id={character_id})")
            except AssertionError as e:
                failures.append(f"create character: {e}")

        # ---- (5) POST /api/projects/{pid}/world-rules（PRD §110 第 3 步「创建世界」）
        world_rule_id = None
        world_rule_name = "smoke_jingjie_tixi"
        if project_id:
            try:
                r = client.post(
                    f"/api/projects/{project_id}/world-rules",
                    json={
                        "name": world_rule_name,
                        "statement": "淬体、开脉、灵海、神藏，每境分九重；主角只能越级而战。",
                    },
                )
                _assert(
                    r.status_code == 201,
                    f"create world-rule status={r.status_code} body={r.text[:200]}",
                )
                world_rule_id = r.json()["id"]
                _assert(
                    r.json().get("name") == world_rule_name,
                    f"world_rule.name={r.json().get('name')!r} != {world_rule_name!r}",
                )
                print(f"[smoke] OK POST .../world-rules  (world_rule_id={world_rule_id}, name={world_rule_name})")
            except AssertionError as e:
                failures.append(f"create world-rule: {e}")

        # ---- (6) POST /api/model-configs（capability=reasoning 与 creative_writing 各 1 条 mock）
        try:
            cfg_ids: dict[str, str] = {}
            for capability in ("reasoning", "creative_writing"):
                r = client.post(
                    "/api/model-configs",
                    json={
                        "capability": capability,
                        "provider": "mock",
                        "model": "mock-model",
                        "params_json": {},
                        "enabled": 1,
                    },
                )
                _assert(
                    r.status_code == 201,
                    f"create model_config({capability}) status={r.status_code} body={r.text[:200]}",
                )
                cfg_ids[capability] = r.json()["config_id"]
            print(
                f"[smoke] OK POST /api/model-configs  "
                f"(reasoning={cfg_ids['reasoning']}, creative_writing={cfg_ids['creative_writing']})"
            )
        except AssertionError as e:
            failures.append(f"create model_configs: {e}")

        # ---- (7) POST /api/projects/{pid}/chapters（第 1 章）
        chapter_id = None
        if project_id:
            try:
                r = client.post(
                    f"/api/projects/{project_id}/chapters",
                    json={"number": 1, "title": "smoke chapter 1"},
                )
                _assert(r.status_code == 201, f"create chapter status={r.status_code} body={r.text[:200]}")
                chapter_id = r.json()["chapter_id"]
                _assert(r.json().get("status") == "PLANNED", f"chapter.status={r.json().get('status')!r}")
                print(f"[smoke] OK POST .../chapters  (chapter_id={chapter_id})")
            except AssertionError as e:
                failures.append(f"create chapter: {e}")

        # 同步 prompts（run_agent 需要 ACTIVE prompt；workflow 内 AI 节点会查 prompts 表）
        try:
            r = client.post("/api/agents/sync")
            _assert(r.status_code == 200, f"agents/sync status={r.status_code}")
            print("[smoke] OK POST /api/agents/sync")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"agents/sync: {exc}")

        # ---- (8) 四个工作流端点（plan → write → review → commit）
        mocks: dict[str, list[str]] = {}
        if chapter_id and character_id:
            payloads = _build_mock_payloads(chapter_id, character_id)
            mocks = {agent: [json.dumps(p, ensure_ascii=False) for p in ps] for agent, ps in payloads.items()}

        def _start(
            workflow: str,
            cid: str | None = None,
            mock_providers: dict[str, list[str]] | None = None,
        ) -> dict:
            """启动某章的某阶段。

            ``cid`` / ``mock_providers`` 可覆盖默认（第 1 章 + 它的 mock 脚本）——
            C-6 的「挂卷后再装配」要给**第 2 章**跑一次生产装配，mock 脚本里的
            ``chapter_id`` 必须与被装配的章一致（否则契约对不上）。
            """
            target = cid or chapter_id
            _assert(target and project_id, "chapter_id/project_id missing")
            r = client.post(
                f"/api/projects/{project_id}/chapters/{target}/{workflow}",
                json={
                    "mock_providers": (
                        mocks if mock_providers is None else mock_providers
                    ),
                    "quality_gate_mode": "report",
                    "target_word_count": 300,
                    "author_intent": "识海古镜觉醒",
                },
            )
            _assert(r.status_code == 201, f"start {workflow} status={r.status_code} body={r.text[:300]}")
            return r.json()

        def _get_run(run_id: str) -> dict:
            """GET /api/runs/{run_id}：终态/暂停态的真实来源（start/resume 响应恒为 RUNNING）。"""
            r = client.get(f"/api/runs/{run_id}")
            _assert(
                r.status_code == 200,
                f"GET /api/runs/{run_id} status={r.status_code} body={r.text[:200]}",
            )
            return r.json()

        def _await_settled(run_id: str, workflow: str, deadline: float) -> dict:
            """轮询到 PAUSED 或终态；deadline 超时抛 TimeoutError（带当前状态与节点）。"""
            last: dict = {}
            while True:
                last = _get_run(run_id)
                status = last.get("status")
                if status == "PAUSED" or status in RUN_TERMINAL_STATUSES:
                    return last
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"{workflow} run {run_id} 未在超时内进入终态: status={status!r} "
                        f"current_node={last.get('current_node')!r}"
                    )
                time.sleep(RUN_POLL_INTERVAL_S)

        def _run_step(
            workflow: str,
            cid: str | None = None,
            mock_providers: dict[str, list[str]] | None = None,
        ) -> tuple[dict, float]:
            """start → 轮询终态（Human 节点 PAUSED 则 resume approved 后继续轮询）。

            返回 (终态 run dict, 耗时秒)；非 COMPLETED 终态抛 AssertionError 并带
            run.error / current_node——上一步不落到终态就 start 下一步会撞 409，
            故每步都在这里等干净。

            ``cid`` / ``mock_providers`` 透传给 :func:`_start`（C-6 的第 2 章用）。
            """
            started = time.monotonic()
            run_id = _start(workflow, cid, mock_providers)["run_id"]
            deadline = started + RUN_TIMEOUTS_S[workflow]
            resumes = 0
            while True:
                run = _await_settled(run_id, workflow, deadline)
                if run.get("status") != "PAUSED":
                    break
                if resumes >= MAX_RESUMES_PER_RUN:
                    raise AssertionError(
                        f"run {run_id} 仍在 PAUSED（已 resume {resumes} 次，"
                        f"current_node={run.get('current_node')!r}）"
                    )
                resumes += 1
                node = run.get("current_node")
                stage = (run.get("pause_payload") or {}).get("stage")
                print(
                    f"[smoke] ... {workflow} PAUSED at human node "
                    f"{node!r} (stage={stage!r}, run_id={run_id}) → resume approved"
                )
                r = client.post(
                    f"/api/runs/{run_id}/resume", json={"human_input": {"approved": True}}
                )
                _assert(
                    r.status_code == 200,
                    f"resume {run_id} status={r.status_code} body={r.text[:200]}",
                )
                # resume 亦异步化：响应固定 RUNNING，回到循环继续轮询真实终态。

            elapsed = time.monotonic() - started
            status = run.get("status")
            if status != "COMPLETED":
                raise AssertionError(
                    f"{workflow} run {run_id} 终态={status!r} "
                    f"(current_node={run.get('current_node')!r}, error={run.get('error')!r})"
                )
            return run, elapsed

        workflow_ids: dict[str, str] = {}
        for wf in ("plan", "write", "review", "commit"):
            if not chapter_id:
                break
            try:
                run, elapsed = _run_step(wf)
                workflow_ids[wf] = run["run_id"]
                print(
                    f"[smoke] OK POST .../{wf}  (run_id={run['run_id']}, "
                    f"status={run['status']}, {elapsed:.1f}s)"
                )
            except (AssertionError, TimeoutError) as e:
                failures.append(f"workflow {wf}: {e}")
                # 链路严格串行：前序 run 未 COMPLETED 时，后续步骤的输入态不成立
                # （chapter 状态 / 草稿 / 审校标记），继续 start 只会叠加 409 噪声。
                print(f"[smoke] ... {wf} 未落到 COMPLETED，链路中断")
                break

        # ---- (9) 断言最终态
        if chapter_id:
            try:
                r = client.get(f"/api/chapters/{chapter_id}")
                _assert(r.status_code == 200, f"GET chapter status={r.status_code}")
                _assert(
                    r.json().get("status") == "COMMITTED",
                    f"chapter.status={r.json().get('status')!r} != COMMITTED",
                )
                print("[smoke] OK chapter.status=COMMITTED")
            except AssertionError as e:
                failures.append(f"chapter final status: {e}")

            try:
                r = client.get(f"/api/projects/{project_id}/state")
                _assert(r.status_code == 200, f"GET state status={r.status_code}")
                snap = r.json()
                snap_text = json.dumps(snap, ensure_ascii=False)
                _assert("hook_smoke_ancient_mirror" in snap_text, "state snapshot missing observer hook")
                _assert("evt_smoke_ancient_mirror" in snap_text, "state snapshot missing observer event")
                # character_changes 的 op=add + facet=state → current_state.goal 写入快照
                _assert("觉醒血脉传承" in snap_text, "state snapshot missing observer character change (goal)")
                print("[smoke] OK /projects/{pid}/state contains observer content (hook/event/character)")
            except AssertionError as e:
                failures.append(f"state snapshot: {e}")

            try:
                r = client.get(f"/api/projects/{project_id}/state")
                _assert(r.status_code == 200, f"GET state status={r.status_code} (world_rules)")
                snap = r.json()
                world = snap.get("world") or {}
                world_rules = world.get("world_rules") or []
                _assert(
                    isinstance(world_rules, list) and len(world_rules) >= 1,
                    f"state.world.world_rules={world_rules!r} (expected list with >=1 entry)",
                )
                names = [r.get("name") for r in world_rules if isinstance(r, dict)]
                _assert(
                    world_rule_name in names,
                    f"world_rule {world_rule_name!r} not in state.world.world_rules names={names!r}",
                )
                print(
                    f"[smoke] OK /projects/{project_id}/state.world.world_rules "
                    f"contains {world_rule_name!r}  (n={len(world_rules)})"
                )
            except AssertionError as e:
                failures.append(f"state snapshot world_rules: {e}")

            try:
                r = client.get(f"/api/chapters/{chapter_id}/drafts")
                _assert(r.status_code == 200, f"GET drafts status={r.status_code}")
                drafts = r.json()
                _assert(len(drafts) >= 1, f"drafts len={len(drafts)} (expected >=1)")
                prose = drafts[0].get("content") or ""
                _assert(len(prose) > 0, "draft[0].content is empty")
                print(f"[smoke] OK /chapters/{chapter_id}/drafts  (n={len(drafts)}, prose chars={len(prose)})")
            except AssertionError as e:
                failures.append(f"drafts: {e}")

            try:
                r = client.get(f"/api/chapters/{chapter_id}/quality")
                _assert(r.status_code == 200, f"GET quality status={r.status_code}")
                report = r.json()
                _assert(
                    "overall" in report or "issues" in report,
                    f"quality report shape unexpected: keys={list(report.keys())[:5]}",
                )
                print(f"[smoke] OK /chapters/{chapter_id}/quality  (overall={report.get('overall')})")
            except AssertionError as e:
                failures.append(f"quality: {e}")

        # ---- (9b) 挂卷后再装配（volume_scope 缓存键维度的 e2e · 2026-10-23 C-6）
        #
        # 缺陷形状（批次二十四给装配缓存键加 volume_scope 维度的目标）：
        # 「先装配、后挂卷」⇒ 同 state_version / 同章号下命中**挂卷前**的旧装配
        # ⇒ planner 拿着旧卷窗口排计划。该维度此前**只有单元 / 突变规格**，没有 e2e。
        #
        # 可观察面：「前章尾段」（previous_chapter_tail）是**同卷过滤**的
        # （builders_common/summaries.py::_previous_chapter_tail：当前章挂了卷 ⇒
        # 只取同 volume_id 的前章；当前章未挂卷 ⇒ 不过滤），
        # 而 ``GET /api/chapters/{cid}/context-preview`` 的 L1 层**直接列出**该条目
        # （preview._extract_l1，kind == "previous_chapter_tail"）⇒ 纯 HTTP 可观察。
        #
        # 断言（两个都断，缺一即假绿）：
        #   ① 挂卷**前**：第 2 章预览**有**前章尾段（第 1 章有草稿、未挂卷 ⇒ 不过滤）；
        #   ② 挂卷**后**：同一章预览**没有**前章尾段（第 1 章不在同卷 ⇒ 被滤掉）。
        # ⇒ 若 volume_scope 没进键，② 会命中挂卷前的旧装配（尾段仍在）⇒ 必红。
        #
        # ⚠️ 诚实边界：预览走 **preview 命名空间**（与生产键空间分离）⇒ ② 证明的是
        # 「该维度进了键（键构造同源）」+「同卷过滤生效」；生产命名空间下**载荷内容**
        # 的差异本 smoke 不直接断言（run 的 checkpoint_json 键集随 workflow 演进，
        # 拿它做断言太脆）⇒ 生产侧只断言「挂卷后装配不炸（plan run COMPLETED）」。
        if project_id and chapter_id and character_id:
            try:
                # 第 2 章（同项目；此时第 1 章已有草稿 ⇒ 前章尾段可取）
                r = client.post(
                    f"/api/projects/{project_id}/chapters",
                    json={"number": 2, "title": "smoke chapter 2"},
                )
                _assert(
                    r.status_code == 201,
                    f"create chapter2 status={r.status_code} body={r.text[:200]}",
                )
                chapter2_id = r.json()["chapter_id"]

                def _preview_tail_ids(cid: str) -> list[str]:
                    """预览 L1 层里「前章尾段」条目的 id 列表（空 = 没有前章尾段）。"""
                    pr = client.get(f"/api/chapters/{cid}/context-preview")
                    _assert(
                        pr.status_code == 200,
                        f"context-preview status={pr.status_code} body={pr.text[:200]}",
                    )
                    out: list[str] = []
                    for layer in pr.json().get("layers") or []:
                        for item in layer.get("items") or []:
                            if item.get("kind") == "previous_chapter_tail":
                                out.append(str(item.get("id")))
                    return out

                before_ids = _preview_tail_ids(chapter2_id)
                _assert(
                    before_ids,
                    "挂卷前第 2 章的装配预览里没有前章尾段（第 1 章已有草稿 ⇒ 应有）"
                    "——本次 e2e 的前提不成立，后面的断言会失去判别力",
                )

                # 建卷 + 把第 2 章挂上去（写路径只改 chapters.volume_id、不推 state_version
                # ⇒ 正是「键缺维度 / 维度齐全但写路径不推 state_version」两种形状的现场）
                r = client.post(
                    f"/api/projects/{project_id}/volumes",
                    json={"number": 1, "title": "smoke volume 1"},
                )
                _assert(
                    r.status_code == 201,
                    f"create volume status={r.status_code} body={r.text[:200]}",
                )
                volume_id = r.json()["volume_id"]
                r = client.post(
                    f"/api/projects/{project_id}/volumes/{volume_id}/assign",
                    json={"chapter_id": chapter2_id},
                )
                _assert(
                    r.status_code in (200, 201),
                    f"assign volume status={r.status_code} body={r.text[:200]}",
                )
                # 挂卷确实生效（该卷下确有 1 章）
                r = client.get(f"/api/projects/{project_id}/volumes")
                _assert(r.status_code == 200, f"list volumes status={r.status_code}")
                vols = {v.get("volume_id"): v for v in (r.json() or [])}
                _assert(volume_id in vols, f"volume {volume_id!r} 不在列表里：{list(vols)}")
                _assert(
                    vols[volume_id].get("chapter_count") == 1,
                    f"volume.chapter_count={vols[volume_id].get('chapter_count')!r} != 1（挂卷未生效）",
                )

                after_ids = _preview_tail_ids(chapter2_id)
                _assert(
                    not after_ids,
                    f"挂卷后第 2 章的装配预览里仍有前章尾段 {after_ids} ⇒ "
                    "同卷过滤未生效，或装配缓存键缺 volume_scope 维度（挂卷后命中了旧装配）",
                )
                print(
                    f"[smoke] OK volume assign -> re-assembly  "
                    f"(chapter2={chapter2_id}, volume={volume_id}, "
                    f"tail before/after={len(before_ids)}/{len(after_ids)})"
                )

                # 生产装配（生产命名空间）：挂卷后再跑一次 plan ⇒ 必须 COMPLETED
                payloads2 = _build_mock_payloads(chapter2_id, character_id)
                mocks2 = {
                    agent: [json.dumps(p, ensure_ascii=False) for p in ps]
                    for agent, ps in payloads2.items()
                }
                run2, elapsed2 = _run_step("plan", chapter2_id, mocks2)
                print(
                    f"[smoke] OK POST .../plan on chapter2 after volume assign  "
                    f"(run_id={run2['run_id']}, status={run2['status']}, {elapsed2:.1f}s)"
                )
            except (AssertionError, TimeoutError) as e:
                failures.append(f"volume assign re-assembly: {e}")

        # ---- (11) 状态同步巡检（DB 实体表 vs 快照 JSON 漂移）
        # 时机点：全部章节 commit 完成、10 组断言已跑、服务仍运行、临时 db 尚未删除。
        # check_state_sync 走只读 URI 模式打开 SQLite，与服务的 WAL 写连接不冲突。
        try:
            sync_proc = subprocess.run(
                [sys.executable, "-m", "scripts.check_state_sync", "--db", str(tmp_db), "--json"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            if sync_proc.returncode == 0:
                print("[state-sync] SYNC OK")
            elif sync_proc.returncode == 1:
                print("[state-sync] DRIFT detected on tmp_db", tmp_db)
                # F-6 收尾：子进程输出非 UTF-8（如父进程 -X utf8 而子进程 cp936）时
                # text=True reader 线程抛 UnicodeDecodeError 会使 stdout 保持 None，
                # 这里 errors="replace" 兜底 + or 链防空，保证真实漂移明细不被吞。
                print(
                    (sync_proc.stdout or sync_proc.stderr or "").rstrip()
                )
                failures.append(
                    "[state-sync] DRIFT detected (see check_state_sync output above)"
                )
            else:
                # exit=2：参数错误 / DB 文件不存在 / 脚本内部异常
                print(f"[state-sync] ERROR (check_state_sync exit={sync_proc.returncode})")
                if sync_proc.stdout:
                    print(sync_proc.stdout.rstrip())
                if sync_proc.stderr:
                    print(sync_proc.stderr.rstrip(), file=sys.stderr)
                failures.append(
                    f"[state-sync] ERROR (check_state_sync exit={sync_proc.returncode})"
                )
        except subprocess.TimeoutExpired:
            failures.append("[state-sync] ERROR (check_state_sync timeout >60s)")
        except Exception as exc:  # noqa: BLE001
            # 校验本身异常不掩盖原有结果，但要报错（退出码非 0）。
            failures.append(f"[state-sync] ERROR (invocation failed: {exc})")

        client.close()

        if failures:
            print("\n[smoke] FAIL")
            for f in failures:
                print(f"  - {f}")
            return 1
        print("\n[smoke] PASS  (PRD §110 全链路 10 组断言全绿 + 状态同步巡检 SYNC OK)")
        succeeded = True
        return 0

    finally:
        # 清理
        _kill_proc(proc)
        log_file.close()
        # 删临时 db（-wal/-shm 一并删）
        for ext in ("", "-wal", "-shm"):
            p = Path(str(tmp_db) + ext)
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        # 服务端日志只在失败/异常时保留（绿跑日志无参考价值，data/ 不落垃圾）
        if succeeded:
            try:
                log_path.unlink(missing_ok=True)
            except OSError:
                pass
        elif log_path.exists():
            print(f"[smoke] server log: {log_path}")


if __name__ == "__main__":
    raise SystemExit(run_smoke())
