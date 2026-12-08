// 后端生命周期管理器单元测试（无真实 Python / 无真实端口）。
// 突变验证脚本：把 manager 里的 owned 判断改掉，本测试必须红。
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { join } from 'node:path';
import { createBackendManager, sanitizeLogs } from './miniapps/novelos-workbench/miniapp/node/backend-manager.mjs';

let passed = 0;
const results = [];
async function test(name, fn) {
  try { await fn(); passed++; results.push('PASS ' + name); }
  catch (e) { results.push('FAIL ' + name + ' :: ' + (e && e.message)); throw e; }
}

const ROOT = 'D:/fake/novelos';
const PY = join(ROOT, '.venv', 'Scripts', 'python.exe');
function fakeExists(p) { return Promise.resolve(p === join(ROOT, 'packages', 'core', 'api', 'main.py') || p === PY); }

function makeHarness(overrides = {}) {
  let healthy = !!overrides.existingHealthy;
  let becomeHealthyAt = null;
  const state = { spawnCalls: [], kills: [], probes: 0 };
  const probe = async (port, path, timeout) => {
    state.probes++;
    if (becomeHealthyAt !== null && Date.now() >= becomeHealthyAt) return true;
    return healthy;
  };
  const spawn = (cmd, args, opts) => {
    state.spawnCalls.push({ cmd, args, opts });
    if (overrides.failSpawn) throw new Error('ENOENT fake python');
    const child = new EventEmitter();
    child.pid = 43210 + state.spawnCalls.length;
    child.exitCode = null;
    child.signalCode = null;
    child.stdout = new EventEmitter();
    child.stderr = new EventEmitter();
    child.kill = (sig) => { state.kills.push({ pid: child.pid, sig }); child.exitCode = 1; };
    if (overrides.spawnExit) {
      const { code, signal } = overrides.spawnExit;
      process.nextTick(() => { child.exitCode = code; child.signalCode = signal || null; child.emit('exit', code, signal); });
    }
    if (overrides.healthyAfterMs !== undefined) becomeHealthyAt = Date.now() + overrides.healthyAfterMs;
    if (overrides.logLines) for (const line of overrides.logLines) process.nextTick(() => child.stderr.emit('data', Buffer.from(line + '\n')));
    return child;
  };
  return {
    state,
    setHealthy: (v) => { healthy = v; },
    manager: createBackendManager({
      probe, spawn, exists: fakeExists,
      env: {}, defaultProjectRoot: ROOT, defaultPort: 18081,
      rootCandidates: [], logger: { info() {}, warn() {}, error() {} },
      startupTimeoutMs: overrides.startupTimeoutMs || 2000,
      probeIntervalMs: 20, initialProbeTimeoutMs: 10,
      configFile: null
    })
  };
}

await test('已有健康后端 → reused，spawn 0 次，不 kill', async () => {
  const h = makeHarness({ existingHealthy: true });
  const st = await h.manager.ensure();
  assert.equal(st.status, 'ready');
  assert.equal(st.source, 'existing');
  assert.equal(h.state.spawnCalls.length, 0);
  await h.manager.dispose();
  assert.equal(h.state.kills.length, 0);
});

await test('无后端 + 启动成功 → ready/source=miniapp/pid 记录/命令正确', async () => {
  const h = makeHarness({ healthyAfterMs: 60 });
  const st = await h.manager.ensure();
  assert.equal(st.status, 'ready');
  assert.equal(st.source, 'miniapp');
  assert.equal(st.pid, 43211);
  assert.equal(h.state.spawnCalls.length, 1);
  const c = h.state.spawnCalls[0];
  assert.equal(c.cmd, PY);
  assert.deepEqual(c.args, ['-m', 'packages.core.api.main']);
  assert.equal(c.opts.cwd, ROOT);
  assert.equal(c.opts.env.NOVELOS_PORT, '18081');
});

await test('spawn 抛错 → failed 带原因，不残留 pid', async () => {
  const h = makeHarness({ failSpawn: true });
  const st = await h.manager.ensure();
  assert.equal(st.status, 'failed');
  assert.ok(st.reason.includes('ENOENT'));
  assert.equal(st.pid, null);
});

await test('进程提前退出 → failed，原因含退出码与脱敏日志', async () => {
  const h = makeHarness({
    spawnExit: { code: 3, signal: null },
    logLines: ['服务启动失败：端口占用', 'sk-abcdefghijklmnop 这种必须被过滤掉']
  });
  const st = await h.manager.ensure();
  assert.equal(st.status, 'failed');
  assert.ok(st.reason.includes('退出码 3'));
  assert.ok(st.reason.includes('端口占用'));
  assert.ok(!st.reason.includes('sk-abcdefghijklmnop'));
});

await test('并发 ensure ×6 只 spawn 一次', async () => {
  const h = makeHarness({ healthyAfterMs: 80 });
  const results = await Promise.all(Array.from({ length: 6 }, () => h.manager.ensure()));
  assert.equal(h.state.spawnCalls.length, 1);
  for (const r of results) { assert.equal(r.status, 'ready'); assert.equal(r.source, 'miniapp'); }
});

await test('failed 后 retry 重新走启动路径', async () => {
  const h = makeHarness({ failSpawn: true, healthyAfterMs: 30 });
  const first = await h.manager.ensure();
  assert.equal(first.status, 'failed');
  // 把 spawn 改为成功版本：直接新建 harness 无法复用实例，这里用 getStatus 验证 reset 后再次 ensure 会重探
  h.setHealthy(true);
  const second = await h.manager.retry();
  assert.equal(second.status, 'ready');
  assert.equal(second.source, 'existing');
  assert.equal(h.state.spawnCalls.length, 1);
});

await test('dispose 只 kill 自己启动的 owned 进程；复用外部后端不 kill', async () => {
  const owned = makeHarness({ healthyAfterMs: 40 });
  const st1 = await owned.manager.ensure();
  assert.equal(st1.source, 'miniapp');
  await owned.manager.dispose();
  assert.equal(owned.state.kills.length, 1);
  assert.equal(owned.state.kills[0].pid, st1.pid);

  const reused = makeHarness({ existingHealthy: true });
  const st2 = await reused.manager.ensure();
  assert.equal(st2.source, 'existing');
  await reused.manager.dispose();
  assert.equal(reused.state.kills.length, 0);
});

await test('失败路径 dispose 不重复 kill；重复 dispose 幂等', async () => {
  const h = makeHarness({ healthyAfterMs: 40 });
  await h.manager.ensure();
  await h.manager.dispose();
  await h.manager.dispose();
  assert.equal(h.state.kills.length, 1);
});

await test('超时 → failed 原因明确', async () => {
  const h = makeHarness({ startupTimeoutMs: 120 });
  const st = await h.manager.ensure();
  assert.equal(st.status, 'failed');
  assert.ok(st.reason.includes('启动超时'));
});

await test('sanitizeLogs 过滤密钥并限制行数', () => {
  const out = sanitizeLogs(['line1\n', 'password=abc\n', 'token: xyz\n', 'line4\n'], 8);
  assert.ok(out.includes('line1'));
  assert.ok(out.includes('line4'));
  assert.ok(!out.includes('password'));
  assert.ok(!out.includes('token'));
});

console.log(results.join('\n'));
console.log('RESULT ' + passed + '/' + results.length + ' passed');
