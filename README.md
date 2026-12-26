# NovelOS v2

简洁、以文学质量为先的**双模中文长篇小说写作台**。

> 当前默认主分支 `main` 为 **NovelOS v4.0.0**（基于 v2 双模极简架构持续打磨文学质量）；旧版 v1 已完整归档于 `archive/v1-legacy` 分支。

v2 砍掉了 v1 臃肿的多阶段审批流与槽位式 JSON 提示词，重构为 12 张核心 SQLite 表 + 五层高信噪比简报 + 两条正交的使用模式：

- **模式一：外部 Agent 纯工具模式（零内置 LLM / 零 API Key）**  
  当你用 Claude Code、Antigravity、OpenClaw 等外部 Agent 写小说时，**完全由 Agent 自带的模型负责构思、起草、改稿和总结**。NovelOS 只提供精准的工具层：书本圣经/角色/设定/伏笔存储、五层写作简报装配、章节版本化写入与补丁、FTS5 跨章检索、结构化记忆提交（直写或提议）、爆款选题读写和导出。
- **模式二：沉浸式三栏网页写作台（Built-in Copilot）**  
  在温暖纸面 / 深色工作室界面中直接创作，内置模型默认 **MiniMax (`MiniMax-M4`)**，支持**多厂商模型配置与右上角悬浮快切**、**可配置联网搜索（MiniMax / DeepSeek / Bocha / Tavily / Bing RSS）**、**选题工作台**、全链路 SSE 流式思考进度与取消、**实时生成速度（`字/s`、`tok/s`、`gen_tok/s`、`TTFT`）与 Token 用量统计（单次明细 + 全书累计）**、划词 AI 精修对比应用、毒舌主编审读与记忆提议审核。

两种模式共用同一份本地 SQLite 数据库：`data/novelos_v2.db`。

## 快速开始

### 1. 启动网页写作台

```powershell
# 构建前端（首次或前端改动后）
cd apps\web; npm run build; cd ..\..

# 启动本地服务（默认托管前端构建产物：http://127.0.0.1:18081）
.venv\Scripts\python.exe -m novelos serve
```

> 默认自动读取仓库根目录 `secrets.json` 中的 MiniMax 密钥（不会打印或返回明文）；也可在网页右上角「模型设置」中手动配置 OpenAI 兼容或 Anthropic 模型。

### 2. 外部 Agent 接入（零内置 LLM）

#### 方式 A：原生 stdio MCP Server（22 个工具）

在 Agent 客户端的 MCP 配置中添加：

```json
{
  "mcpServers": {
    "novelos": {
      "command": ".venv/Scripts/python.exe",
      "args": ["-m", "novelos", "mcp"]
    }
  }
}
```

#### 方式 B：Agent Skill / 零依赖 CLI

参阅 [`skills/novelos/SKILL.md`](skills/novelos/SKILL.md)，或直接运行：

```powershell
.venv\Scripts\python.exe skills/novelos/scripts/novelos_cli.py book list
.venv\Scripts\python.exe skills/novelos/scripts/novelos_cli.py chapter brief 1 --book-id <book_id> --raw
.venv\Scripts\python.exe skills/novelos/scripts/novelos_cli.py chapter write 1 --book-id <book_id> --content-file ch1.txt
.venv\Scripts\python.exe skills/novelos/scripts/novelos_cli.py chapter patch 1 --book-id <book_id> --find-file old.txt --replace-file new.txt
.venv\Scripts\python.exe skills/novelos/scripts/novelos_cli.py memory commit 1 --book-id <book_id> --file mem.json --propose
```

外部 Agent 使用 `--propose` 提交的记忆变化会出现在网页右侧「记忆同步」中供人工勾选审核；使用网页右上角「刷新同步」（或切回浏览器窗口）即可看到最新改动。

## 核心设计

- **零 LLM 文风体检与审读一键改稿闭环**（`novelos/craft.py`）：实时检测 AI 套话（点击可跳转定位）、PPT 断行体节奏、对白占比、句式拐杖、细纲缺席角色与超期伏笔；毒舌主编审读后可勾选问题一键触发保底定向改稿（`mode="revise"`，自动快照原稿），并内置「编辑 / 试读」中文成书排版模式。
- **选题工作台**（`novelos/trends.py`、`novelos/websearch.py`）：以「金手指 + 小说题材」结构化展示爆款雷达，支持男频 / 女频 / 综合分频联网刷新（可配 MiniMax / DeepSeek / Bocha / Tavily / Bing RSS）、换一批、双向衍生探索与 AI 混搭碰撞器，也支持外部 Agent 直接投喂选题。
- **多厂商模型与悬浮快切**：支持在设置中维护多个厂商配置（OpenAI 兼容 / Anthropic），并通过网页右上角悬浮下拉菜单一键切换当前厂商、模型与思考强度。
- **五层高信噪比简报**（`novelos/context.py`）：书本铁律 → 文风样文锚点 → 出场角色语气卡 → 关键词触发设定与未完伏笔 → 早期脉络 / 近期 5 章摘要 / 跨章 FTS 召回 / **上一章实文尾段（1,200 字，永不裁剪）**。
- **速度与用量可视化**：网页端流式起草/续写/改写时实时显示思考耗时与已思考字数，出字后实时显示 `字/s` 与 `TTFT`，完成后展示 `tok/s`、`gen_tok/s`、输入/输出(含思考)/合计 Token，顶部可展开全书累计用量与最近 20 次调用明细。
- **数据安全**：`data/novelos_v2.db` 与旧版 `data/novelos.db` 完全隔离，章节每次 AI 覆盖、补丁或恢复都会自动保留版本快照。

## 验证命令

```powershell
.venv\Scripts\python.exe -m ruff check novelos skills tests
.venv\Scripts\python.exe -m pytest -q
cd apps\web; npx tsc -b; npx vitest run; npm run build
```
