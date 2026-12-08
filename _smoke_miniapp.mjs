// 开发冒烟测试：mock 上游（非真实模型 E2E），验证 Node BFF 逻辑。
// 生产 server.mjs 把上游端口写死为 18081。本测试不改产品代码：只把 Node 载荷复制到
// 临时目录，仅替换该常量为本测试端口并断言替换成功；用 health.version 哨兵确认
// BFF 连到本测试的 mock，而不是 18081 上可能存在的真实后端。
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdtemp, rm, readFile, writeFile, copyFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const TEST_PORT = Number(process.env.SMOKE_UPSTREAM_PORT || 18083);
const BFF_PORT = Number(process.env.SMOKE_BFF_PORT || 49153);
const MOCK_VERSION = 'smoke-mock-v1';
const pluginRoot = process.cwd();
const nodeDir = join(pluginRoot, 'miniapps/novelos-workbench/miniapp/node');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let drafts = [];
const chapter = { chapter_id:'ch_test', project_id:'prj_test', number:1, title:'第一章', status:'DRAFTED', plan_json:{}, outline_json:null, volume_id:null, created_at:'2026-01-01T00:00:00', updated_at:'2026-01-01T00:00:00' };
const mock = createServer((req,res)=>{
  const u=new URL(req.url,'http://x'); const p=u.pathname;
  const send=(s,o)=>{res.writeHead(s,{'content-type':'application/json'});res.end(JSON.stringify(o));};
  let body=''; req.on('data',c=>body+=c); req.on('end',()=>{
    if(p==='/api/health') return send(200,{status:'ok',version:MOCK_VERSION,tables:41});
    if(p==='/api/capability-bindings') return send(200,[{capability:'creative_writing',profile_ids:['p1']}]);
    if(p==='/api/agents') return send(200,[{name:'writer',status:'ACTIVE'}]);
    if(p==='/api/model-profiles') return send(200,[{profile_id:'p1'}]);
    if(p==='/api/projects') return send(200,[{project_id:'prj_test',name:'测试小说',status:'ACTIVE'}]);
    if(p==='/api/projects/prj_test/chapters') return send(200,[chapter]);
    if(p==='/api/projects/prj_test/volumes') return send(200,[]);
    if(p==='/api/projects/prj_test/init-status') return send(200,{stages:[]});
    if(p==='/api/projects/prj_test/characters') return send(200,[]);
    if(p==='/api/projects/prj_test/runs') return send(200,[]);
    if(p==='/api/chapters/ch_test') return send(200,chapter);
    if(p==='/api/chapters/ch_test/drafts') {
      if(req.method==='GET') return send(200,drafts);
      if(req.method==='POST') {
        const b=JSON.parse(body||'{}');
        const d={draft_id:'dr_'+(drafts.length+1),chapter_id:'ch_test',version:drafts.length+1,content:b.content||'',created_by:'human',prompt_version:null,model_id:null,created_at:new Date().toISOString()};
        drafts.push(d); return send(201,d);
      }
    }
    if(p==='/api/chapters/ch_test/quality') return send(404,{detail:'not found'});
    if(p==='/api/projects/prj_test/export') {res.writeHead(200,{'content-type':'text/plain','content-disposition':'attachment; filename*=UTF-8\'\'test.txt'});return res.end('mock export');}
    return send(404,{detail:'not found'});
  });
});

async function assertPortFree(port) {
  const probe = createServer();
  await new Promise((resolve, reject) => {
    probe.once('error', (e) => reject(new Error('端口 ' + port + ' 不可用：' + e.message)));
    probe.listen(port, '127.0.0.1', () => probe.close(resolve));
  });
}

async function main(){
  assert.notEqual(TEST_PORT, BFF_PORT, '测试上游端口与 BFF 端口不能相同');
  await assertPortFree(TEST_PORT);
  await assertPortFree(BFF_PORT);
  const tmpNode = await mkdtemp(join(tmpdir(),'novelos-smoke-node-'));
  const dataDir = await mkdtemp(join(tmpdir(),'novelos-miniapp-smoke-'));
  const ctrl = new AbortController();
  let lc = null;
  try {
    for (const f of ['server.mjs','host-composer.mjs','backend-manager.mjs'])
      await copyFile(join(nodeDir,f), join(tmpNode,f));
    const serverPath = join(tmpNode,'server.mjs');
    let src = await readFile(serverPath,'utf8');
    const anchor = 'const UPSTREAM_PORT = 18081;';
    assert.ok(src.includes(anchor), 'server.mjs 上游端口锚点缺失，拒绝在不确定的代码上跑冒烟');
    src = src.replace(anchor, 'const UPSTREAM_PORT = ' + TEST_PORT + ';');
    await writeFile(serverPath, src);

    await new Promise((resolve,reject)=>{ mock.once('error',reject); mock.listen(TEST_PORT,'127.0.0.1',resolve); });
    const { start } = await import(pathToFileURL(serverPath).href);
    const ctx={pluginRoot,dataDir,listen:{host:'127.0.0.1',port:BFF_PORT},signal:ctrl.signal,logger:{info(){},error(){}}};
    lc = await start(ctx);
    const base='http://127.0.0.1:'+BFF_PORT;
    const get=async(p)=>{const r=await fetch(base+p);return {status:r.status,body:await r.json()};};
    const post=async(p,b)=>{const r=await fetch(base+p,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(b)});return {status:r.status,body:await r.json()};};

    await post('/bff/backend/ensure',{});
    let bs;
    for(let i=0;i<40;i++){
      bs=await get('/bff/backend/status');
      if(['ready','failed'].includes(bs.body.status)) break;
      await sleep(50);
    }
    assert.equal(bs.status,200);
    assert.equal(bs.body.status,'ready', JSON.stringify(bs.body));
    assert.equal(bs.body.source,'existing');

    const summary=await get('/bff/summary');
    assert.equal(summary.status,200);
    assert.equal(summary.body.reachable,true);
    assert.equal(summary.body.health.version, MOCK_VERSION, 'BFF 未连到测试 mock（可能打到 18081 真实后端）');
    assert.equal(summary.body.counts.bindings,1);
    assert.equal(summary.body.counts.profiles,1);
    assert.equal(summary.body.missing.length,0);

    const aggregate=await get('/bff/chapter/ch_test?projectId=prj_test');
    assert.equal(aggregate.status,200,JSON.stringify(aggregate.body));
    assert.equal(aggregate.body.chapter.chapter_id,'ch_test');
    assert.deepEqual(aggregate.body.drafts,[]);
    assert.equal(aggregate.body.latestVersion,0);

    const dirtyWrite=await post('/bff/dirty/ch_test',{content:'本地草稿内容',baseVersion:0,baseHash:''});
    assert.equal(dirtyWrite.status,200); assert.equal(dirtyWrite.body.ok,true);
    const dirtyRead=await get('/bff/dirty/ch_test');
    assert.equal(dirtyRead.status,200); assert.equal(dirtyRead.body.content,'本地草稿内容');

    const save=await post('/bff/drafts/save',{chapterId:'ch_test',baseVersion:0,baseHash:'',content:'正文内容 v1',allowDowngrade:false});
    assert.equal(save.status,200,JSON.stringify(save.body));
    assert.equal(save.body.kind,'saved'); assert.equal(save.body.version,1);

    const stale=await post('/bff/drafts/save',{chapterId:'ch_test',baseVersion:0,baseHash:'',content:'基于旧版的内容',allowDowngrade:false});
    assert.equal(stale.status,409,JSON.stringify(stale.body));
    assert.equal(stale.body.error,'stale_base'); assert.equal(stale.body.kind,'stale');
    assert.equal(stale.body.currentVersion,1);

    const after=await get('/bff/chapter/ch_test?projectId=prj_test');
    assert.equal(after.status,200);
    assert.equal(after.body.latestVersion,1);
    assert.equal(after.body.drafts.length,1);
    assert.equal(after.body.drafts[0].content,'正文内容 v1');

    console.log('SMOKE PASS backend=existing sentinel=' + MOCK_VERSION + ' save=v1 stale=409 drafts=1');
  } finally {
    if (lc) await lc.dispose();
    if (mock.listening) mock.close();
    await rm(dataDir,{recursive:true,force:true});
    await rm(tmpNode,{recursive:true,force:true});
  }
}
main().catch(e=>{console.error('SMOKE FAIL:',e && e.message || e);process.exit(1);});
