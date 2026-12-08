import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type {
  Project, Chapter, Draft, WorkflowRun, Volume, Character, QualityReport,
  ProjectCreatePayload, ChapterCreatePayload, WorkflowStartPayload, ResumeRequestPayload
} from '@web/api/types';
import { getPipelineStepStates, type WorkflowAction } from '@web/utils/chapterState';
import { extractPausePayload } from '@web/utils/pausePayload';
import { extractApiDetail } from './lib/apiError';

class ApiErr extends Error {
  status: number; detail: string;
  constructor(status: number, detail: string) { super('HTTP ' + status + ': ' + detail); this.status = status; this.detail = detail; }
}

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const url = path.startsWith('/bff/') ? path : ('/api' + path);
  const res = await fetch(url, { headers: { 'content-type': 'application/json' }, ...init });
  if (!res.ok) {
    let detail = res.statusText || 'HTTP ' + res.status;
    const txt = await res.text().catch(() => '');
    detail = extractApiDetail(txt, detail);
    throw new ApiErr(res.status, detail);
  }
  const ct = res.headers.get('content-type') || '';
  if (ct.includes('json')) return res.json() as Promise<T>;
  return (await res.text()) as unknown as T;
}

type ProjectTemplate = { key: string; label: string; genre: string; premise: string; writingBible: string };

// 新建小说模板：预填题材/前提/写作圣经；书名始终由用户填写。
// 写作圣经是具体可执行的长期铁律（视角/体系/禁写/节奏/语感），不是空泛套话。
const PROJECT_TEMPLATES: ProjectTemplate[] = [
  { key: 'blank', label: '空白（自定义）', genre: '', premise: '', writingBible: '' },
  {
    key: 'xianxia', label: '东方仙侠', genre: '东方仙侠',
    premise: '一个没有灵根的杂役，在宗门废库里捡到半枚残破玉简，发现所谓的「修行」是一场延续千年的骗局。',
    writingBible: '视角：第三人称限知，只写主角能感知到的事。\n力量体系：境界只用炼气、筑基、金丹，不中途新增；每次突破都要付出明确代价。\n禁写：不出现系统、穿越、签到，不用现代网络用语。\n节奏：每章一个目标加一个反转，章末留悬念。\n语感：短句白描动作，情绪靠细节承载，少用形容词。'
  },
  {
    key: 'urban', label: '都市现实', genre: '都市',
    premise: '一位中年程序员在被裁员的当天，发现公司用他三年前写的一段代码，做了一件他无法解释的事。',
    writingBible: '视角：第一人称，口语化但不口水。\n现实约束：不写无解释的暴富，收入与消费符合普通工薪水平。\n禁写：不出现超能力、重生、读心；冲突靠人物性格与选择推动。\n节奏：每章围绕一个具体事件，结尾留未决问题。\n语感：对话推动情节，内心独白克制。'
  },
  {
    key: 'mystery', label: '悬疑推理', genre: '悬疑',
    premise: '一具出现在封闭美术馆里的尸体，身上没有任何伤口，唯一的线索是展签上被改错的一个年份。',
    writingBible: '视角：第三人称，可在侦探与嫌疑人视角间切换，但单章视角统一。\n线索纪律：所有线索必须先在正文出现，诡计不能依赖读者不知道的信息。\n禁写：不用「突然想起」「其实是」这类解释捷径，不靠巧合破案。\n节奏：每章至少抛出一个新问题，答案延后到后续章节。\n语感：冷叙述，少形容词，时间地点物品要精确。'
  },
  {
    key: 'scifi', label: '科幻', genre: '科幻',
    premise: '人类第一次与外星文明通话，收到的不是问候，而是一份精确到秒、关于地球未来三十年的日程表。',
    writingBible: '视角：第三人称限知。\n设定纪律：核心技术只设一条硬规则，全篇不自相矛盾，技术后果必须写清楚。\n禁写：不堆砌「黑科技」「量子」等词，不出现无法解释的超自然力。\n节奏：每章推进一个技术问题或伦理困境。\n语感：克制理性，靠细节建立可信度，避免抒情。'
  },
  {
    key: 'romance', label: '言情', genre: '言情',
    premise: '两个在同一家旧书店工作的人，因为一本被反复借还的绝版书，发现彼此十年前留在页边的批注。',
    writingBible: '视角：第三人称限知，交替贴近两位主角，但单个场景只用一个视角。\n情感纪律：感情推进靠具体事件与选择，不靠直白告白堆砌。\n禁写：不写霸总式无理由宠溺，不靠狗血误会拖延，不用网络言情套路词。\n节奏：每章有一次关系推进或一次真实冲突。\n语感：细腻但不煽情，用日常细节承载情绪。'
  }
];

type Summary = { reachable: boolean; modelReady: boolean; missing: string[]; counts: Record<string, number>; health: any };
type BackendStatus = {
  status: 'idle' | 'checking' | 'starting' | 'ready' | 'failed';
  source: 'existing' | 'miniapp' | null; pid: number | null;
  projectRoot: string | null; python: string | null; port: number;
  reason: string | null; attempts: number;
  config: { projectRoot: string | null; port: number; python: string | null; detected: boolean };
};
type ChapterAgg = {
  chapter: Chapter; drafts: Draft[]; latestVersion: number; latestHash: string;
  quality: QualityReport | null; activeRun: WorkflowRun | null; pausedRun: WorkflowRun | null;
  unreviewedDraft: number | null; dirty: { content: string; baseVersion: number | null; baseHash: string; dirty?: boolean; updatedAt: string } | null;
};
type Conflict = { reason: string; currentVersion: number; currentHash: string; currentContent: string };

const STATUS_LABEL: Record<string, string> = {
  PLANNED: '待计划', DRAFTED: '草稿', REVIEWED: '待提交', COMMITTED: '已提交', RELEASED: '已发布'
};

type HostModel = { providerId: string; modelId: string; displayName: string };

export default function App() {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [backend, setBackend] = useState<BackendStatus | null>(null);
  const [configOpen, setConfigOpen] = useState(false);
  const [configForm, setConfigForm] = useState({ projectRoot: '', port: '18081' });
  const [hostModels, setHostModels] = useState<HostModel[]>([]);
  const [hostDefaultModel, setHostDefaultModel] = useState<HostModel | null>(null);
  const [selectedModelKey, setSelectedModelKey] = useState<string>('');
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<string>('');
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [volumes, setVolumes] = useState<Volume[]>([]);
  const [chapterId, setChapterId] = useState<string>('');
  const [agg, setAgg] = useState<ChapterAgg | null>(null);
  const [runDetail, setRunDetail] = useState<WorkflowRun | null>(null);
  const [content, setContent] = useState('');
  const [baseVersion, setBaseVersion] = useState<number | null>(null);
  const [baseHash, setBaseHash] = useState('');
  const [dirty, setDirty] = useState(false);
  const [saveState, setSaveState] = useState<'idle' | 'dirty' | 'saving' | 'error'>('idle');
  const [conflict, setConflict] = useState<Conflict | null>(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [tab, setTab] = useState<'context' | 'settings' | 'quality' | 'run' | 'export'>('context');
  const [characters, setCharacters] = useState<Character[]>([]);
  const [initStatus, setInitStatus] = useState<any>(null);
  const [newProjectOpen, setNewProjectOpen] = useState(false);
  const [newChapterOpen, setNewChapterOpen] = useState(false);
  const [reviewedConfirm, setReviewedConfirm] = useState(false);
  const [compareOpen, setCompareOpen] = useState(false);
  const [reviseNote, setReviseNote] = useState('');
  const [projForm, setProjForm] = useState({ name: '', genre: '', premise: '', writing_bible: '' });
  const [selectedTemplate, setSelectedTemplate] = useState('blank');
  const [formEdited, setFormEdited] = useState(false);
  const [chapForm, setChapForm] = useState({ number: 1, title: '' });
  const lastSavedRef = useRef('');
  const contentRef = useRef('');
  const saveTimer = useRef<number | null>(null);
  const esRef = useRef<EventSource | null>(null);
  const bootstrappedRef = useRef(false);
  const backendPollRef = useRef<number | null>(null);

  const showError = (e: unknown) => setError(e instanceof ApiErr ? e.detail : String(e instanceof Error ? e.message : e));

  const loadProjects = useCallback(async () => {
    try { const list = await api<Project[]>('/projects'); setProjects(list); return list; }
    catch (e) { showError(e); return []; }
  }, []);

  const bootstrap = useCallback(async () => {
    if (bootstrappedRef.current) return;
    bootstrappedRef.current = true;
    try { setSummary(await api<Summary>('/bff/summary')); } catch { /* 后端状态条已给出原因 */ }
    try {
      const mm = await api<{ available: boolean; models: HostModel[]; default: HostModel | null }>('/bff/agent/models');
      if (mm.available) {
        setHostModels(mm.models || []);
        const def = mm.default;
        setHostDefaultModel(def);
        setSelectedModelKey(def ? def.providerId + '|' + def.modelId : ((mm.models[0] ? mm.models[0].providerId + '|' + mm.models[0].modelId : '')));
      }
    } catch { /* 宿主 Agent API 不可用时静默，工作流会给出明确错误 */ }
    const list = await loadProjects();
    let prefs: any = {};
    try { prefs = await api<any>('/bff/prefs'); } catch { /* ignore */ }
    const pid = prefs.projectId && list.find(p => p.project_id === prefs.projectId) ? prefs.projectId : (list[0]?.project_id || '');
    if (pid) setProjectId(pid);
  }, [loadProjects]);

  const pollBackend = useCallback(() => {
    if (backendPollRef.current) window.clearInterval(backendPollRef.current);
    backendPollRef.current = window.setInterval(async () => {
      try {
        const st = await api<BackendStatus>('/bff/backend/status');
        setBackend(st);
        if (st.status !== 'checking' && st.status !== 'starting') {
          if (backendPollRef.current) window.clearInterval(backendPollRef.current);
          backendPollRef.current = null;
        }
      } catch { /* 保持轮询直到有明确结果 */ }
    }, 1200);
  }, []);

  // 打开页面即自动检查/启动后端；就绪后才加载业务数据，避免空白页与裸 502。
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        let st = await api<BackendStatus>('/bff/backend/status');
        if (cancelled) return;
        setBackend(st);
        if (st.status === 'idle' || st.status === 'failed') {
          await api('/bff/backend/ensure', { method: 'POST' });
          if (cancelled) return;
          st = await api<BackendStatus>('/bff/backend/status');
          setBackend(st);
        }
        if (st.status === 'checking' || st.status === 'starting') pollBackend();
      } catch (e) {
        if (!cancelled) {
          showError(e);
          setBackend({ status: 'failed', reason: '无法连接 Mini App 服务本身', source: null, pid: null, projectRoot: null, python: null, port: 18081, attempts: 0, config: { projectRoot: null, port: 18081, python: null, detected: false } });
        }
      }
    })();
    return () => {
      cancelled = true;
      if (backendPollRef.current) window.clearInterval(backendPollRef.current);
      if (saveTimer.current) window.clearTimeout(saveTimer.current);
      esRef.current?.close();
    };
  }, [pollBackend]);

  useEffect(() => { if (backend?.status === 'ready') void bootstrap(); }, [backend, bootstrap]);

  const retryBackend = useCallback(async () => {
    bootstrappedRef.current = false;
    setBackend(null);
    try {
      await api('/bff/backend/retry', { method: 'POST' });
      const st = await api<BackendStatus>('/bff/backend/status');
      setBackend(st);
      if (st.status === 'checking' || st.status === 'starting') pollBackend();
    } catch (e) { showError(e); }
  }, [pollBackend]);

  const openConfig = useCallback(async () => {
    try {
      const cfg = await api<{ projectRoot: string | null; port: number }>('/bff/backend/config');
      setConfigForm({ projectRoot: cfg.projectRoot || '', port: String(cfg.port || 18081) });
      setConfigOpen(true);
    } catch (e) { showError(e); }
  }, []);

  const saveConfig = useCallback(async () => {
    try {
      await api('/bff/backend/config', { method: 'POST', body: JSON.stringify({ projectRoot: configForm.projectRoot.trim(), port: Number(configForm.port) }) });
      setConfigOpen(false);
      bootstrappedRef.current = false;
      const st = await api<BackendStatus>('/bff/backend/status');
      setBackend(st);
      await api('/bff/backend/ensure', { method: 'POST' });
      const st2 = await api<BackendStatus>('/bff/backend/status');
      setBackend(st2);
      if (st2.status === 'checking' || st2.status === 'starting') pollBackend();
    } catch (e) { showError(e); }
  }, [configForm, pollBackend]);

  const loadProjectData = useCallback(async (pid: string) => {
    if (!pid) return;
    try {
      const [chs, vols, st, chars] = await Promise.all([
        api<Chapter[]>('/projects/' + pid + '/chapters'),
        api<Volume[]>('/projects/' + pid + '/volumes').catch(() => [] as Volume[]),
        api<any>('/projects/' + pid + '/init-status').catch(() => null),
        api<Character[]>('/projects/' + pid + '/characters').catch(() => [] as Character[])
      ]);
      setChapters(chs); setVolumes(vols); setInitStatus(st); setCharacters(chars);
      if (chs.length) {
        let cid = chs[0].chapter_id;
        try { const prefs = await api<any>('/bff/prefs'); if (prefs.chapterId && chs.some(c => c.chapter_id === prefs.chapterId)) cid = prefs.chapterId; } catch { /* ignore */ }
        setChapterId(cid);
      } else { setChapterId(''); setAgg(null); }
    } catch (e) { showError(e); }
  }, []);

  useEffect(() => { if (projectId) loadProjectData(projectId); }, [projectId, loadProjectData]);

  const loadChapter = useCallback(async (cid: string, pid: string) => {
    if (!cid) return;
    try {
      const a = await api<ChapterAgg>('/bff/chapter/' + encodeURIComponent(cid) + '?projectId=' + encodeURIComponent(pid));
      setAgg(a);
      const dirtyContent = a.dirty && a.dirty.dirty ? a.dirty.content : null;
      const initial = dirtyContent !== null ? dirtyContent : (a.drafts[0]?.content || '');
      setContent(initial); contentRef.current = initial; lastSavedRef.current = a.drafts[0]?.content || '';
      setBaseVersion(a.dirty && a.dirty.baseVersion !== null && a.dirty.baseVersion !== undefined ? a.dirty.baseVersion : a.latestVersion);
      setBaseHash(a.dirty && a.dirty.baseHash ? a.dirty.baseHash : a.latestHash);
      setDirty(dirtyContent !== null && dirtyContent !== (a.drafts[0]?.content || ''));
      setSaveState('idle');
      if (a.activeRun || a.pausedRun) {
        const rid = (a.pausedRun || a.activeRun)!.run_id;
        api<WorkflowRun>('/runs/' + rid).then(setRunDetail).catch(() => setRunDetail(null));
      } else setRunDetail(null);
    } catch (e) { showError(e); }
  }, []);

  useEffect(() => { if (chapterId && projectId) loadChapter(chapterId, projectId); }, [chapterId, projectId, loadChapter]);

  const persistPrefs = useCallback(async (pid: string, cid: string) => {
    try { await api('/bff/prefs', { method: 'POST', body: JSON.stringify({ projectId: pid, chapterId: cid }) }); } catch { /* ignore */ }
  }, []);

  useEffect(() => { if (projectId) persistPrefs(projectId, chapterId); }, [projectId, chapterId, persistPrefs]);

  // SSE run 推送 + 兜底轮询
  useEffect(() => {
    if (!projectId) return;
    esRef.current?.close();
    const es = new EventSource('/bff/events?projectId=' + encodeURIComponent(projectId));
    es.onmessage = (ev) => {
      try {
        const runs = JSON.parse(ev.data);
        if (!Array.isArray(runs)) return;
        if (chapterId) {
          const hit = runs.find((r: WorkflowRun) => r.chapter_id === chapterId && (r.status === 'RUNNING' || r.status === 'PAUSED' || r.status === 'COMPLETED' || r.status === 'FAILED' || r.status === 'CANCELLED'));
          if (hit) loadChapter(chapterId, projectId);
        }
      } catch { /* ignore malformed event */ }
    };
    esRef.current = es;
    const fallback = window.setInterval(() => { if (chapterId) loadChapter(chapterId, projectId); }, 8000);
    return () => { es.close(); window.clearInterval(fallback); };
  }, [projectId, chapterId, loadChapter]);

  // 本地 dirty 自动保存：只写 dataDir，绝不自动 POST 主库 draft
  useEffect(() => {
    if (!chapterId || !agg) return;
    if (contentRef.current === content) return;
    contentRef.current = content;
    if (saveTimer.current) window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(async () => {
      try {
        await api('/bff/dirty/' + encodeURIComponent(chapterId), {
          method: 'POST', body: JSON.stringify({ content, baseVersion, baseHash })
        });
        setDirty(true); setSaveState('dirty');
      } catch (e) { showError(e); setSaveState('error'); }
    }, 1000);
    return () => { if (saveTimer.current) window.clearTimeout(saveTimer.current); };
  }, [content, chapterId, agg, baseVersion, baseHash]);

  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === 'hidden' && chapterId && contentRef.current !== lastSavedRef.current) {
        void api('/bff/dirty/' + encodeURIComponent(chapterId), { method: 'POST', body: JSON.stringify({ content: contentRef.current, baseVersion, baseHash }) }).catch(() => {});
      }
    };
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
  }, [chapterId, baseVersion, baseHash]);

  const doSave = useCallback(async (allowDowngrade: boolean) => {
    if (!chapterId) return;
    setBusy('保存新版本'); setError(''); setReviewedConfirm(false);
    try {
      const res = await api<any>('/bff/drafts/save', {
        method: 'POST', body: JSON.stringify({ chapterId, baseVersion, baseHash, content, allowDowngrade })
      });
      setNotice('已保存为草稿 v' + res.version);
      await loadChapter(chapterId, projectId);
      setDirty(false); setSaveState('idle');
    } catch (e) {
      if (e instanceof ApiErr && e.status === 428) { setReviewedConfirm(true); return; }
      if (e instanceof ApiErr && e.status === 409) {
        let info: any = {}; try { info = JSON.parse(e.detail); } catch { /* ignore */ }
        if (info.error === 'stale_base') {
          setConflict({ reason: info.reason || 'base', currentVersion: info.currentVersion ?? 0, currentHash: info.currentHash || '', currentContent: info.currentContent || '' });
          return;
        }
        if (info.error === 'status_not_allowed') {
          setError('当前章节状态 ' + (info.currentStatus || '') + ' 不允许直接保存草稿。请先运行「写作」工作流生成正文，再进行人工改稿。');
          return;
        }
        setError('保存失败（409）：' + e.detail);
        return;
      }
      showError(e); setSaveState('error');
    } finally { setBusy(''); }
  }, [chapterId, baseVersion, baseHash, content, projectId, loadChapter]);

  const onSaveClick = () => {
    if (agg?.chapter.status === 'REVIEWED') { setReviewedConfirm(true); return; }
    void doSave(false);
  };

  const resolveConflict = async (mode: 'refresh' | 'keep') => {
    if (!chapterId) return;
    if (mode === 'refresh') {
      try { await api('/bff/dirty/' + encodeURIComponent(chapterId), { method: 'DELETE' }); } catch { /* ignore */ }
      setConflict(null); setCompareOpen(false); await loadChapter(chapterId, projectId);
      setNotice('已刷新为服务端最新草稿，本地未保存内容已丢弃');
    } else {
      setConflict(null); setCompareOpen(false);
      setNotice('本地未保存内容仍保留在临时缓存；可手动合并后再保存');
    }
  };

  const startWorkflow = async (action: WorkflowAction) => {
    if (!agg || !projectId || !chapterId) return;
    if (!selectedModelKey) { setError('未选择模型：请先在顶部选择 MCode 已配置的模型。'); return; }
    setBusy(action === 'plan' ? '生成计划' : action === 'write' ? '写正文' : action === 'review' ? '审校' : '提交');
    setError('');
    try {
      const proj = projects.find(p => p.project_id === projectId) as any;
      const [pi, mi] = selectedModelKey.split('|');
      const model = { providerId: pi, modelId: mi };
      // 从 MCode 已配置模型列表取 thinking 档位（若有）
      const plan: any = agg.chapter.plan_json || {};
      const planText = action !== 'plan'
        ? ((plan.chapter_goal || '') + '；' + (plan.core_conflict || '') + '；节拍：' + ((plan.key_beats || []).map((b: any) => b.purpose).join(' / ')))
        : '';
      const prose = action === 'review' || action === 'commit' ? (agg.drafts[0]?.content || '').slice(0, 2000) : '';
      const novelCtx: Record<string, unknown> = {
        projectName: proj?.name || '', premise: proj?.premise || '', writingBible: proj?.writing_bible || '',
        chapterNo: agg.chapter.number, chapterTitle: agg.chapter.title || '',
        authorIntent: planText ? proj?.premise || '' : '', targetWordCount: 600,
        plan: planText, prose,
        characterId: characters[0]?.character_id || '', characterName: characters[0]?.name || ''
      };
      const body = { projectId, chapterId, action, model, novelCtx };
      await api('/bff/host-workflow/start', { method: 'POST', body: JSON.stringify(body) });
      setNotice('已用所选宿主模型启动「' + action + '」，等待运行进度…');
      await loadChapter(chapterId, projectId);
    } catch (e) { showError(e); } finally { setBusy(''); }
  };

  const resume = async (human_input: ResumeRequestPayload['human_input']) => {
    if (!runDetail) return;
    setBusy('提交决议'); setError('');
    try {
      await api('/runs/' + runDetail.run_id + '/resume', { method: 'POST', body: JSON.stringify({ human_input }) });
      setNotice('决议已提交'); setReviseNote('');
      await loadChapter(chapterId, projectId);
    } catch (e) { showError(e); } finally { setBusy(''); }
  };

  // 切换模板：书名永不覆盖；若用户已手动编辑题材/前提/圣经，先确认再覆盖，取消则保持原选择。
  const applyTemplate = (key: string) => {
    if (key === selectedTemplate) return;
    const t = PROJECT_TEMPLATES.find(x => x.key === key);
    if (!t) return;
    if (formEdited && !window.confirm('切换模板会覆盖已填写的题材、一句话前提和写作圣经（书名保留）。确定继续？')) return;
    setSelectedTemplate(key);
    setProjForm(prev => ({ name: prev.name, genre: t.genre, premise: t.premise, writing_bible: t.writingBible }));
    setFormEdited(false);
  };

  const createProject = async () => {
    if (!projForm.name.trim()) return;
    setBusy('新建小说');
    try {
      const payload: ProjectCreatePayload = {
        name: projForm.name.trim(), genre: projForm.genre.trim() || null,
        premise: projForm.premise.trim() || null, writing_bible: projForm.writing_bible.trim() || null
      };
      const created = await api<Project>('/projects', { method: 'POST', body: JSON.stringify(payload) });
      setNewProjectOpen(false); setProjForm({ name: '', genre: '', premise: '', writing_bible: '' }); setSelectedTemplate('blank'); setFormEdited(false);
      await loadProjects(); setProjectId(created.project_id);
    } catch (e) { showError(e); } finally { setBusy(''); }
  };

  const createChapter = async () => {
    if (!projectId || chapForm.number < 1) return;
    setBusy('新建章节');
    try {
      const payload: ChapterCreatePayload = { number: chapForm.number, title: chapForm.title.trim() || null };
      const created = await api<Chapter>('/projects/' + projectId + '/chapters', { method: 'POST', body: JSON.stringify(payload) });
      setNewChapterOpen(false); setChapForm({ number: chapForm.number + 1, title: '' });
      await loadProjectData(projectId); setChapterId(created.chapter_id);
    } catch (e) { showError(e); } finally { setBusy(''); }
  };

  const triggerInit = async () => {
    if (!projectId) return;
    setBusy('生成设定与大纲');
    try {
      await api('/projects/init', { method: 'POST', body: JSON.stringify({
        project_id: projectId, brief: { premise: projForm.premise || undefined }, step_mode: false
      }) });
      setNotice('设定生成任务已启动');
      await loadProjectData(projectId);
    } catch (e) { showError(e); } finally { setBusy(''); }
  };

  const download = async (format: 'txt' | 'docx' | 'fanqie') => {
    if (!projectId) return;
    setBusy('导出 ' + format);
    try {
      const res = await fetch('/api/projects/' + projectId + '/export?format=' + format);
      if (!res.ok) { const t = await res.text(); throw new Error(t.slice(0, 300)); }
      const blob = await res.blob();
      const cd = res.headers.get('content-disposition') || '';
      const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
      const name = m ? decodeURIComponent(m[1]) : ('novelos.' + format);
      const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    } catch (e) { showError(e); } finally { setBusy(''); }
  };

  const steps = useMemo(() => agg ? getPipelineStepStates({ chapterStatus: agg.chapter.status, hasPlan: !!agg.chapter.plan_json && Object.keys(agg.chapter.plan_json).length > 0 }) : null, [agg]);
  const pausePayload = useMemo(() => runDetail ? extractPausePayload(runDetail.checkpoint_json, runDetail.current_node) : null, [runDetail]);
  const active = !!agg?.activeRun;
  const chapterStatus = agg?.chapter.status || 'PLANNED';
  const backendReady = backend?.status === 'ready';
  const canPlan = backendReady && !active && chapterStatus === 'PLANNED';
  const canWrite = backendReady && !active && (chapterStatus === 'PLANNED' || chapterStatus === 'DRAFTED');
  const canReview = backendReady && !active && chapterStatus === 'DRAFTED';
  const canCommit = backendReady && !active && chapterStatus === 'REVIEWED' && !agg?.unreviewedDraft;

  const groupedVolumes = useMemo(() => {
    const byVol = new Map<string, Chapter[]>();
    for (const c of chapters) { const k = c.volume_id || '_none'; if (!byVol.has(k)) byVol.set(k, []); byVol.get(k)!.push(c); }
    return Array.from(byVol.entries()).sort((a, b) => (a[0] === '_none' ? 1 : b[0] === '_none' ? -1 : 0));
  }, [chapters]);

  const backendLabel = (b: BackendStatus | null) => {
    if (!b) return '正在检查后端…';
    if (b.status === 'checking') return '正在检查 NovelOS 后端…';
    if (b.status === 'starting') return '正在启动 NovelOS 后端…（首次约需 30 秒）';
    if (b.status === 'ready') return b.source === 'miniapp' ? 'Mini App 已启动 NovelOS 后端' : '已连接现有 NovelOS 后端';
    if (b.status === 'failed') return '后端启动失败：' + (b.reason || '未知原因').slice(0, 160);
    return '后端未就绪';
  };
  const backendClass = !backend ? 'checking' : backend.status === 'ready' ? 'ok' : backend.status === 'failed' ? 'err' : 'starting';

  return (
    <div className="app">
      <header className="topbar">
        <h1>NovelOS 写作工作台</h1>
        <select aria-label="选择小说" value={projectId} onChange={(e) => setProjectId(e.target.value)}>
          <option value="">— 选择小说 —</option>
          {projects.map(p => <option key={p.project_id} value={p.project_id}>{p.name}</option>)}
        </select>
        <button className="btn sm" onClick={() => { setProjForm({ name: '', genre: '', premise: '', writing_bible: '' }); setSelectedTemplate('blank'); setFormEdited(false); setNewProjectOpen(true); }}>+ 新建小说</button>
        <span className={'badge ' + backendClass} role="status" title={backend?.reason || undefined}>{backendLabel(backend)}</span>
        {backend?.status === 'failed' && <button className="btn sm" onClick={retryBackend}>重试启动</button>}
        <button className="btn sm" onClick={openConfig} title="查看或修改 NovelOS 项目路径与端口">后端设置</button>
        {hostModels.length > 0 && (
          <select aria-label="写作模型" value={selectedModelKey} onChange={(e) => setSelectedModelKey(e.target.value)} title="使用 MCode 已配置的模型">
            {hostModels.map(m => <option key={m.providerId + '|' + m.modelId} value={m.providerId + '|' + m.modelId}>{m.displayName}</option>)}
          </select>
        )}
        {active && <span className="badge warn">任务运行中</span>}
        <span className="spacer" />
        {notice && <span className="badge ok" role="status">{notice}</span>}
      </header>

      <div className="pipeline" role="navigation" aria-label="章节流水线">
        {(['plan', 'write', 'review', 'commit'] as WorkflowAction[]).map((a, i) => {
          const st = steps ? steps[a] : 'todo';
          const enabled = a === 'plan' ? canPlan : a === 'write' ? canWrite : a === 'review' ? canReview : canCommit;
          const label = ['计划', '写作', '审校', '提交'][i];
          return <button key={a} className={'pipe-step ' + st} disabled={!enabled || !!busy} onClick={() => startWorkflow(a)} aria-label={'运行 ' + label}>
            {i + 1}. {label} <span className="status-dot" />
          </button>;
        })}
        {agg && <span className="badge">当前：{STATUS_LABEL[chapterStatus] || chapterStatus}</span>}
        {agg?.unreviewedDraft ? <span className="badge err">存在审后新草稿 v{agg.unreviewedDraft}（提交已锁）</span> : null}
      </div>

      {backend?.status === 'failed' && <div className="alert error" role="alert">
        NovelOS 后端未就绪，写作功能暂不可用。{backend.reason}
        <button className="btn sm" style={{ marginLeft: 8 }} onClick={retryBackend}>重试启动</button>
        <button className="btn sm" style={{ marginLeft: 8 }} onClick={openConfig}>修改项目路径</button>
      </div>}
      {error && <div className="alert error" role="alert">{error} <button className="btn sm" onClick={() => setError('')}>关闭</button></div>}

      <div className="workbench">
        <aside className="pane left" aria-label="章节导航">
          <div className="section-title">卷 / 章节</div>
          {groupedVolumes.map(([vid, chs]) => (
            <div key={vid}>
              <div className="section-title">{volumes.find(v => v.volume_id === vid)?.title || (vid === '_none' ? '未分卷' : '卷')}</div>
              {chs.slice().sort((a, b) => a.number - b.number).map(c => (
                <div key={c.chapter_id} className={'tree-item ' + (c.chapter_id === chapterId ? 'active' : '')}
                     role="button" tabIndex={0} onClick={() => setChapterId(c.chapter_id)}
                     onKeyDown={(e) => { if (e.key === 'Enter') setChapterId(c.chapter_id); }}>
                  <span className={'status-dot ' + c.status} />
                  <span className="num">{c.number}</span>
                  <span>{c.title || '(无题)'}</span>
                </div>
              ))}
            </div>
          ))}
          {!chapters.length && <div className="save-state">该小说还没有章节。</div>}
          <button className="btn sm" style={{ marginTop: 10 }} disabled={!projectId} onClick={() => setNewChapterOpen(true)}>+ 新建章节</button>

          <div className="section-title">草稿版本</div>
          {(agg?.drafts || []).slice().reverse().map(d => (
            <div key={d.draft_id} className="list-row">v{d.version} · {d.created_by} · {new Date(d.created_at).toLocaleString()}</div>
          ))}
        </aside>

        <main className="pane center" aria-label="正文编辑器">
          <div className="editor-head">
            <strong>{agg ? (agg.chapter.title || ('第 ' + agg.chapter.number + ' 章')) : '未选择章节'}</strong>
            <span className={'badge ' + (dirty || saveState === 'dirty' ? 'warn' : 'ok')}>
              {dirty || saveState === 'dirty' ? '本地未保存缓存' : '已与服务端草稿一致'}
            </span>
            <span className="save-state">基准 v{baseVersion ?? 0} · hash {baseHash.slice(0, 8) || '—'}</span>
          </div>
          <textarea className="editor" aria-label="正文编辑区" value={content} onChange={(e) => setContent(e.target.value)}
                    placeholder={agg ? '在此写作。自动保存只写本地临时缓存；请点“保存为新版本”写入 NovelOS 主库。' : '请先选择章节'} />
          <div className="editor-foot">
            <button className="btn primary" disabled={!agg || !!busy} onClick={onSaveClick}>保存为新版本</button>
            <span className={'save-state ' + (saveState === 'error' ? 'error' : '')}>
              {busy ? '处理中：' + busy : dirty ? '本地有未保存内容（临时缓存，未进主库）' : saveState === 'error' ? '保存失败' : '无未保存改动'}
            </span>
            <span className="spacer" />
            <button className="btn sm" disabled={!chapterId} onClick={async () => { try { await api('/bff/dirty/' + encodeURIComponent(chapterId), { method: 'DELETE' }); setDirty(false); setContent(agg?.drafts[0]?.content || ''); contentRef.current = content; } catch (e) { showError(e); } }}>丢弃本地缓存</button>
          </div>

          {runDetail && (runDetail.status === 'PAUSED' || active) && (
            <div className="card" aria-live="polite">
              <h4>运行进度 · {runDetail.label || runDetail.run_id}</h4>
              <div className="kv"><span>状态</span><span>{runDetail.status}</span></div>
              <div className="kv"><span>当前节点</span><span>{runDetail.current_node || '—'}</span></div>
              {runDetail.error && <div className="alert error">{runDetail.error}</div>}
              {runDetail.status === 'PAUSED' && pausePayload && (
                <div className="alert warn">
                  <div>人工审批：{String(pausePayload.message || pausePayload.stage || '请审阅后决议')}</div>
                  <div style={{ display: 'flex', gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
                    <button className="btn primary sm" disabled={!!busy} onClick={() => resume({ approved: true })}>批准</button>
                    <button className="btn sm" disabled={!!busy} onClick={() => resume({ approved: false })}>拒绝</button>
                  </div>
                  <div className="field" style={{ marginTop: 8 }}>
                    <label>驳回并改稿（可选填写意见）</label>
                    <textarea rows={2} value={reviseNote} onChange={(e) => setReviseNote(e.target.value)} placeholder="给 writer 的改稿意见" />
                  </div>
                  <button className="btn sm" disabled={!!busy} onClick={() => resume({ approved: false, revise: true, note: reviseNote || undefined })}>驳回并改稿</button>
                </div>
              )}
              {runDetail.status === 'FAILED' && <div className="alert error">任务失败：{runDetail.error || '未知错误'}。可修正后重新启动对应工作流。</div>}
            </div>
          )}
        </main>

        <aside className="pane right" aria-label="上下文与工具">
          <div className="tabs">
            {(['context', 'settings', 'quality', 'run', 'export'] as const).map(t => (
              <button key={t} className={'tab ' + (tab === t ? 'active' : '')} onClick={() => setTab(t)}>
                {{ context: '上下文', settings: '设定', quality: '质量', run: '运行', export: '导出' }[t]}
              </button>
            ))}
          </div>

          {tab === 'context' && <>
            <div className="card"><h4>本章计划</h4>
              <pre style={{ whiteSpace: 'pre-wrap', fontSize: 12, margin: 0 }}>{agg ? JSON.stringify(agg.chapter.plan_json, null, 2).slice(0, 1600) : '—'}</pre>
            </div>
            <div className="card"><h4>策展大纲</h4>
              <pre style={{ whiteSpace: 'pre-wrap', fontSize: 12, margin: 0 }}>{agg?.chapter.outline_json ? JSON.stringify(agg.chapter.outline_json, null, 2).slice(0, 1200) : '尚未策展'}</pre>
            </div>
            <div className="card"><h4>人物 / 伏笔线索</h4>
              {characters.slice(0, 8).map(c => <div key={c.character_id} className="list-row">{c.name} · {c.role}</div>)}
              {!characters.length && <div className="save-state">暂无人物设定</div>}
            </div>
          </>}

          {tab === 'settings' && <>
            <div className="card"><h4>初始化覆盖度</h4>
              {initStatus?.stages?.map((s: any) => <div className="kv" key={s.stage}><span>{s.label}</span><span>{s.done ? '已完成' : '未完成'}</span></div>)}
              <button className="btn sm" style={{ marginTop: 8 }} disabled={!projectId || !!busy} onClick={triggerInit}>生成设定与大纲</button>
              <div className="save-state" style={{ marginTop: 6 }}>生成任务同样走 NovelOS 工作流，需模型已配置。</div>
            </div>
            <div className="card"><h4>角色（{characters.length}）</h4>
              {characters.map(c => <div key={c.character_id} className="list-row">{c.name} · {c.role}</div>)}
              {!characters.length && <div className="save-state">尚无角色</div>}
            </div>
            <div className="alert info">更完整的设定/人物/伏笔编辑请使用 NovelOS 主前端；本工作台首版提供只读上下文与初始化入口。</div>
          </>}

          {tab === 'quality' && <div className="card">
            <h4>质量报告</h4>
            {agg?.quality ? <>
              <div className="kv"><span>总分</span><span>{agg.quality.overall}</span></div>
              {(agg.quality.issues_json || []).slice(0, 10).map((it: any, i: number) => (
                <div className="list-row" key={i}>{it.severity || it.level} · {it.rule_id || it.rule} · {String(it.message || '').slice(0, 90)}</div>
              ))}
            </> : <div className="save-state">本章暂无质量报告（提交时生成）</div>}
          </div>}

          {tab === 'run' && <div className="card">
            <h4>运行记录</h4>
            {runDetail ? <>
              <div className="kv"><span>run</span><span>{runDetail.run_id.slice(0, 14)}…</span></div>
              <div className="kv"><span>状态</span><span>{runDetail.status}</span></div>
              <div className="kv"><span>节点</span><span>{runDetail.current_node || '—'}</span></div>
            </> : <div className="save-state">当前章节无活跃 run</div>}
          </div>}

          {tab === 'export' && <div className="card">
            <h4>导出</h4>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button className="btn sm" disabled={!projectId || !!busy} onClick={() => download('txt')}>TXT</button>
              <button className="btn sm" disabled={!projectId || !!busy} onClick={() => download('docx')}>DOCX</button>
              <button className="btn sm" disabled={!projectId || !!busy} onClick={() => download('fanqie')}>番茄投稿包</button>
            </div>
            <div className="save-state" style={{ marginTop: 8 }}>导出直接调用 NovelOS /api/projects/{'{pid}'}/export，文件由 Node 透传。</div>
          </div>}
        </aside>
      </div>

      {newProjectOpen && <div className="modal-backdrop"><div className="modal" role="dialog" aria-modal="true" aria-label="新建小说">
        <h3>新建小说</h3>
        <div className="field"><label>书名</label><input value={projForm.name} onChange={e => setProjForm({ ...projForm, name: e.target.value })} /></div>
        <div className="field"><label>模板</label><select aria-label="小说模板" value={selectedTemplate} onChange={e => applyTemplate(e.target.value)}>
          {PROJECT_TEMPLATES.map(t => <option key={t.key} value={t.key}>{t.label}</option>)}
        </select></div>
        <div className="field"><label>题材</label><input value={projForm.genre} onChange={e => { setProjForm({ ...projForm, genre: e.target.value }); setFormEdited(true); }} /></div>
        <div className="field"><label>一句话前提</label><textarea rows={2} value={projForm.premise} onChange={e => { setProjForm({ ...projForm, premise: e.target.value }); setFormEdited(true); }} /></div>
        <div className="field"><label>写作圣经（长期铁律）</label><textarea rows={3} value={projForm.writing_bible} onChange={e => { setProjForm({ ...projForm, writing_bible: e.target.value }); setFormEdited(true); }} /></div>
        <div className="modal-actions"><button className="btn" onClick={() => { setNewProjectOpen(false); setProjForm({ name: '', genre: '', premise: '', writing_bible: '' }); setSelectedTemplate('blank'); setFormEdited(false); }}>取消</button><button className="btn primary" disabled={!!busy || !projForm.name.trim()} onClick={createProject}>创建</button></div>
      </div></div>}

      {newChapterOpen && <div className="modal-backdrop"><div className="modal" role="dialog" aria-modal="true" aria-label="新建章节">
        <h3>新建章节</h3>
        <div className="field"><label>章号</label><input type="number" min={1} value={chapForm.number} onChange={e => setChapForm({ ...chapForm, number: Number(e.target.value) })} /></div>
        <div className="field"><label>标题</label><input value={chapForm.title} onChange={e => setChapForm({ ...chapForm, title: e.target.value })} /></div>
        <div className="modal-actions"><button className="btn" onClick={() => setNewChapterOpen(false)}>取消</button><button className="btn primary" disabled={!!busy} onClick={createChapter}>创建</button></div>
      </div></div>}

      {reviewedConfirm && <div className="modal-backdrop"><div className="modal" role="dialog" aria-modal="true" aria-label="确认降级">
        <h3>确认保存新版本？</h3>
        <div className="alert warn">本章当前为 REVIEWED。保存新草稿会把章节状态降回 DRAFTED，并且需要重新审校后才能提交。</div>
        <div className="modal-actions"><button className="btn" onClick={() => setReviewedConfirm(false)}>取消</button><button className="btn primary" onClick={() => doSave(true)}>确认保存并降级</button></div>
      </div></div>}

      {conflict && <div className="modal-backdrop"><div className="modal" role="dialog" aria-modal="true" aria-label="保存冲突">
        <h3>保存冲突：服务端草稿已变化</h3>
        <div className="alert error">预检发现基准不一致（{conflict.reason}）：本地基准 v{baseVersion ?? 0}，服务端当前 v{conflict.currentVersion}。BFF 锁只覆盖本 Mini App 进程，仍可能与 NovelOS 原前端并发。</div>
        <div className="modal-actions" style={{ justifyContent: 'flex-start' }}>
          <button className="btn" onClick={() => resolveConflict('refresh')}>刷新为服务端最新（丢弃本地未保存）</button>
          <button className="btn" onClick={() => setCompareOpen(true)}>对比本地与服务端内容</button>
          <button className="btn primary" onClick={() => resolveConflict('keep')}>保留本地未保存内容</button>
        </div>
        {compareOpen && <div className="diff-grid" style={{ marginTop: 12 }}>
          <div className="field"><label>本地未保存内容</label><textarea readOnly value={content} /></div>
          <div className="field"><label>服务端 v{conflict.currentVersion}</label><textarea readOnly value={conflict.currentContent} /></div>
        </div>}
      </div></div>}

      {configOpen && <div className="modal-backdrop"><div className="modal" role="dialog" aria-modal="true" aria-label="后端设置">
        <h3>NovelOS 后端设置</h3>
        <div className="alert info">Mini App 先检查本机后端是否已运行；未运行时用该项目目录下 .venv 的 Python 启动 FastAPI。关闭 Mini App 只停止由它启动的进程，不会关闭你原有的后端。</div>
        <div className="field"><label>NovelOS 项目根目录（含 packages/core/api/main.py）</label><input value={configForm.projectRoot} onChange={e => setConfigForm({ ...configForm, projectRoot: e.target.value })} placeholder="例如 d:/zcodeproject/novelos" /></div>
        <div className="field"><label>FastAPI 端口</label><input type="number" min={1024} max={65535} value={configForm.port} onChange={e => setConfigForm({ ...configForm, port: e.target.value })} /></div>
        <div className="modal-actions"><button className="btn" onClick={() => setConfigOpen(false)}>取消</button><button className="btn primary" disabled={!configForm.projectRoot.trim()} onClick={saveConfig}>保存并重新检查</button></div>
      </div></div>}
    </div>
  );
}
