// 可复跑的宿主模型全链路验证报告脚本。
// 用途：读取 Mini App 脱敏审计日志 + 查询真实 NovelOS 后端，生成结构化验收报告。
// 驱动模型调用需通过 Mini App 页面（宿主 Agent API 通道）；本脚本负责验证与报告。
// 用法：node _verify_hostmodel_chain.mjs <auditJsonlPath> <backendBase> <projectId>
// 退出码 0=全部断言通过，1=失败。
import { readFile } from 'node:fs/promises';

const [, , auditPath, backendBase, projectId] = process.argv;
if (!auditPath || !backendBase || !projectId) { console.error('usage: node _verify_hostmodel_chain.mjs <auditJsonlPath> <backendBase> <projectId>'); process.exit(2); }
const results = [];
const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail: detail || null }); console.log((ok ? 'PASS ' : 'FAIL ') + name + (detail !== undefined ? ' :: ' + JSON.stringify(detail) : '')); };

const audit = (await readFile(auditPath, 'utf8')).split('\n').filter(Boolean).map(l => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
check('审计日志非空', audit.length > 0, { lines: audit.length });

const text = JSON.stringify(audit);
check('审计日志脱敏（无密钥/token）', !/sk-|api[_-]?key|Bearer|token/i.test(text), { hasSecret: /sk-|api[_-]?key|Bearer|token/i.test(text) });

const starts = audit.filter(e => e.event === 'host_workflow_started');
const byChapter = {};
for (const e of starts) { (byChapter[e.chapterId] = byChapter[e.chapterId] || []).push(e); }
const chapters = Object.keys(byChapter);
check('至少两章都有宿主模型调用', chapters.length >= 2, { chapters: chapters.length });

const expectedActions = ['plan', 'write', 'review', 'commit'];
for (const cid of chapters) {
  const steps = byChapter[cid];
  const actions = steps.map(s => s.action);
  const complete = expectedActions.every(a => actions.includes(a));
  check('章 ' + cid + ' 四步齐全', complete, { actions });
  const models = new Set(steps.map(s => s.model && s.model.modelId).filter(Boolean));
  check('章 ' + cid + ' 使用同一 MCode 已配置模型', models.size === 1, { models: Array.from(models) });
  const criticStep = steps.find(s => s.action === 'review');
  if (criticStep) check('章 ' + cid + ' critic 用真实契约字段', Array.isArray(criticStep.generatedKeys) && criticStep.generatedKeys.includes('overall_comment') && !criticStep.generatedKeys.includes('verdict'), { keys: criticStep.generatedKeys });
}

// 不同章的 runId 应互不重复
const runIds = starts.map(s => s.runId).filter(Boolean);
check('所有 runId 唯一', new Set(runIds).size === runIds.length, { count: runIds.length, unique: new Set(runIds).size });

// 查询真实后端：章节状态与 state 版本演进
const api = async (p) => { const r = await fetch(backendBase + p); return { status: r.status, body: await r.json() }; };
const stateRes = await api('/api/projects/' + projectId + '/state');
check('真实后端 state 可读', stateRes.status === 200 && typeof stateRes.body.state_version === 'number', { status: stateRes.status, version: stateRes.body.state_version });

let allCommitted = true;
const statuses = {};
for (const cid of chapters) {
  const chRes = await api('/api/chapters/' + cid);
  statuses[cid] = chRes.body && chRes.body.status;
  if (statuses[cid] !== 'COMMITTED') allCommitted = false;
}
check('所有章 COMMITTED', allCommitted, { statuses });

const passed = results.filter(r => r.ok).length;
console.log('RESULT ' + passed + '/' + results.length + ' passed');
process.exitCode = passed === results.length ? 0 : 1;
