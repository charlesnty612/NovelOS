// 显式项目路径 fail-closed 回归测试。
// 证明：(1) 显式无效路径 → failed 且不启动默认后端；(2) 无显式配置 → 候选自动检测并可启动。
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { join } from 'node:path';
import { createBackendManager } from './miniapps/novelos-workbench/miniapp/node/backend-manager.mjs';

let passed = 0; const lines = [];
async function test(name, fn) {
  try { await fn(); passed++; lines.push('PASS ' + name); }
  catch (e) { lines.push('FAIL ' + name + ' :: ' + (e && e.message)); throw e; }
}
const ROOT = 'D:/fake/novelos';
const BOGUS = 'D:/__novelos_invalid_path_for_acceptance__';
const PY = join(ROOT, '.venv', 'Scripts', 'python.exe');
function fakeExists(p) { return Promise.resolve(p === join(ROOT, 'packages', 'core', 'api', 'main.py') || p === PY); }
function harness(opts = {}) {
  const state = { spawns: [], probes: 0 };
  const mode = opts.probeMode || 'alwaysFalse';
  const probe = async () => { state.probes++; return mode === 'afterFirstTrue' ? state.probes > 1 : false; };
  const spawn = (cmd, args, o) => {
    state.spawns.push({ cmd, args, o });
    const c = new EventEmitter();
    c.pid = 7100 + state.spawns.length;
    c.exitCode = null; c.signalCode = null;
    c.stdout = new EventEmitter(); c.stderr = new EventEmitter();
    c.kill = () => { c.exitCode = 1; };
    return c;
  };
  const mgr = createBackendManager({
    probe, spawn, exists: fakeExists,
    env: opts.env || {}, configFile: null,
    defaultProjectRoot: opts.defaultProjectRoot || null,
    defaultPort: 18081, rootCandidates: opts.rootCandidates || [ROOT],
    logger: { info() {}, warn() {}, error() {} },
    startupTimeoutMs: 3000, probeIntervalMs: 20, initialProbeTimeoutMs: 10
  });
  return { mgr, state };
}

await test('显式不存在路径（setConfig）→ failed，原因含路径，spawn 0 次，不回退候选', async () => {
  const h = harness();
  await h.mgr.loadConfig();
  assert.equal(h.mgr.getConfig().explicit, false, '初始应自动检测，非显式');
  await h.mgr.setConfig({ projectRoot: BOGUS });
  assert.equal(h.mgr.getConfig().explicit, true, 'setConfig 后应标记显式');
  const st = await h.mgr.ensure();
  assert.equal(st.status, 'failed', JSON.stringify(st));
  assert.ok(st.reason.includes('配置的项目路径无效'), st.reason);
  assert.ok(st.reason.includes(BOGUS), st.reason);
  assert.equal(h.state.spawns.length, 0, '显式无效路径绝不能启动默认候选后端');
  assert.notEqual(st.projectRoot, ROOT, '不得回退到候选目录');
});

await test('环境变量显式无效路径 → failed 且不启动默认后端', async () => {
  const h = harness({ env: { NOVELOS_PROJECT_ROOT: BOGUS } });
  await h.mgr.loadConfig();
  assert.equal(h.mgr.getConfig().explicit, true);
  const st = await h.mgr.ensure();
  assert.equal(st.status, 'failed', JSON.stringify(st));
  assert.ok(st.reason.includes(BOGUS), st.reason);
  assert.equal(h.state.spawns.length, 0);
});

await test('无显式配置 → 候选自动检测并成功启动（source=miniapp）', async () => {
  const h = harness({ probeMode: 'afterFirstTrue' });
  await h.mgr.loadConfig();
  assert.equal(h.mgr.getConfig().explicit, false);
  assert.equal(h.mgr.getConfig().projectRoot, ROOT, '应自动检测到候选 ROOT');
  const st = await h.mgr.ensure();
  assert.equal(st.status, 'ready', JSON.stringify(st));
  assert.equal(st.source, 'miniapp', JSON.stringify(st));
  assert.equal(h.state.spawns.length, 1);
  assert.equal(h.state.spawns[0].cmd, PY);
});

await test('显式有效路径 → 正常启动，不误判为无效', async () => {
  const h = harness({ probeMode: 'afterFirstTrue' });
  await h.mgr.loadConfig();
  await h.mgr.setConfig({ projectRoot: ROOT });
  assert.equal(h.mgr.getConfig().explicit, true);
  const st = await h.mgr.ensure();
  assert.equal(st.status, 'ready', JSON.stringify(st));
  assert.equal(st.source, 'miniapp');
  assert.equal(h.state.spawns.length, 1);
});

console.log(lines.join('\n'));
console.log('RESULT ' + passed + '/' + lines.length + ' passed');
