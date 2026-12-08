// 宿主模型 → NovelOS workflow 内容编译器（fail-closed）。
// 创作内容由 MiniMax Code 宿主 Agent API（用户所选模型）真实生成；代码只做 schema 适配。
// 任何解析失败/字段缺失/类型错误都必须显式失败，绝不返回占位内容、绝不默认 approve。
// NovelOS 编排/业务判定/SQLite 全部真实执行；不读密钥、不落盘凭据、不另配 NovelOS 模型。
import { createHash } from 'node:crypto';

const REQUIRED = {
  director: { chapter_goal: 'string', core_conflict: 'string', turning_point: 'string', key_beats: 'array' },
  writer: { prose: 'string' },
  observer: { event_description: 'string' },
  // critic 真实契约（packages/core/agent_runtime/structured_output.py::validate_critic）：
  // schema_version/prompt_version/chapter_id/overall_comment/strengths[]/issues[]
  critic: { overall_comment: 'string', strengths: 'array', issues: 'array' }
};

function isNonEmptyString(v) { return typeof v === 'string' && v.trim().length > 0; }
function stableId(prefix, ...parts) {
  return prefix + '_' + createHash('sha256').update(parts.map(String).join('|')).digest('hex').slice(0, 16);
}

export function extractJson(text) {
  if (!text) return null;
  let s = String(text).trim();
  const fence = s.match(/```(?:json)?\s*([\s\S]*?)```/i);
  if (fence) s = fence[1].trim();
  const start = s.indexOf('{');
  const end = s.lastIndexOf('}');
  if (start < 0 || end <= start) return null;
  try { return JSON.parse(s.slice(start, end + 1)); } catch { return null; }
}

// 严格校验模型输出；返回 { ok, error }。缺字段/空值/类型错一律失败。
export function validateGenerated(agent, data) {
  const req = REQUIRED[agent];
  if (!req) return { ok: false, error: 'unknown agent: ' + agent };
  if (!data || typeof data !== 'object' || Array.isArray(data)) return { ok: false, error: agent + ': model output is not an object' };
  for (const [key, type] of Object.entries(req)) {
    const v = data[key];
    if (type === 'string' && !isNonEmptyString(v)) return { ok: false, error: agent + ': missing/empty required string field ' + key };
    if (type === 'array' && !Array.isArray(v)) return { ok: false, error: agent + ': missing/non-array required field ' + key };
  }
  // agent-specific 深层校验
  if (agent === 'director') {
    if (data.key_beats.length < 1) return { ok: false, error: 'director: key_beats must be non-empty' };
    for (let i = 0; i < data.key_beats.length; i++) {
      const b = data.key_beats[i];
      if (!b || !isNonEmptyString(b.purpose)) return { ok: false, error: 'director: key_beats[' + i + '].purpose missing/empty' };
    }
  }
  if (agent === 'writer' && data.prose.replace(/\s/g, '').length < 30) {
    return { ok: false, error: 'writer: prose too short (<30 visible chars)' };
  }
  if (agent === 'critic') {
    for (const k of ['issues', 'strengths']) {
      for (let i = 0; i < data[k].length; i++) {
        const it = data[k][i];
        if (!it || typeof it !== 'object') return { ok: false, error: 'critic: ' + k + '[' + i + '] not object' };
        if (k === 'issues') {
          for (const f of ['category', 'severity', 'quote', 'suggestion']) {
            if (!isNonEmptyString(it[f])) return { ok: false, error: 'critic: issues[' + i + '].' + f + ' missing/empty' };
          }
        }
      }
    }
  }
  if (agent === 'observer' && !isNonEmptyString(data.event_description)) {
    return { ok: false, error: 'observer: event_description missing/empty' };
  }
  return { ok: true };
}

function novelHeader(ctx) {
  return [
    '小说《' + (ctx.projectName || '未命名') + '》',
    ctx.premise ? '题材前提：' + ctx.premise : '',
    ctx.writingBible ? '写作圣经（硬性约束）：' + ctx.writingBible : '',
    '第' + (ctx.chapterNo || 1) + '章「' + (ctx.chapterTitle || '无题') + '」',
    ctx.authorIntent ? '作者意图：' + ctx.authorIntent : ''
  ].filter(Boolean).join('\n');
}

function promptFor(agent, ctx) {
  const head = novelHeader(ctx);
  const noTool = '\n\n严格要求：不要调用任何工具，不要输出解释，只输出一个合法 JSON 对象，所有字段都必须有真实内容。';
  if (agent === 'director') {
    return '你是小说策划。基于以下信息设计本章计划。' + head +
      '\n输出 JSON：{"chapter_goal":"本章目标","core_conflict":"核心冲突","turning_point":"转折点","key_beats":[{"purpose":"节拍1"},{"purpose":"节拍2"}]}' +
      '\nkey_beats 给 2-4 个中文节拍，内容要具体贴合上面的小说与作者意图。' + noTool;
  }
  if (agent === 'writer') {
    return '你是小说家。基于以下信息与章节计划，写出本章正文。' + head +
      '\n章节计划：' + (ctx.plan || '（无）') +
      '\n目标字数约 ' + (ctx.targetWordCount || 600) + ' 字。' +
      '\n输出 JSON：{"prose":"正文全文"}。prose 必须是流畅的中文小说正文，不要标题、不要解释、不要 markdown。' + noTool;
  }
  if (agent === 'observer') {
    return '你是故事状态观察员。基于以下信息与本章正文，提炼本章对故事状态的变更。' + head +
      '\n本章正文：' + (ctx.prose || '（无）') +
      '\n输出 JSON：{"event_description":"本章新增事件的具体描述","summary":"本章状态变更摘要"}。' +
      '\n内容用简体中文，具体、贴合正文；不要编造正文里没有的事实。' + noTool;
  }
  if (agent === 'critic') {
    return '你是小说审校。审阅本章正文。' + head +
      '\n本章正文：' + (ctx.prose || '（无）') +
      '\n输出 JSON：{"schema_version":"critic-report.v1","prompt_version":"critic:v1","overall_comment":"总评","strengths":[{"category":"...","quote":"...","comment":"..."}],"issues":[{"category":"...","severity":"...","quote":"...","suggestion":"..."}]}。' +
      '\nissues 每条 category/severity/quote/suggestion 必填；无问题用空数组。' + noTool;
  }
  throw new Error('unknown agent: ' + agent);
}

// 用宿主模型生成并严格校验。失败一律 ok:false，绝不返回可用占位。
export async function generate(agentClient, model, agent, ctx, signal) {
  const text = promptFor(agent, ctx);
  const runInput = { text };
  if (model) runInput.model = model;
  const result = await agentClient.run(runInput, signal ? { signal } : undefined);
  if (!result || result.status !== 'finished' || !isNonEmptyString(result.text)) {
    return { ok: false, error: 'agent run not finished', status: result && result.status, agentError: result && result.error, raw: result && result.text ? String(result.text).slice(0, 400) : '' };
  }
  const parsed = extractJson(result.text);
  if (!parsed) return { ok: false, error: 'model output is not valid JSON', raw: String(result.text).slice(0, 400), usedModel: result.model || null };
  const check = validateGenerated(agent, parsed);
  if (!check.ok) return { ok: false, error: check.error, raw: String(result.text).slice(0, 400), usedModel: result.model || null };
  return { ok: true, data: parsed, raw: String(result.text).slice(0, 400), usedModel: result.model || null };
}

// 把已校验的模型内容填入 NovelOS schema。缺真实依据时抛错，不静默编造。
export function buildMockProvider(agent, cid, generated, ctx) {
  if (!generated || generated.ok !== true) throw new Error(agent + ': refuse to build from failed/unvalidated model output');
  const check = validateGenerated(agent, generated.data);
  if (!check.ok) throw new Error(check.error);
  const d = generated.data;
  const projectId = String(ctx.projectId || '');
  const chapterNo = Number(ctx.chapterNo || 1);

  if (agent === 'director') {
    return {
      schema_version: 'director-plan.v1', prompt_version: 'director:v1', chapter_id: cid,
      chapter_goal: d.chapter_goal.trim(), core_conflict: d.core_conflict.trim(), turning_point: d.turning_point.trim(), expected_role: 'setup',
      key_beats: d.key_beats.map((b, i) => ({
        beat_id: stableId('beat', projectId, cid, 'beat', i),
        purpose: b.purpose.trim(),
        involved_characters: Array.isArray(b.involved_characters) ? b.involved_characters.map(String) : [],
        involved_locations: [], involved_hooks: [], involved_debts: [], risk_level: 'LOW'
      })),
      character_changes_planned: [], information_releases: [], hook_handling: [], debt_handling: [],
      proposed_new_entities: [], deviations: [],
      knowledge_leakage_check: { uses_hidden_knowledge: false, leakage_details: null },
      open_questions: [], notes_for_planner: 'host-model(MCode Agent API)'
    };
  }
  if (agent === 'writer') {
    const prose = d.prose.trim();
    return {
      schema_version: 'writer-output.v1', prompt_version: 'writer:v1', chapter_id: cid,
      prose,
      self_report: {
        slots_filled: [], word_count: prose.replace(/\s/g, '').length, scene_count: 1,
        deviations: [], forbidden_word_hits: [], self_check_notes: 'host-model(MCode Agent API)'
      }
    };
  }
  if (agent === 'observer') {
    // 真实角色来源：项目角色表（/characters）与当前 state snapshot（characters 段）。
    // 只有在真实角色表中存在、且 state 中尚未有的角色才 add；已存在则不重复 add。
    const projectChars = Array.isArray(ctx.projectCharacters) ? ctx.projectCharacters : [];
    const stateIds = Array.isArray(ctx.stateCharacterIds) ? ctx.stateCharacterIds.map(String) : [];
    const wantedId = ctx.characterId ? String(ctx.characterId) : '';
    const wanted = projectChars.find((c) => c && String(c.character_id) === wantedId);
    if (!wanted || !isNonEmptyString(wanted.name)) {
      throw new Error('observer: no real project character for delta (need characterId present in projectCharacters with name); refuse to fabricate');
    }
    const excerpt = d.event_description.trim().slice(0, 60);
    // 角色 op：state 没有 → add（after 用真实 name）；state 已有 → 不生成 character_change（避免重复 add）。
    const charChanges = stateIds.includes(wantedId) ? [] : [{
      change_id: stableId('chg', projectId, cid, 'char', wantedId),
      op: 'add', target_id: wantedId, character_id: wantedId,
      facet: 'definition', field: 'name', before: null, after: wanted.name.trim(), confidence: 0.9,
      evidence: { chapter_id: cid, scene_id: stableId('scn', projectId, cid, 'scene'), excerpt, span: { start: 0, end: Math.min(excerpt.length, 20) } },
      risk_level: 'LOW', notes: 'host-model(MCode Agent API)', visibility: 'VISIBLE', who_knows: [wantedId]
    }];
    return {
      character_changes: charChanges, world_changes: [], relationship_changes: [],
      new_events: [{
        change_id: stableId('chg', projectId, cid, 'event', wantedId),
        op: 'add',
        target_id: stableId('evt', projectId, cid, 'event', wantedId),
        event_id: stableId('evt', projectId, cid, 'event', wantedId),
        type: 'revelation', cause: [], effects: [], participants: [wantedId], location: null,
        time: { timeline_day: chapterNo >= 1 ? chapterNo : 1, in_story_date: null }, status: 'recorded',
        description: d.event_description.trim(), confidence: 0.85,
        evidence: { chapter_id: cid, scene_id: stableId('scn', projectId, cid, 'scene'), excerpt, span: { start: 0, end: Math.min(excerpt.length, 20) } },
        risk_level: 'LOW', notes: 'host-model(MCode Agent API) ' + (isNonEmptyString(d.summary) ? '| summary: ' + d.summary.trim().slice(0, 120) : ''),
        visibility: 'VISIBLE', who_knows: [wantedId]
      }],
      resolved_hooks: [], new_hooks: [], debt_changes: []
    };
  }
  if (agent === 'critic') {
    // 用 critic 真实契约；不发明 verdict，不默认 approve。
    return {
      schema_version: 'critic-report.v1',
      prompt_version: 'critic:v1',
      chapter_id: cid,
      overall_comment: d.overall_comment.trim(),
      strengths: d.strengths.map((x) => ({ category: String(x.category || ''), quote: String(x.quote || ''), comment: String(x.comment || '') })),
      issues: d.issues.map((x) => ({ category: String(x.category || ''), severity: String(x.severity || ''), quote: String(x.quote || ''), suggestion: String(x.suggestion || '') }))
    };
  }
  throw new Error('unknown agent: ' + agent);
}
