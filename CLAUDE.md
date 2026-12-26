# CLAUDE.md — NovelOS v2 上手指南

NovelOS v2 是为「写出好看的小说」和「外部 Agent 零内置 LLM 共写」重构的双模写作系统（默认主分支 `main`，旧版 v1 已归档至 `archive/v1-legacy`）。

## 架构与模块落点

| 路径 | 职责 |
|---|---|
| `novelos/config.py` | 默认路径（`data/novelos_v2.db`）、MiniMax-M4 默认配置、安全的 `secrets.json` 密钥解析与脱敏 |
| `novelos/db.py` | 12 张核心表 + `chapters_fts` FTS5 索引（含中文 2-gram 回退召回）、版本快照、记忆提议与原子提交、多厂商配置（`llm_profiles`）、联网搜索配置（`search_settings`）、选题库（`trend_topics`）与用量统计 |
| `novelos/context.py` | 零 LLM 五层高信噪比 Markdown 简报装配（书本铁律 / 文风样文 / 角色语气卡 / 触发设定与未完伏笔 / 上章实文尾段与跨章召回） |
| `novelos/prompts.py` | 去 AI 腔的精炼文学写作/续写/6 板块细纲/划词改写/毒舌审读/记忆提炼提示词 |
| `novelos/llm.py` | OpenAI 兼容与 Anthropic 流式客户端，`ThinkStreamFilter` 剥离思考过程，输出 `tok/s` / `gen_tok/s` / `TTFT` / Token 明细 |
| `novelos/writer.py` | 仅供 Web 工作台调用的内置 Copilot 编排（开书企划、细纲、流式起草/续写、划词改写、审读、记忆提炼） |
| `novelos/trends.py` | 爆款题材种子与分频（男频/女频/综合）联网风向雷达 |
| `novelos/websearch.py` | 可配置联网搜索（MiniMax / DeepSeek / Bocha / Tavily / Bing RSS） |
| `novelos/craft.py` | 零 LLM 文学体检（AI 套话逐字定位、PPT 断行节奏、对白占比、套路句密度、细纲缺席角色与超期伏笔预警） |
| `novelos/mcp_server.py` | 纯标准库 JSON-RPC 2.0 stdio MCP Server（22 个零 LLM 工具，永不 import `novelos.llm`） |
| `novelos/cli.py` | 直连 SQLite 的零 LLM CLI + `serve` / `mcp` 启动入口 |
| `novelos/api.py` | FastAPI 服务端（零 LLM 工具路由 + SSE Copilot 路由 + `apps/web/dist` 静态托管） |
| `skills/novelos/` | 外部 Agent 可直接加载的 `SKILL.md` 与 `scripts/novelos_cli.py` |
| `apps/web/src/` | 沉浸式三栏 React 工作台（`LibraryView` / `TopicStudioView` / `TrendCard` / `DerivePanel` / `LeftSidebar` / `EditorPane` / `CopilotPane` / `MetricsBar` / `UsagePopover` / `ModelQuickMenu` / `SettingsModal`） |

## 常用开发与验证命令

```powershell
# 后端代码检查与测试
.venv\Scripts\python.exe -m ruff check novelos skills tests
.venv\Scripts\python.exe -m pytest -q

# 前端类型检查、单测与构建
cd apps\web; npx tsc -b; npx vitest run; npm run build

# 启动服务 / 前端开发
.venv\Scripts\python.exe -m novelos serve
cd apps\web; npm run dev

# 外部 Agent stdio MCP
.venv\Scripts\python.exe -m novelos mcp
```

## 工作纪律

1. 改动前先确认目标在 `novelos/`、`skills/`、`apps/web/src/`、`tests/` 内；不要触碰 `data/novelos.db`、`secrets.json`、`.worktrees/` 或 `archive/v1-legacy`。
2. `novelos/mcp_server.py` 与 `novelos/craft.py` 必须保持零 LLM 依赖（外部 Agent 用自身模型写作）。
3. 所有内置 LLM 调用保持 `max_tokens >= 16384`，并记录 `metrics`（`ttft_ms`、`tokens_per_sec`、`reasoning_tokens`）到 `usage_logs`。
4. 网页端展示速度/用量时优先使用后端流式 `done.metrics` 与 `/api/books/{id}/usage`。
