// 开发冒烟测试：mock 上游（非真实模型 E2E），验证 Node BFF 逻辑。
import { createServer } from 'node:http';
import { start } from './miniapps/novelos-workbench/miniapp/node/server.mjs';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

let drafts = [];
const chapter = { chapter_id:'ch_test', project_id:'prj_test', number:1, title:'第一章', status:'DRAFTED', plan_json:{}, outline_json:null, volume_id:null, created_at:'2026-01-01T00:00:00', updated_at:'2026-01-01T00:00:00' };
const mock = createServer((req,res)=>{
  const u=new URL(req.url,'http://x'); const p=u.pathname;
  const send=(s,o)=>{res.writeHead(s,{'content-type':'application/json'});res.end(JSON.stringify(o));};
  let body=''; req.on('data',c=>body+=c); req.on('end',()=>{
    if(p==='/api/health') return send(200,{status:'ok',version:'test',tables:41});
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
const listen=(s,port)=>new Promise(r=>s.listen(port,'127.0.0.1',r));
async function main(){
  await listen(mock, Number(process.env.SMOKE_UPSTREAM_PORT || 18081));
  const dataDir=await mkdtemp(join(tmpdir(),'novelos-miniapp-smoke-'));
  const ctrl=new AbortController();
  const bffPort = Number(process.env.SMOKE_BFF_PORT || 49153);
  const ctx={pluginRoot:process.cwd(),dataDir,listen:{host:'127.0.0.1',port:bffPort},signal:ctrl.signal,logger:{info(){},error(){}}};
  const lc=await start(ctx);
  const base='http://127.0.0.1:'+bffPort;
  const get=async(p)=>{const r=await fetch(base+p);return {status:r.status,body:await r.json()};};
  const post=async(p,b)=>{const r=await fetch(base+p,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(b)});return {status:r.status,body:await r.json()};};
  const out={};
  // 自动托管后，业务端点要求后端已就绪；mock 上游提供 /api/health，ensure 会识别为复用。
  await post('/bff/backend/ensure',{});
  for(let i=0;i<40;i++){
    out.backendStatus=await get('/bff/backend/status');
    if(out.backendStatus.body.status==='ready'||out.backendStatus.body.status==='failed') break;
    await new Promise(r=>setTimeout(r,50));
  }
  if(out.backendStatus.body.status!=='ready'||out.backendStatus.body.source!=='existing')
    throw new Error('backend ensure failed: '+JSON.stringify(out.backendStatus));
  out.summary=await get('/bff/summary');
  out.aggregate=await get('/bff/chapter/ch_test?projectId=prj_test');
  out.dirtyWrite=await post('/bff/dirty/ch_test',{content:'本地草稿内容',baseVersion:0,baseHash:''});
  out.dirtyRead=await get('/bff/dirty/ch_test');
  out.save=await post('/bff/drafts/save',{chapterId:'ch_test',baseVersion:0,baseHash:'',content:'正文内容 v1',allowDowngrade:false});
  out.stale=await post('/bff/drafts/save',{chapterId:'ch_test',baseVersion:0,baseHash:'',content:'基于旧版的内容',allowDowngrade:false});
  out.aggregateAfter=await get('/bff/chapter/ch_test?projectId=prj_test');
  console.log(JSON.stringify(out,null,2));
  await lc.dispose(); mock.close(); await rm(dataDir,{recursive:true,force:true});
}
main().catch(e=>{console.error(e);process.exit(1);});
