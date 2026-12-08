// host-composer fail-closed 判别性回归测试（Node 24 直接跑 .mjs）。
// 覆盖：无效 JSON / 缺字段 / 空正文 / critic 契约 / observer 唯一性与角色状态。
import assert from 'node:assert/strict';
import { extractJson, validateGenerated, generate, buildMockProvider } from './miniapps/novelos-workbench/miniapp/node/host-composer.mjs';

let pass = 0;
const ok = (name) => { pass++; console.log('PASS ' + name); };
const FENCE = String.fromCharCode(96).repeat(3);

// ---- extractJson ----
assert.equal(extractJson('not json'), null);
assert.equal(extractJson(FENCE + 'json' + String.fromCharCode(10) + '{bad}' + String.fromCharCode(10) + FENCE), null);
assert.deepEqual(extractJson('前言 {"a":1} 后语'), { a: 1 });
ok('extractJson: 无效/ fence 坏 / 混合文本');

// ---- validateGenerated fail-closed ----
const cases = [
  ['director', null],
  ['director', { chapter_goal: 'x' }],
  ['director', { chapter_goal: 'x', core_conflict: 'y', turning_point: 'z', key_beats: [{ purpose: '' }] }],
  ['writer', { prose: '   ' }],
  ['writer', { prose: '短' }],
  ['observer', {}],
  ['critic', { overall_comment: 'x', strengths: [], issues: [{}] }],
  ['critic', { overall_comment: 'x', strengths: 'not-array', issues: [] }]
];
for (const [agent, data] of cases) {
  const r = validateGenerated(agent, data);
  assert.equal(r.ok, false, agent + ' should fail: ' + JSON.stringify(data));
}
ok('validateGenerated: 缺字段/空值/类型错一律 fail');

assert.equal(validateGenerated('writer', { prose: '这是一段足够长的小说正文内容，专门用来验证通过严格的长度与类型校验逻辑是否正常工作。' }).ok, true);
assert.equal(validateGenerated('director', { chapter_goal: '目标', core_conflict: '冲突', turning_point: '转折', key_beats: [{ purpose: '节拍1' }] }).ok, true);
assert.equal(validateGenerated('critic', { overall_comment: '总评', strengths: [], issues: [{ category: 'c', severity: 's', quote: 'q', suggestion: 'g' }] }).ok, true);
ok('validateGenerated: 合法样本通过');

// ---- generate: 模型返回坏 JSON 必须 ok:false ----
const badClient = { run: async () => ({ status: 'finished', text: '模型没有返回 JSON', model: { providerId: 'p', modelId: 'm' } }) };
for (const agent of ['director', 'writer', 'observer', 'critic']) {
  const g = await generate(badClient, null, agent, {}, null);
  assert.equal(g.ok, false, agent + ' generate should fail on non-JSON');
  assert.ok(g.error);
}
ok('generate: 非 JSON 输出全部 fail-closed');

const missingClient = { run: async () => ({ status: 'finished', text: '{"foo":"bar"}', model: null }) };
assert.equal((await generate(missingClient, null, 'writer', {}, null)).ok, false);
ok('generate: 合法 JSON 但缺字段 fail-closed');

const errClient = { run: async () => ({ status: 'error', error: { code: 'x', message: 'boom' } }) };
assert.equal((await generate(errClient, null, 'writer', {}, null)).ok, false);
ok('generate: run 非 finished fail-closed');

// ---- buildMockProvider: 拒绝未校验输入 ----
assert.throws(() => buildMockProvider('writer', 'c1', { ok: false }, {}), /refuse to build/);
assert.throws(() => buildMockProvider('writer', 'c1', { ok: true, data: { prose: '' } }, {}), /prose/);
ok('buildMockProvider: 拒绝失败/空占位');

// ---- critic: 不发明 verdict、不默认 approve ----
const criticGood = { ok: true, data: { overall_comment: '总评', strengths: [{ category: 'c', quote: 'q', comment: 'cm' }], issues: [] } };
const criticPayload = buildMockProvider('critic', 'c1', criticGood, {});
assert.equal(criticPayload.schema_version, 'critic-report.v1');
assert.equal('verdict' in criticPayload, false, 'critic 不应有 verdict 字段');
assert.equal(criticPayload.overall_comment, '总评');
ok('critic: 用真实契约，不发明 verdict/approve');

// ---- observer: 唯一 ID + 角色真实状态 ----
const obs = { ok: true, data: { event_description: '苏昀坠崖，古镜觉醒', summary: '血脉封印崩裂' } };
const ctx1 = { projectId: 'prj_A', chapterNo: 1, characterId: 'char_X', projectCharacters: [{ character_id: 'char_X', name: '苏昀' }], stateCharacterIds: [] };
const o1 = buildMockProvider('observer', 'ch_1', obs, ctx1);
assert.equal(o1.character_changes.length, 1, '角色不在 state → add');
assert.equal(o1.character_changes[0].after, '苏昀');
const ctx2 = { projectId: 'prj_A', chapterNo: 2, characterId: 'char_X', projectCharacters: [{ character_id: 'char_X', name: '苏昀' }], stateCharacterIds: ['char_X'] };
const o2 = buildMockProvider('observer', 'ch_2', obs, ctx2);
assert.equal(o2.character_changes.length, 0, '角色已在 state → 不重复 add');
assert.notEqual(o1.new_events[0].change_id, o2.new_events[0].change_id, '不同章 event change_id 必须不同');
assert.equal(o2.new_events[0].time.timeline_day, 2, 'timeline_day 用真实章节号');
assert.deepEqual(o2.new_events[0].participants, ['char_X']);
ok('observer: 唯一 ID / 角色 add 仅当不在 state / 无默认角色名');

assert.throws(() => buildMockProvider('observer', 'ch_3', obs, { projectId: 'p', chapterNo: 3, characterId: 'char_Z', projectCharacters: [], stateCharacterIds: [] }), /no real project character/);
ok('observer: 无真实角色 fail-closed，不编造苏昀');

// ---- 突变验证：若把空正文校验改成永假，测试必红 ----
const compPath = new URL('./miniapps/novelos-workbench/miniapp/node/host-composer.mjs', import.meta.url);
const { readFile, writeFile, rm } = await import('node:fs/promises');
const src = await readFile(compPath, 'utf8');
const anchor = "if (agent === 'writer' && data.prose.replace(/\\s/g, '').length < 30) {";
assert.ok(src.includes(anchor), '突变锚点存在');
const mutantPath = new URL('./miniapps/novelos-workbench/miniapp/node/host-composer.mutant.mjs', import.meta.url);
await writeFile(mutantPath, src.replace(anchor, 'if (false) {'));
try {
  const m = await import(mutantPath.href);
  const r = m.validateGenerated('writer', { prose: '短' });
  assert.equal(r.ok, true, '突变版应错误放过过短正文（否则测试无判别力）');
} finally { await rm(mutantPath, { force: true }); }
ok('突变验证: 去掉空正文校验后测试必红');

console.log('RESULT ' + pass + '/' + pass + ' passed');
