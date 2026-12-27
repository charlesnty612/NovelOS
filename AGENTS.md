# NovelOS v2 项目记忆（AGENTS.md）

NovelOS v2 是极简重构的**双模中文长篇小说写作台**（取代臃肿的 v1 多阶段审批流）：

1. **外部 Agent 纯工具模式（零内置 LLM / 零 API Key）**：外部 Agent（Claude Code / Antigravity / OpenClaw 等）用**自身模型**构思、起草、改稿和总结，仅通过 stdio MCP Server（`python -m novelos mcp`）、直连 CLI（`python -m novelos`）或 Agent Skill（`skills/novelos/SKILL.md`）读写 SQLite 工具库。
2. **沉浸式网页写作台（Built-in Copilot）**：三栏 React + FastAPI 写作台与**选题工作台**，内置模型默认 **MiniMax (`MiniMax-M4`)**，支持多厂商配置与右上角悬浮快切、可配置联网搜索（MiniMax / DeepSeek / Bocha / Tavily / Bing RSS）、实时流式思考进度与取消、`tok/s` / `字/s` / `TTFT` 速度与 Token 用量统计、升级版零 LLM 文风体检与全书卷级漂移审计（`craft.py`，检测 Markdown 残留、叹号过载、相邻重复短语、高频口癖、偶发繁体漏字）、Brief 近期质量纠偏提醒（`context.py`）、窄屏抽屉式侧栏、试读排版模式、划词精修、毒舌审读落库与历史切换、一键定向改稿（`mode="revise"`）及段内字词级高亮 Diff 精细采纳、分卷与卷级摘要、章节重排与插章、角色时点状态快照、TXT/MD 旧稿导入与一键 AI 逆向建档（`bootstrap-memory`）、全书检索与批量替换（`Ctrl+Shift+F`）、日更统计热力图与 SQLite WAL 在线自动备份、Word (`.docx`) 导出与记忆同步。

两套模式共用同一份 SQLite WAL 数据库：`data/novelos_v2.db`。

## 关键约定与安全边界

- **必用解释器**：`.venv/Scripts/python.exe`（Windows / PowerShell 5.1）。
- **数据库隔离**：v2 默认库是 `data/novelos_v2.db`；严禁读写、迁移或删除 v1 旧库 `data/novelos.db`。
- **敏感信息**：`secrets.json` 仅供 `novelos/config.py::resolve_api_key` 运行时读取，严禁打印、记录或提交明文密钥；API / CLI 对外输出一律经 `mask_settings()` 脱敏。
- **保留目录**：`main` 为当前 v2 主分支；不要触碰 `archive/v1-legacy` 分支、`.worktrees/`、`.claude/`、`.venv/`、`apps/web/node_modules/`。
- **零额外依赖**：保持 Python 仅用 `.venv` 既有依赖（MCP Server 为纯标准库 JSON-RPC 2.0，共 32 个工具），前端仅用 `apps/web/package.json` 既有依赖。
- **MiniMax-M4 特性**：强制自适应思考，不可传 `thinking: disabled`；默认 `reasoning_effort="low"` 且所有调用 `max_tokens >= 16384`，流式输出通过 `ThinkStreamFilter` 分离 `reasoning_content` 与 `<think>` 标签。
- **文学写作准则**：所有简报装配（`novelos/context.py`）保留 5 层高信噪比结构，**上一章实文尾段（1,200 字）与本章细纲绝不裁剪**；`novelos/mcp_server.py` 永不 import `novelos.llm`。

## 常用命令

```powershell
# 启动网页写作台（默认 http://127.0.0.1:18081）
.venv\Scripts\python.exe -m novelos serve

# 启动外部 Agent 原生 stdio MCP Server（零内置 LLM）
.venv\Scripts\python.exe -m novelos mcp

# 校验与测试（提交前必跑）
.venv\Scripts\python.exe -m ruff check novelos skills tests
.venv\Scripts\python.exe -m pytest -q
cd apps\web; npx tsc -b; npx vitest run; npm run build
```

## 目录速览

- `novelos/`：`config.py` / `db.py` / `db_settings.py` / `db_trends.py` / `longform.py` / `importers.py` / `workspace_tools.py` / `context.py` / `craft.py` / `prompts.py` / `llm.py` / `writer.py` / `trends.py` / `websearch.py` / `export.py` / `api.py` / `api_workspace.py` / `cli.py` / `mcp_server.py`
- `skills/novelos/`：`SKILL.md` + 零依赖 CLI 包装脚本 `scripts/novelos_cli.py`
- `apps/web/`：React 18 + TypeScript + Vite 沉浸式三栏工作台
- `tests/`：数据库/工具、五层简报、LLM/Copilot、API/CLI/MCP 测试
