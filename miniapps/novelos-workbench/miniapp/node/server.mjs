// @ts-check
// NovelOS 写作工作台 Mini App 的 Node 薄服务。
// 业务事实源始终是 NovelOS FastAPI + SQLite（127.0.0.1:18081）；本文件只做代理、聚合、
// SSE 推送、dataDir 临时缓存与草稿保存前预检/串行化，绝不复制业务判定。
import { createServer, request } from 'node:http';
import { readFile, writeFile, appendFile, mkdir, rename, unlink } from 'node:fs/promises';
import { join, extname } from 'node:path';
import { createHash } from 'node:crypto';
import { generate as hostGenerate, buildMockProvider as hostBuildMock } from './host-composer.mjs';
import { createBackendManager } from './backend-manager.mjs';

const UPSTREAM_HOST = '127.0.0.1';
const UPSTREAM_PORT = 18081;

const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon', '.map': 'application/json'
};

/** @typedef {import('./miniapp-api.js').MiniAppContext} MiniAppContext */

export async function start(context) {
  const clientRoot = join(context.pluginRoot, 'miniapp/client');
  const dirtyRoot = join(context.dataDir, 'dirty');
  const prefsFile = join(context.dataDir, 'prefs.json');
  const auditFile = join(context.dataDir, 'host-model-audit.jsonl');
  await mkdir(dirtyRoot, { recursive: true });
  // 自动托管 FastAPI：复用已有健康后端；未运行时用项目 .venv Python 启动。
  // 只管理自己启动的进程；dispose 时清理（宿主只管入口 Node 进程）。
  const backend = createBackendManager({
    configFile: join(context.dataDir, 'backend-config.json'),
    logger: context.logger,
    env: process.env
  });
  await backend.loadConfig();
  // 脱敏审计日志：只记模型 ID / agent / run_id / 结果，不记密钥、不记完整正文。
  const audit = (entry) => appendFile(auditFile, JSON.stringify({ at: new Date().toISOString(), ...entry }) + '\n').catch(() => {});

  /** @type {Map<string, Promise<unknown>>} */
  const locks = new Map();
  /** @type {Set<{timer: NodeJS.Timeout, res: any}>} */
  const sseClients = new Set();

  function json(res, status, obj) {
    const body = JSON.stringify(obj);
    res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
    res.end(body);
  }
  function hashContent(s) { return createHash('sha256').update(String(s || '')).digest('hex').slice(0, 16); }
  // 递归收集 state snapshot 中所有 character_id（snapshot 结构可能随版本扩展）。
  function collectCharacterIds(node, out) {
    out = out || new Set();
    if (!node || typeof node !== 'object') return out;
    if (Array.isArray(node)) { for (const x of node) collectCharacterIds(x, out); return out; }
    if (node.character_id !== undefined && node.character_id !== null) out.add(String(node.character_id));
    for (const k of Object.keys(node)) collectCharacterIds(node[k], out);
    return out;
  }
  function safeId(s) { return String(s || '').replace(/[^A-Za-z0-9_-]/g, '_').slice(0, 80); }
  function parseJsonSafe(txt) { try { return JSON.parse(txt); } catch { return null; } }

  async function readBody(req) {
    const chunks = []; let size = 0;
    for await (const c of req) {
      size += c.length;
      if (size > 12 * 1024 * 1024) throw new Error('body_too_large');
      chunks.push(c);
    }
    return Buffer.concat(chunks).toString('utf8');
  }

  function httpRequest(method, urlPath, bodyStr, extraHeaders) {
    return new Promise((resolve, reject) => {
      const headers = Object.assign({}, extraHeaders || {});
      if (bodyStr !== undefined && bodyStr !== null) {
        headers['content-type'] = headers['content-type'] || 'application/json';
        headers['content-length'] = Buffer.byteLength(bodyStr);
      }
      const req = request({ hostname: UPSTREAM_HOST, port: UPSTREAM_PORT, method, path: urlPath, headers }, (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => resolve({ status: res.statusCode || 500, headers: res.headers, buffer: Buffer.concat(chunks) }));
        res.on('error', reject);
      });
      req.on('error', reject);
      if (bodyStr !== undefined && bodyStr !== null) req.write(bodyStr);
      req.end();
    });
  }

  function pipeUpstream(req, res, urlPath) {
    // 透传端到端请求头（尤其 content-type: application/json），否则 FastAPI 把 body 当字符串 → 422。
    // 只放行 body 解析与鉴权相关头，排除 host / connection / transfer-encoding 等 hop-by-hop 头。
    const fwdHeaders = {};
    for (const k of ['content-type', 'content-length', 'accept', 'authorization', 'x-requested-with']) {
      if (req.headers[k] !== undefined) fwdHeaders[k] = req.headers[k];
    }
    const upstreamReq = request({ hostname: UPSTREAM_HOST, port: UPSTREAM_PORT, method: req.method, path: urlPath, headers: fwdHeaders }, (upstreamRes) => {
      const headers = {};
      for (const k of ['content-type', 'content-disposition', 'content-length']) {
        if (upstreamRes.headers[k]) headers[k] = upstreamRes.headers[k];
      }
      res.writeHead(upstreamRes.statusCode || 502, headers);
      upstreamRes.pipe(res);
    });
    upstreamReq.on('error', () => {
      if (!res.headersSent) json(res, 502, { error: 'novelos_unreachable', message: '无法连接 NovelOS（127.0.0.1:18081）' });
      else res.end();
    });
    if (req.method === 'GET' || req.method === 'HEAD') upstreamReq.end();
    else req.pipe(upstreamReq);
  }

  async function serveStatic(pathname, res) {
    let rel = pathname === '/' ? '/index.html' : pathname;
    if (rel === '/workbench') rel = '/index.html';
    const full = join(clientRoot, rel.replace(/^\/+/, ''));
    if (!full.startsWith(clientRoot)) return json(res, 403, { error: 'forbidden' });
    try {
      const data = await readFile(full);
      res.writeHead(200, { 'content-type': MIME[extname(full)] || 'application/octet-stream' });
      res.end(data);
    } catch {
      try {
        const idx = await readFile(join(clientRoot, 'index.html'));
        res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
        res.end(idx);
      } catch {
        json(res, 404, { error: 'client_not_built' });
      }
    }
  }

  function withLock(key, fn) {
    const prev = locks.get(key) || Promise.resolve();
    const run = prev.then(fn);
    const settled = run.then(() => {}, () => {});
    locks.set(key, settled);
    settled.then(() => { if (locks.get(key) === settled) locks.delete(key); });
    return run;
  }

  async function readDirty(chapterId) {
    try { return parseJsonSafe(await readFile(join(dirtyRoot, safeId(chapterId) + '.json'), 'utf8')); }
    catch { return null; }
  }
  async function writeDirty(chapterId, payload) {
    const target = join(dirtyRoot, safeId(chapterId) + '.json');
    const tmp = target + '.tmp';
    await writeFile(tmp, JSON.stringify(payload), 'utf8');
    await rename(tmp, target);
  }
  async function clearDirty(chapterId) {
    try { await unlink(join(dirtyRoot, safeId(chapterId) + '.json')); } catch { /* noop */ }
  }

  async function handleBff(req, res, url) {
    const p = url.pathname;
    const method = req.method || 'GET';

    // 后端生命周期：前端先读状态，再触发 ensure/retry；配置一次性保存到 dataDir。
    if (p === '/bff/backend/status' && method === 'GET') return json(res, 200, backend.getStatus());
    if (p === '/bff/backend/ensure' && method === 'POST') { void backend.ensure(); return json(res, 200, backend.getStatus()); }
    if (p === '/bff/backend/retry' && method === 'POST') { void backend.retry(); return json(res, 200, backend.getStatus()); }
    if (p === '/bff/backend/config' && method === 'GET') return json(res, 200, backend.getConfig());
    if (p === '/bff/backend/config' && method === 'POST') {
      const body = parseJsonSafe(await readBody(req)) || {};
      return json(res, 200, await backend.setConfig({ projectRoot: body.projectRoot, port: body.port }));
    }
    // 依赖后端的业务端点在未就绪时返回明确 JSON，避免空白页与裸 502。
    const backendState = backend.getStatus();
    if (backendState.status !== 'ready' && (
      p === '/bff/summary' || p.startsWith('/bff/chapter/') || p === '/bff/drafts/save' ||
      p === '/bff/events' || p === '/bff/host-workflow/start'
    )) return json(res, 503, { error: 'backend_not_ready', backend: backendState });

    // 宿主 Agent API：列出 MCode 已配置模型（不读密钥、不落盘任何凭据）
    if (p === '/bff/agent/models' && method === 'GET') {
      if (!context.agent || typeof context.agent.models !== 'function') {
        return json(res, 200, { available: false, models: [], default: null, reason: 'context.agent 未注入（manifest 未声明 agentAccess 或宿主版本不足）' });
      }
      try {
        const m = await context.agent.models();
        const models = (m.models || []).map((x) => ({ providerId: x.providerId, modelId: x.modelId, displayName: x.displayName, variants: x.variants || [], thinking: x.thinking || null }));
        return json(res, 200, { available: true, models, default: m.default || null });
      } catch (e) { return json(res, 502, { available: false, error: String(e && e.message || e) }); }
    }

    // 宿主 Agent API：用所选 MCode 模型跑一个回合（真实宿主模型）
    if (p === '/bff/agent/run' && method === 'POST') {
      if (!context.agent || typeof context.agent.run !== 'function') return json(res, 502, { error: 'agent_unavailable' });
      const body = parseJsonSafe(await readBody(req)) || {};
      const text = String(body.text || '');
      if (!text.trim()) return json(res, 400, { error: 'text_required' });
      const runInput = { text };
      if (body.model && typeof body.model === 'object') runInput.model = body.model;
      if (body.sessionId) runInput.sessionId = String(body.sessionId);
      try {
        const r = await context.agent.run(runInput, { signal: context.signal });
        return json(res, 200, { sessionId: r.sessionId, turnId: r.turnId || null, model: r.model || null, status: r.status, text: r.text || '', error: r.error || null });
      } catch (e) { return json(res, 502, { error: 'agent_run_failed', message: String(e && e.message || e) }); }
    }

    // 宿主模型驱动的 NovelOS 工作流：模型内容来自 MCode Agent API，业务编排/SQLite 走真实 NovelOS。
    if (p === '/bff/host-workflow/start' && method === 'POST') {
      if (!context.agent || typeof context.agent.run !== 'function') return json(res, 502, { error: 'agent_unavailable' });
      const body = parseJsonSafe(await readBody(req)) || {};
      const projectId = String(body.projectId || '');
      const chapterId = String(body.chapterId || '');
      const action = String(body.action || '');
      const model = body.model && typeof body.model === 'object' ? body.model : null;
      const novelCtx = body.novelCtx && typeof body.novelCtx === 'object' ? body.novelCtx : {};
      if (!projectId || !chapterId || !['plan', 'write', 'review', 'commit'].includes(action)) return json(res, 400, { error: 'invalid_start_input' });
      const agentMap = { plan: 'director', write: 'writer', review: 'critic', commit: 'observer' };
      const agentName = agentMap[action];
      try {
        // 1a) observer/commit 需要真实 NovelOS 状态：项目角色表 + state 快照中已存在的角色。
        //     绝不让适配器自行编造角色或固定 ID。读取失败则 fail-closed。
        if (agentName === 'observer') {
          const [charsR, stateR] = await Promise.all([
            httpRequest('GET', '/api/projects/' + encodeURIComponent(projectId) + '/characters'),
            httpRequest('GET', '/api/projects/' + encodeURIComponent(projectId) + '/state')
          ]);
          const projectChars = charsR.status === 200 ? parseJsonSafe(charsR.buffer.toString()) : null;
          const stateSnap = stateR.status === 200 ? parseJsonSafe(stateR.buffer.toString()) : null;
          if (!Array.isArray(projectChars)) return json(res, 502, { error: 'observer_state_unavailable', detail: '无法读取项目角色表（/characters）' });
          if (!stateSnap) return json(res, 502, { error: 'observer_state_unavailable', detail: '无法读取 state 快照（/state）' });
          novelCtx.projectId = projectId;
          novelCtx.projectCharacters = projectChars.map((c) => ({ character_id: String(c.character_id), name: String(c.name || '') }));
          novelCtx.stateCharacterIds = Array.from(collectCharacterIds(stateSnap));
        }
        // 1b) 宿主模型真实生成创作内容（严格校验，失败 fail-closed）
        const g = await hostGenerate(context.agent, model, agentName, novelCtx, context.signal);
        if (!g.ok) { audit({ event: 'host_model_failed', action, agent: agentName, model: model || null, error: g.error }); return json(res, 502, { error: 'host_model_failed', status: g.status, detail: g.error, raw: g.raw }); }
        const payload = hostBuildMock(agentName, chapterId, g, novelCtx);
        const mockProviders = { [agentName]: [JSON.stringify(payload)] };
        // 2) 注入真实 NovelOS workflow（编排/业务判定/SQLite 全部真实）
        const startBody = { mock_providers: mockProviders, quality_gate_mode: 'report', target_word_count: Number(novelCtx.targetWordCount || 600) };
        if (novelCtx.authorIntent) startBody.author_intent = novelCtx.authorIntent;
        const started = await httpRequest('POST', '/api/projects/' + encodeURIComponent(projectId) + '/chapters/' + encodeURIComponent(chapterId) + '/' + action, JSON.stringify(startBody));
        const sb = parseJsonSafe(started.buffer.toString()) || {};
        if (started.status !== 201) { audit({ event: 'host_workflow_start_failed', action, agent: agentName, model: g.usedModel, upstreamStatus: started.status }); return json(res, started.status, { error: 'novelos_start_failed', detail: sb }); }
        audit({ event: 'host_workflow_started', action, agent: agentName, model: g.usedModel, runId: sb.run_id, projectId, chapterId, generatedKeys: Object.keys(g.data || {}) });
        return json(res, 200, { run_id: sb.run_id, action, agent: agentName, usedModel: g.usedModel, modelGenerated: { keys: Object.keys(g.data || {}), raw: g.raw } });
      } catch (e) { return json(res, 502, { error: 'host_workflow_failed', message: String(e && e.message || e) }); }
    }

    if (p === '/bff/summary' && method === 'GET') {
      const [h, b, a, m] = await Promise.allSettled([
        httpRequest('GET', '/api/health'), httpRequest('GET', '/api/capability-bindings'),
        httpRequest('GET', '/api/agents'), httpRequest('GET', '/api/model-profiles')
      ]);
      const ok = (r) => r.status === 'fulfilled' && r.value.status === 200;
      const parse = (r) => ok(r) ? parseJsonSafe(r.value.buffer.toString()) : null;
      const health = parse(h);
      const bindings = parse(b) || [];
      const agents = parse(a) || [];
      const profiles = parse(m) || [];
      const creative = (Array.isArray(bindings) ? bindings : []).find((x) => String(x.capability || '').includes('creative'));
      const chainLen = creative ? (creative.profile_ids || creative.profiles || creative.chain || creative.binding_chain || []).length : 0;
      const activeAgents = (Array.isArray(agents) ? agents : []).filter((x) => x.status === 'ACTIVE' || x.is_active === true).length;
      const modelReady = !!health && chainLen > 0 && profiles.length > 0;
      const missing = [];
      if (!health) missing.push('NovelOS 服务不可达');
      if (chainLen === 0) missing.push('creative_writing 未绑定模型档案');
      if (profiles.length === 0) missing.push('未配置模型档案');
      if (activeAgents === 0) missing.push('未同步 Agent 提示词（/api/agents/sync）');
      return json(res, 200, {
        reachable: !!health, health, modelReady, missing,
        counts: { bindings: bindings.length, profiles: profiles.length, agents: agents.length, activeAgents }
      });
    }

    if (p === '/bff/prefs' && method === 'GET') {
      try { return json(res, 200, parseJsonSafe(await readFile(prefsFile, 'utf8')) || {}); }
      catch { return json(res, 200, {}); }
    }
    if (p === '/bff/prefs' && method === 'POST') {
      const body = parseJsonSafe(await readBody(req)) || {};
      const tmp = prefsFile + '.tmp';
      await writeFile(tmp, JSON.stringify({ projectId: body.projectId || null, chapterId: body.chapterId || null }), 'utf8');
      await rename(tmp, prefsFile);
      return json(res, 200, { ok: true });
    }

    if (p.startsWith('/bff/dirty/')) {
      const chapterId = decodeURIComponent(p.slice('/bff/dirty/'.length));
      if (method === 'GET') return json(res, 200, await readDirty(chapterId));
      if (method === 'DELETE') { await clearDirty(chapterId); return json(res, 200, { ok: true }); }
      if (method === 'POST') {
        const body = parseJsonSafe(await readBody(req)) || {};
        const payload = {
          chapterId, content: String(body.content || ''),
          baseVersion: body.baseVersion ?? null, baseHash: String(body.baseHash || ''),
          dirty: true, updatedAt: new Date().toISOString()
        };
        await writeDirty(chapterId, payload);
        return json(res, 200, { ok: true, updatedAt: payload.updatedAt });
      }
    }

    if (p === '/bff/drafts/save' && method === 'POST') {
      const body = parseJsonSafe(await readBody(req)) || {};
      const chapterId = String(body.chapterId || '');
      const baseVersion = body.baseVersion === undefined || body.baseVersion === null ? null : Number(body.baseVersion);
      const baseHash = String(body.baseHash || '');
      const content = String(body.content || '');
      const allowDowngrade = body.allowDowngrade === true;
      if (!chapterId) return json(res, 400, { error: 'chapterId_required' });

      try {
        const result = await withLock(chapterId, async () => {
          const [chR, draftsR] = await Promise.all([
            httpRequest('GET', '/api/chapters/' + encodeURIComponent(chapterId)),
            httpRequest('GET', '/api/chapters/' + encodeURIComponent(chapterId) + '/drafts')
          ]);
          if (chR.status === 404) return { kind: 'not_found' };
          if (chR.status !== 200) return { kind: 'upstream_error', status: chR.status };
          if (draftsR.status !== 200) return { kind: 'upstream_error', status: draftsR.status };
          const chapter = parseJsonSafe(chR.buffer.toString()) || {};
          const drafts = parseJsonSafe(draftsR.buffer.toString()) || [];
          const latest = Array.isArray(drafts) && drafts.length ? drafts[0] : null;
          const currentVersion = latest ? Number(latest.version) : 0;
          const currentHash = latest ? hashContent(latest.content) : '';

          if (baseVersion !== null && currentVersion !== baseVersion) {
            return { kind: 'stale', reason: 'version', currentVersion, currentHash, currentContent: latest ? latest.content : '' };
          }
          if (baseHash && currentHash && currentHash !== baseHash) {
            return { kind: 'stale', reason: 'content', currentVersion, currentHash, currentContent: latest ? latest.content : '' };
          }
          if (chapter.status === 'REVIEWED' && !allowDowngrade) {
            return { kind: 'reviewed_confirm', currentVersion, currentStatus: chapter.status };
          }
          if (chapter.status !== 'DRAFTED' && chapter.status !== 'REVIEWED') {
            return { kind: 'status_not_allowed', currentStatus: chapter.status };
          }

          const save = await httpRequest('POST', '/api/chapters/' + encodeURIComponent(chapterId) + '/drafts', JSON.stringify({ content }));
          if (save.status === 201 || save.status === 200) {
            const created = parseJsonSafe(save.buffer.toString()) || {};
            await clearDirty(chapterId);
            return { kind: 'saved', version: created.version, status: chapter.status };
          }
          if (save.status === 409) {
            return { kind: 'stale', reason: 'unique_conflict', currentVersion, currentHash, currentContent: latest ? latest.content : '' };
          }
          return { kind: 'upstream_error', status: save.status, body: save.buffer.toString().slice(0, 500) };
        });
        if (result.kind === 'not_found') return json(res, 404, { error: 'chapter_not_found' });
        if (result.kind === 'stale') return json(res, 409, { error: 'stale_base', ...result });
        if (result.kind === 'reviewed_confirm') return json(res, 428, { error: 'reviewed_confirm_required', ...result });
        if (result.kind === 'status_not_allowed') return json(res, 409, { error: 'status_not_allowed', ...result });
        if (result.kind === 'upstream_error') return json(res, 502, { error: 'novelos_error', ...result });
        return json(res, 200, result);
      } catch (e) {
        return json(res, 502, { error: 'save_failed', message: String(e && e.message || e) });
      }
    }

    if (p === '/bff/events' && method === 'GET') {
      const projectId = url.searchParams.get('projectId') || '';
      res.writeHead(200, { 'content-type': 'text/event-stream; charset=utf-8', 'cache-control': 'no-cache', connection: 'keep-alive' });
      res.write(': connected\n\n');
      let last = '';
      const timer = setInterval(async () => {
        try {
          const r = await httpRequest('GET', '/api/projects/' + encodeURIComponent(projectId) + '/runs');
          const txt = r.buffer.toString();
          if (txt !== last) { last = txt; res.write('data: ' + txt + '\n\n'); }
        } catch { res.write('data: {"error":"novelos_unreachable"}\n\n'); }
        res.write(': keepalive\n\n');
      }, 1800);
      const entry = { timer, res };
      sseClients.add(entry);
      const cleanup = () => { clearInterval(timer); sseClients.delete(entry); };
      req.on('close', cleanup);
      context.signal.addEventListener('abort', cleanup, { once: true });
      return;
    }

    if (p.startsWith('/bff/chapter/') && method === 'GET') {
      const chapterId = decodeURIComponent(p.slice('/bff/chapter/'.length));
      const projectId = url.searchParams.get('projectId') || '';
      const [chR, draftsR, qualityR, runsR] = await Promise.allSettled([
        httpRequest('GET', '/api/chapters/' + encodeURIComponent(chapterId)),
        httpRequest('GET', '/api/chapters/' + encodeURIComponent(chapterId) + '/drafts'),
        httpRequest('GET', '/api/chapters/' + encodeURIComponent(chapterId) + '/quality'),
        projectId ? httpRequest('GET', '/api/projects/' + encodeURIComponent(projectId) + '/runs') : Promise.resolve(null)
      ]);
      const val = (r) => r.status === 'fulfilled' && r.value ? parseJsonSafe(r.value.buffer.toString()) : null;
      const chapter = val(chR);
      if (!chapter) return json(res, 404, { error: 'chapter_not_found' });
      const drafts = val(draftsR) || [];
      const latest = Array.isArray(drafts) && drafts.length ? drafts[0] : null;
      const runs = ((val(runsR) || [])).filter((x) => x.chapter_id === chapterId);
      const active = runs.find((x) => x.status === 'RUNNING' || x.status === 'PENDING') || null;
      const paused = runs.find((x) => x.status === 'PAUSED') || null;
      const reviewEnded = runs.filter((x) => x.workflow_name === 'chapter-review' && x.status === 'COMPLETED').map((x) => x.ended_at).filter(Boolean).sort().pop() || null;
      const unreviewedDraft = reviewEnded && latest && Date.parse(latest.created_at) > Date.parse(reviewEnded) ? latest.version : null;
      return json(res, 200, {
        chapter, drafts, latestVersion: latest ? latest.version : 0,
        latestHash: latest ? hashContent(latest.content) : '',
        quality: val(qualityR), activeRun: active, pausedRun: paused, unreviewedDraft,
        dirty: await readDirty(chapterId)
      });
    }

    return json(res, 404, { error: 'bff_route_not_found', path: p });
  }

  const server = createServer(async (req, res) => {
    try {
      const url = new URL(req.url || '/', 'http://miniapp.local');
      const p = url.pathname;
      if (p.startsWith('/__mavis/')) return json(res, 404, { error: 'not_found' });
      if (p.startsWith('/bff/')) return await handleBff(req, res, url);
      if (p.startsWith('/api/')) return pipeUpstream(req, res, p + url.search);
      if (req.method === 'GET' || req.method === 'HEAD') return await serveStatic(p, res);
      return json(res, 404, { error: 'not_found' });
    } catch (e) {
      context.logger.error('request_failed', { error: String(e && e.message || e) });
      if (!res.headersSent) json(res, 500, { error: 'internal_error' });
      else res.end();
    }
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(context.listen.port, context.listen.host, () => { server.off('error', reject); resolve(); });
  });
  context.logger.info('novelos.workbench.listening');

  let disposed = false;
  const dispose = async () => {
    if (disposed) return;
    disposed = true;
    for (const c of sseClients) clearInterval(c.timer);
    sseClients.clear();
    await backend.dispose();
    context.signal.removeEventListener('abort', onAbort);
    await new Promise((resolve) => server.close(() => resolve()));
  };
  const onAbort = () => { void dispose(); };
  context.signal.addEventListener('abort', onAbort, { once: true });
  if (context.signal.aborted) await dispose();
  return { dispose };
}
