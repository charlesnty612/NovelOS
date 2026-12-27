---
name: novelos
description: Use NovelOS v2 as a zero-LLM novel-writing memory engine, 5-layer context brief assembler, versioned manuscript store, FTS5 search tool, and live Web viewer. The Agent writes all prose with its OWN model — never calls any LLM inside NovelOS.
---

# NovelOS v2 — 外部 Agent 纯工具模式

**核心铁律：小说由你（当前 Agent）用自己的模型亲自构思、写正文、审改和总结。**
NovelOS v2 在 Agent 模式下是**零内置 LLM、零 API Key** 的本地工具层——它负责管设定、攒伏笔、拼高信噪比写作案头包、存稿留版本快照、全文检索、同步网页工作台和导出成稿。

**不要**调用 `/api/chapters/*/draft`、`/rewrite`、`/critique`、`/plan` 或 `/api/books/brainstorm`——那些端点只给人在浏览器里用内置 MiniMax-M4 时调用。

## 方式一：原生 MCP Server（推荐）

在你的 MCP 客户端配置中加入：

```json
{
  "mcpServers": {
    "novelos": {
      "command": "d:/zcodeproject/NovelOS/.venv/Scripts/python.exe",
      "args": ["-m", "novelos", "mcp"]
    }
  }
}
```

可用工具（全部直连 `data/novelos_v2.db`，零 LLM 调用，共 32 个）：
- 书与设定：`list_books`、`init_book`、`get_book_overview`、`update_book`、`upsert_character`、`upsert_lore`、`upsert_thread`、`upsert_volume`
- 章节与写作：`create_chapter`、`get_chapter`、`update_chapter_outline`、`reorder_chapters`、`get_chapter_brief`、`save_chapter_content`、`patch_chapter_content`、`analyze_chapter_craft`、`analyze_book_craft`、`save_chapter_critique`、`list_chapter_critiques`
- 全书工具、统计与备份：`find_in_book`、`replace_in_book`、`get_writing_stats`、`create_backup`
- 记忆、导入与导出：`commit_chapter_memory`、`search_book`、`list_chapter_versions`、`restore_chapter_version`、`import_manuscript`、`export_book`
- 选题与风向：`list_trends`、`upsert_trend`、`delete_trend`（外部 Agent 联网调研到近期爆款题材后，可直接写入用户的「选题工作台」供网页端一键碰撞和开书）

## 方式二：零依赖 CLI（直连 SQLite，无需启动 Web 服务）

用本技能自带的薄包装脚本 `skills/novelos/scripts/novelos_cli.py`（仅用 Python 标准库，自动调用项目 `.venv`）：

```bash
CLI="skills/novelos/scripts/novelos_cli.py"

# 1. 开新书（一次性原子建书 + 角色 + 设定 + 伏笔 + 初始章节）
python "$CLI" book init --file book_spec.json

# 2. 写某章前，一键拉取 5 层高信噪比写作案头包（Markdown，含上章 1200 字实文尾段）
python "$CLI" chapter brief 1 --book-id <book_id> --raw

# 3. 用你自己的模型写完正文落到临时文件，写入 NovelOS（自动快照旧版 + 同步 FTS5）
python "$CLI" chapter write 1 --book-id <book_id> --content-file ch1.txt --title "章名"

# 4. 局部精修（精确查找替换，自动留快照）
python "$CLI" chapter patch 1 --book-id <book_id> --find-file old.txt --replace-file new.txt

# 4.5 零 LLM 文风体检（AI 套话/PPT 断行/对白占比/超期伏笔/细纲缺席角色）
python "$CLI" chapter check 1 --book-id <book_id>

# 5. 回写结构化记忆（默认 direct 直接更新状态；加 --propose 存成待人工审核卡片）
python "$CLI" memory commit 1 --book-id <book_id> --file mem1.json

# 检索 / 导出
python "$CLI" search <book_id> "黑玉"
python "$CLI" export <book_id> --format md --out novel.md
```

## 每章标准 5 步闭环

1. **拉 brief**：调 `get_chapter_brief`（或 `chapter brief --raw`），完整读完铁律、文风样文、出场角色声音卡、相关设定、未完伏笔、前情摘要和**上一章实文尾段**。
2. **写正文**：用你自己的模型按 brief 直接写纯小说正文（遵守下面的手艺要求）。
3. **落稿与体检**：调 `save_chapter_content`（或 `chapter write --content-file`），严禁把长正文直接塞进命令行参数里（Windows 有长度限制）；落稿后立刻跑一次 `analyze_chapter_craft`（或 `chapter check`），修掉检出的 AI 套话、PPT 断行体或漏写的细纲角色。
4. **回写记忆**：写完立刻提炼本章客观发生的事实变化，调 `commit_chapter_memory`：
   ```json
   {
     "summary": "100-180字客观剧情摘要",
     "timeline_marker": "本章结束时的时间与地点",
     "character_updates": [{"name": "已有角色名", "current_state": "更新后的状态", "reason": "触发原因"}],
     "new_characters": [],
     "thread_updates": [{"title": "伏笔标题", "action": "new|advance|resolve|drop", "kind": "foreshadow", "description": "进展"}],
     "lore_updates": []
   }
   ```
   连续创作选 `mode: "direct"`；希望作者在 Web 右栏亲自勾选确认选 `mode: "propose"`。
5. **随时复查**：用 `search_book` 查前文细节，防止长篇写串设定或时间线。

## 长篇防滑坡铁律

- **正文 100% 纯文本**：严禁混入 `**加粗**`、`` `反引号` ``、`- 列表`、`# 标题` 等任何 Markdown 排版符号。
- **每章必过体检门禁**：落稿后立刻跑 `analyze_chapter_craft`（或 `chapter check`）；若 `craft_score < 85` 或检出 Markdown 残留 / 相邻重复句 / 偶发繁体漏字，**必须当场修完复检通过**再推进下一章。
- **阶段性全书审计与审读落库**：每写完 5 章或每卷收官，跑一次 `analyze_book_craft`（或 CLI `book audit <book_id>`）排查卷级字数缩水、叹号通胀与跨章口癖，并用 `save_chapter_critique` 为开篇/高潮/卷末等关键章沉淀审读记录，推进状态为 `revised` / `done`。

## 写作手艺提醒

- **镜头化叙事，拒绝对白/心理说明书**：禁「心中五味杂陈」「空气仿佛凝固」「眼眸中闪过一丝不易察觉的……」「嘴角勾起一抹意味深长的笑」「这一刻命运的齿轮开始转动」。
- **紧接前文**：第一段直接接上章实文尾段的时间、地点、动作和情绪余温，不瞬移、不复述。
- **活人对白**：严格贴合角色卡里的 `voice`，句句带立场或潜台词；连续纯对白不超过 4 轮必须垫动作或反应。
- **爽点给足正面镜头，章末留强钩子**：绝不鸡汤升华收尾，直接输出纯净正文。
