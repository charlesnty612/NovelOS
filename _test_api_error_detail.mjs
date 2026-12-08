// 开发测试：验证前端错误 detail 解析同时兼容 BFF 裸 JSON 与 FastAPI {detail}。
// Node 24 直接运行 .ts（类型剥离），测试对象即生产代码同一文件；含突变验证。
import assert from 'node:assert/strict';
import { readFile, writeFile, rm } from 'node:fs/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const apiErrorPath = join(here, 'miniapps/novelos-workbench/app/src/lib/apiError.ts');
const { extractApiDetail } = await import(pathToFileURL(apiErrorPath).href);

const stale = { error: 'stale_base', kind: 'stale', reason: 'base', currentVersion: 1, currentHash: 'abc', currentContent: '正文' };
const status = { error: 'status_not_allowed', currentStatus: 'PLANNED' };

// 1. BFF 裸 JSON：必须能被 JSON.parse 且保留 error / currentVersion
const d1 = extractApiDetail(JSON.stringify(stale), 'Conflict');
assert.equal(typeof d1, 'string', 'detail 必须是字符串');
const p1 = JSON.parse(d1);
assert.equal(p1.error, 'stale_base');
assert.equal(p1.currentVersion, 1);

// 2. BFF status_not_allowed 同样可解析
const p2 = JSON.parse(extractApiDetail(JSON.stringify(status), 'Conflict'));
assert.equal(p2.error, 'status_not_allowed');
assert.equal(p2.currentStatus, 'PLANNED');

// 3. FastAPI { detail: string }
assert.equal(extractApiDetail('{"detail":"not found"}', 'x'), 'not found');

// 4. FastAPI { detail: object }
assert.equal(JSON.parse(extractApiDetail('{"detail":{"a":1}}', 'x')).a, 1);

// 5. 非 JSON 文本原样截断
assert.equal(extractApiDetail('plain error', 'fallback'), 'plain error');

// 6. 空文本用 fallback
assert.equal(extractApiDetail('', 'fallback'), 'fallback');

// 突变验证：把「裸 JSON 回退」改回缺陷版 JSON.stringify(body.detail)，
// 断言测试确实变红（detail 为 undefined、不可解析），证明上面 1/2 有判别力。
const src = await readFile(apiErrorPath, 'utf8');
const anchor = 'return JSON.stringify(body);';
assert.ok(src.includes(anchor), '突变锚点未找到，方案已过期');
const mutantPath = apiErrorPath.replace(/\.ts$/, '.mutant.ts');
await writeFile(mutantPath, src.replace(anchor, 'return JSON.stringify(body.detail);'));
try {
  const { extractApiDetail: broken } = await import(pathToFileURL(mutantPath).href);
  const d = broken(JSON.stringify(stale), 'Conflict');
  assert.equal(d, undefined, '缺陷版应返回 undefined（否则突变测试无判别力）');
  let opened = false;
  try { JSON.parse(d); opened = true; } catch { /* 预期抛错 */ }
  assert.equal(opened, false, '缺陷版 detail 不可解析为冲突对象');
} finally {
  await rm(mutantPath, { force: true });
}

console.log('PASS: extractApiDetail 兼容 BFF 裸 JSON 与 FastAPI detail；突变验证通过');
