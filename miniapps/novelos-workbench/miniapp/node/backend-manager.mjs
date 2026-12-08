// NovelOS FastAPI 生命周期管理器。
// 原则：复用已有健康后端；只在未运行时用项目 .venv Python 启动；只清理自己启动的进程。
// 宿主只管理入口 Node 进程——子进程必须在 dispose 中自行清理（官方安全模型）。
// 依赖可注入，便于单元测试覆盖探活/启动/失败/重试/并发/清理，不依赖真实 Python。
import { spawn as nodeSpawn } from 'node:child_process';
import { request as nodeRequest } from 'node:http';
import { access, readFile, writeFile, mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { homedir, platform } from 'node:os';

const DEFAULT_ROOT_CANDIDATES = [
  'd:/zcodeproject/novelos',
  join(homedir(), 'zcodeproject', 'novelos'),
  join(homedir(), 'novelos'),
  '/workspace/novelos'
];

function pythonCandidates(root) {
  return platform() === 'win32'
    ? [join(root, '.venv', 'Scripts', 'python.exe'), join(root, '.venv', 'python.exe')]
    : [join(root, '.venv', 'bin', 'python'), join(root, 'bin', 'python')];
}

async function fileExists(p) {
  try { await access(p); return true; } catch { return false; }
}

export async function detectProjectRoot(explicit, candidates = DEFAULT_ROOT_CANDIDATES, exists = fileExists) {
  const list = [];
  if (explicit && typeof explicit === 'string') list.push(explicit);
  for (const c of candidates) if (c && !list.includes(c)) list.push(c);
  for (const root of list) {
    if (await exists(join(root, 'packages', 'core', 'api', 'main.py'))) return root;
  }
  return null;
}

export async function detectPython(root, exists = fileExists) {
  if (!root) return null;
  for (const p of pythonCandidates(root)) if (await exists(p)) return p;
  return null;
}

export function defaultProbe(port, healthPath = '/api/health', timeoutMs = 2500, requestFn = nodeRequest) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    let req;
    try {
      req = requestFn({ hostname: '127.0.0.1', port, path: healthPath, method: 'GET', timeout: timeoutMs }, (res) => {
        res.resume();
        finish(res.statusCode === 200);
      });
    } catch { finish(false); return; }
    req.on('timeout', () => { req.destroy(); finish(false); });
    req.on('error', () => finish(false));
    req.end();
  });
}

function delay(ms) { return new Promise((r) => setTimeout(r, ms)); }

// 日志脱敏：过滤疑似密钥行，截断长行，只保留尾部。
export function sanitizeLogs(chunks, maxLines = 8) {
  return String(chunks.join(''))
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean)
    .filter((l) => !/(api[_-]?key|secret|pass(word)?|token|authorization|bearer|sk-[a-z0-9])/i.test(l))
    .slice(-maxLines)
    .map((l) => l.slice(0, 200))
    .join(' | ')
    .slice(0, 1200);
}

function initialState(config) {
  return {
    status: 'idle', source: null, pid: null,
    projectRoot: config.projectRoot || null, python: null,
    port: config.port, reason: null, attempts: 0, startedAt: null
  };
}

/**
 * @param {object} [opts]
 * @param {Function} [opts.spawn] 注入 spawn（测试用）
 * @param {Function} [opts.probe] 注入探活函数 (port,path,timeoutMs)=>Promise<boolean>
 * @param {object} [opts.logger]
 * @param {string|null} [opts.configFile] dataDir/backend-config.json
 * @param {object} [opts.env] 子进程继承环境
 * @param {string|null} [opts.defaultProjectRoot]
 * @param {number} [opts.defaultPort]
 * @param {number} [opts.startupTimeoutMs]
 */
export function createBackendManager(opts = {}) {
  const {
    spawn = nodeSpawn,
    probe = defaultProbe,
    logger = { info() {}, warn() {}, error() {} },
    configFile = null,
    env = process.env,
    defaultProjectRoot = null,
    defaultPort = 18081,
    healthPath = '/api/health',
    startupTimeoutMs = 60000,
    probeIntervalMs = 600,
    initialProbeTimeoutMs = 2500,
    rootCandidates = DEFAULT_ROOT_CANDIDATES,
    exists = fileExists
  } = opts;

  let config = { projectRoot: defaultProjectRoot || null, port: Number(defaultPort) || 18081 };
  let state = initialState(config);
  let startingPromise = null;
  let child = null;
  let childOwned = false;
  let disposed = false;
  // 是否由用户显式配置项目路径（UI 保存 / 环境变量）。显式配置无效时必须 fail-closed，
  // 不能回退到默认候选——否则用户填错路径会误用默认数据库。
  let explicitRoot = false;

  async function loadConfig() {
    try {
      if (configFile) {
        const saved = JSON.parse(await readFile(configFile, 'utf8'));
        if (saved && typeof saved.projectRoot === 'string' && saved.projectRoot.trim()) {
          config.projectRoot = saved.projectRoot.trim();
          explicitRoot = true;
        }
        if (saved && saved.port) config.port = Number(saved.port) || config.port;
      }
    } catch { /* no saved config */ }
    if (env.NOVELOS_PROJECT_ROOT) {
      config.projectRoot = String(env.NOVELOS_PROJECT_ROOT);
      explicitRoot = true;
    }
    if (env.NOVELOS_PORT) config.port = Number(env.NOVELOS_PORT) || config.port;
    if (!config.projectRoot) {
      config.projectRoot = await detectProjectRoot(null, rootCandidates, exists);
      explicitRoot = false;
    }
    state.projectRoot = config.projectRoot;
    state.port = config.port;
    return getConfig();
  }

  function getConfig() {
    return {
      projectRoot: config.projectRoot,
      port: config.port,
      python: state.python,
      detected: !!config.projectRoot,
      explicit: explicitRoot
    };
  }

  function getStatus() {
    return { ...state, config: getConfig() };
  }

  async function setConfig(next) {
    if (disposed) return getStatus();
    const patch = next && typeof next === 'object' ? next : {};
    if (typeof patch.projectRoot === 'string' && patch.projectRoot.trim()) {
      config.projectRoot = patch.projectRoot.trim();
      explicitRoot = true;
    }
    if (patch.port !== undefined && patch.port !== null) config.port = Number(patch.port) || config.port;
    if (configFile) {
      await mkdir(dirname(configFile), { recursive: true });
      await writeFile(configFile, JSON.stringify({ projectRoot: config.projectRoot, port: config.port }), 'utf8');
    }
    await killOwnedChild();
    startingPromise = null;
    state = initialState(config);
    return getStatus();
  }

  function resetToIdle() {
    const attempts = state.attempts;
    state = initialState(config);
    state.attempts = attempts;
  }

  function fail(reason) {
    void killOwnedChild();
    state.status = 'failed';
    state.source = null;
    state.pid = null;
    state.reason = String(reason || '未知错误').slice(0, 2000);
    logger.warn('novelos.backend.start_failed', { reason: state.reason.slice(0, 300) });
  }

  async function killOwnedChild() {
    if (!child || !childOwned) return;
    const c = child;
    child = null;
    childOwned = false;
    try { if (typeof c.kill === 'function') c.kill('SIGTERM'); } catch { /* ignore */ }
    await delay(60);
    if (c.exitCode === null && c.signalCode === null && typeof c.kill === 'function') {
      try { c.kill('SIGKILL'); } catch { /* ignore */ }
    }
  }

  function ensure() {
    if (disposed) return Promise.resolve(getStatus());
    if (startingPromise) return startingPromise;
    if (state.status === 'ready') {
      // 已就绪也可能被用户手动关掉：快速复探，失活则重新走启动路径。
      return Promise.resolve(probe(config.port, healthPath, initialProbeTimeoutMs))
        .then((ok) => {
          if (ok) return getStatus();
          resetToIdle();
          return doEnsure();
        });
    }
    if (state.status === 'failed') return Promise.resolve(getStatus());
    return doEnsure();
  }

  function doEnsure() {
    startingPromise = (async () => {
      state.status = 'checking';
      state.reason = null;
      state.source = null;
      state.pid = null;
      let ok;
      try { ok = await probe(config.port, healthPath, initialProbeTimeoutMs); }
      catch { ok = false; }
      if (ok) {
        state.status = 'ready';
        state.source = 'existing';
        state.python = null;
        state.startedAt = null;
        logger.info('novelos.backend.reused', { port: config.port });
        return getStatus();
      }

      state.status = 'starting';
      state.attempts += 1;
      state.startedAt = new Date().toISOString();
      // 显式配置只校验该路径本身，绝不回退候选目录；未配置时才用候选自动检测。
      const root = explicitRoot
        ? await detectProjectRoot(config.projectRoot, [], exists)
        : await detectProjectRoot(config.projectRoot, rootCandidates, exists);
      if (!root) {
        if (explicitRoot) {
          fail('配置的项目路径无效：' + config.projectRoot + '（未找到 packages/core/api/main.py）。请在「后端设置」中改为有效的 NovelOS 项目根目录；不会自动回退到其他目录。');
        } else {
          fail('未找到 NovelOS 项目目录（已检查配置路径与常见位置）。请在「后端设置」中指定包含 packages/core/api/main.py 的项目根目录。');
        }
        return getStatus();
      }
      state.projectRoot = root;
      const py = await detectPython(root, exists);
      if (!py) {
        fail('项目目录未找到 .venv Python 解释器：' + join(root, '.venv') + '。请确认已按项目说明安装依赖。');
        return getStatus();
      }
      state.python = py;

      const logs = [];
      const pushLog = (buf) => {
        logs.push(String(buf));
        if (logs.length > 64) logs.splice(0, logs.length - 64);
      };
      let exitInfo = null;
      try {
        child = spawn(py, ['-m', 'packages.core.api.main'], {
          cwd: root,
          env: { ...env, NOVELOS_PORT: String(config.port) },
          stdio: ['ignore', 'pipe', 'pipe'],
          windowsHide: true
        });
        childOwned = true;
        if (child.stdout) child.stdout.on('data', pushLog);
        if (child.stderr) child.stderr.on('data', pushLog);
        child.once('exit', (code, signal) => { exitInfo = { code, signal }; });
        child.once('error', (e) => { exitInfo = { error: String(e && e.message || e) }; });
        logger.info('novelos.backend.spawned', { pid: child.pid || null, python: py, port: config.port });
      } catch (e) {
        childOwned = false;
        child = null;
        fail('启动 Python 失败：' + String(e && e.message || e));
        return getStatus();
      }

      const deadline = Date.now() + startupTimeoutMs;
      while (Date.now() < deadline) {
        if (exitInfo) {
          const detail = exitInfo.error || ('退出码 ' + exitInfo.code + (exitInfo.signal ? ' / ' + exitInfo.signal : ''));
          fail('FastAPI 进程提前退出（' + detail + '）。' + (logs.length ? '日志尾部：' + sanitizeLogs(logs) : ''));
          return getStatus();
        }
        let healthy = false;
        try { healthy = await probe(config.port, healthPath, initialProbeTimeoutMs); } catch { healthy = false; }
        if (healthy) {
          state.status = 'ready';
          state.source = 'miniapp';
          state.pid = child ? (child.pid || null) : null;
          state.reason = null;
          logger.info('novelos.backend.ready', { pid: state.pid, port: config.port });
          return getStatus();
        }
        await delay(probeIntervalMs);
      }
      fail('启动超时（' + Math.round(startupTimeoutMs / 1000) + ' 秒）仍未探活成功。' + (logs.length ? '日志尾部：' + sanitizeLogs(logs) : '请检查端口是否被占用或项目依赖是否完整。'));
      return getStatus();
    })().finally(() => { startingPromise = null; });
    return startingPromise;
  }

  function retry() {
    if (disposed) return Promise.resolve(getStatus());
    if (state.status === 'failed') resetToIdle();
    return ensure();
  }

  async function dispose() {
    if (disposed) return;
    disposed = true;
    await killOwnedChild();
    logger.info('novelos.backend.disposed');
  }

  return { loadConfig, getConfig, getStatus, setConfig, ensure, retry, dispose };
}
