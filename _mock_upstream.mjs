// 开发联调用的 mock NovelOS 上游（非真实模型 E2E，数据在内存中）。
import { createServer } from 'node:http';
const S={projects:[],chapters:[],drafts:new Map(),runs:new Map(),quality:new Map()};
const send=(res,s,o,ct)=>{res.writeHead(s,{'content-type':ct||'application/json'});res.end(ct?o:JSON.stringify(o));};
const server=createServer((req,res)=>{
  const u=new URL(req.url,'http://x'); const p=u.pathname; let body='';
  req.on('data',c=>body+=c); req.on('end',()=>{
    const J=(s,o)=>send(res,s,o);
    if(p==='/api/health') return J(200,{status:'ok',version:'mock',tables:41});
    if(p==='/api/capability-bindings') return J(200,[{capability:'creative_writing',profile_ids:['p1']}]);
    if(p==='/api/agents') return J(200,[{name:'writer',status:'ACTIVE'}]);
    if(p==='/api/model-profiles') return J(200,[{profile_id:'p1',name:'Mock'}]);
    if(p==='/api/projects'&&req.method==='GET') return J(200,S.projects);
    if(p==='/api/projects'&&req.method==='POST'){const b=JSON.parse(body||'{}');const pid='prj_'+(S.projects.length+1);const o={project_id:pid,name:b.name||'未命名',premise:b.premise||null,genre:b.genre||null,writing_bible:b.writing_bible||null,status:'ACTIVE',created_at:new Date().toISOString(),updated_at:new Date().toISOString()};S.projects.push(o);return J(201,o);}
    let m=p.match(/^\/api\/projects\/([^/]+)\/chapters$/);
    if(m&&req.method==='GET') return J(200,S.chapters.filter(c=>c.project_id===m[1]));
    if(m&&req.method==='POST'){const b=JSON.parse(body||'{}');const cid='ch_'+(S.chapters.length+1);const o={chapter_id:cid,project_id:m[1],number:b.number||1,title:b.title||null,plan_json:{},outline_json:null,status:'PLANNED',volume_id:null,created_at:new Date().toISOString(),updated_at:new Date().toISOString()};S.chapters.push(o);return J(201,o);}
    m=p.match(/^\/api\/projects\/([^/]+)\/volumes$/); if(m) return J(200,[]);
    m=p.match(/^\/api\/projects\/([^/]+)\/init-status$/); if(m) return J(200,{stages:[{stage:'premise',label:'题材定位',done:false},{stage:'world',label:'世界观',done:false},{stage:'character',label:'核心角色',done:false},{stage:'outline',label:'卷纲与章节种子',done:false}]});
    m=p.match(/^\/api\/projects\/([^/]+)\/characters$/); if(m) return J(200,[]);
    m=p.match(/^\/api\/projects\/([^/]+)\/runs$/); if(m) return J(200,Array.from(S.runs.values()));
    m=p.match(/^\/api\/projects\/([^/]+)\/chapters\/([^/]+)\/(plan|write|review|commit)$/);
    if(m&&req.method==='POST'){const rid='run_'+(S.runs.size+1);const act=m[3];const ch=S.chapters.find(x=>x.chapter_id===m[2]);if(act==='write'&&ch){ch.status='DRAFTED';ch.updated_at=new Date().toISOString();const list=S.drafts.get(m[2])||[];if(!list.length){list.push({draft_id:'dr_w1',chapter_id:m[2],version:1,content:'（writer 生成的初稿，等待人工修订）',created_by:'agent:writer',prompt_version:'writer-v6',model_id:'mock',created_at:new Date().toISOString()});S.drafts.set(m[2],list);}}const run={run_id:rid,workflow_id:'wf_'+act,workflow_name:'chapter-'+act,chapter_id:m[2],status:act==='review'?'PAUSED':'COMPLETED',current_node:act==='review'?'author_review':null,checkpoint_json:act==='review'?{author_review:{__pause_payload__:{stage:'author_review',message:'请审阅审校报告并决议'}}}:{},error:null,label:act,started_at:new Date().toISOString(),ended_at:new Date().toISOString()};S.runs.set(rid,run);return J(201,{run_id:rid,status:run.status,current_node:run.current_node});}
    m=p.match(/^\/api\/runs\/([^/]+)$/); if(m){const r=S.runs.get(m[1]);return r?J(200,r):J(404,{detail:'not found'});}
    m=p.match(/^\/api\/runs\/([^/]+)\/resume$/);
    if(m&&req.method==='POST'){const r=S.runs.get(m[1]);if(r){r.status='COMPLETED';r.ended_at=new Date().toISOString();}return J(200,{ok:true});}
    m=p.match(/^\/api\/chapters\/([^/]+)\/drafts$/);
    if(m){const cid=m[1];const list=S.drafts.get(cid)||[];if(req.method==='GET')return J(200,list);if(req.method==='POST'){const b=JSON.parse(body||'{}');const d={draft_id:'dr_'+(list.length+1),chapter_id:cid,version:list.length+1,content:b.content||'',created_by:'human',prompt_version:null,model_id:null,created_at:new Date().toISOString()};list.push(d);S.drafts.set(cid,list);return J(201,d);}}
    m=p.match(/^\/api\/chapters\/([^/]+)$/);
    if(m){const c=S.chapters.find(x=>x.chapter_id===m[1]);return c?J(200,c):J(404,{detail:'not found'});}
    m=p.match(/^\/api\/chapters\/([^/]+)\/quality$/); if(m) return J(404,{detail:'no quality report'});
    m=p.match(/^\/api\/projects\/([^/]+)\/export$/); if(m){return send(res,200,'mock export content','text/plain');}
    return J(404,{detail:'not found'});
  });
});
server.listen(18081,'127.0.0.1',()=>console.log('mock upstream listening 18081'));
