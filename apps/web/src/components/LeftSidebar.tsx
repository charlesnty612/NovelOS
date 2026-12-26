import { useEffect, useRef, useState } from 'react';
import {
  Book,
  CHAPTER_STATUS_LABEL,
  CallMetrics,
  ChapterSummary,
  Character,
  LORE_CATEGORY_LABEL,
  LoreEntry,
  PlotThread,
  SearchResult,
  api,
  formatTokens,
} from '../api';
import { MetricsBar } from './MetricsBar';

interface LeftSidebarProps {
  book: Book;
  chapters: ChapterSummary[];
  characters: Character[];
  lore: LoreEntry[];
  threads: PlotThread[];
  activeChapterId: string | null;
  draftStreaming?: boolean;
  onSelectChapter: (chapterId: string) => void;
  onSelectSearchHit?: (chapterId: string, query: string) => void;
  onBookRefresh: () => Promise<void>;
  onUsageRefresh: () => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

const THREAD_CYCLE: Record<string, string> = {
  open: 'escalated',
  escalated: 'resolved',
  resolved: 'open',
  dropped: 'open',
};

const THREAD_STATUS_LABEL: Record<string, string> = {
  open: '未收',
  escalated: '升级',
  resolved: '已收',
  dropped: '放弃',
};

export function LeftSidebar({
  book,
  chapters,
  characters,
  lore,
  threads,
  activeChapterId,
  draftStreaming = false,
  onSelectChapter,
  onSelectSearchHit,
  onBookRefresh,
  onUsageRefresh,
  onNotify,
}: LeftSidebarProps) {
  const [tab, setTab] = useState<'toc' | 'bible' | 'chars' | 'lore'>('toc');

  // Search state
  const [query, setQuery] = useState('');
  const [searchResult, setSearchResult] = useState<SearchResult | null>(null);

  // Batch plan state (streaming + cancellable)
  const [showBatch, setShowBatch] = useState(false);
  const [batchCount, setBatchCount] = useState(3);
  const [batchDir, setBatchDir] = useState('');
  const [batchLoading, setBatchLoading] = useState(false);
  const [batchPhase, setBatchPhase] = useState<'thinking' | 'writing' | 'working'>('working');
  const [batchStageText, setBatchStageText] = useState('');
  const [batchThinkChars, setBatchThinkChars] = useState(0);
  const [batchThinkPreview, setBatchThinkPreview] = useState('');
  const [batchOutputChars, setBatchOutputChars] = useState(0);
  const [batchElapsed, setBatchElapsed] = useState(0);
  const [batchMetrics, setBatchMetrics] = useState<CallMetrics | null>(null);
  const batchAbortRef = useRef<AbortController | null>(null);

  // Bible form
  const [bible, setBible] = useState(book);
  const [savingBible, setSavingBible] = useState(false);
  useEffect(() => setBible(book), [book]);

  // Character editor
  const [editingChar, setEditingChar] = useState<Partial<Character> | null>(null);
  // Thread editor
  const [editingThread, setEditingThread] = useState<Partial<PlotThread> | null>(null);
  // Lore editor
  const [editingLore, setEditingLore] = useState<Partial<LoreEntry> | null>(null);

  useEffect(() => {
    if (!batchLoading) return;
    const t0 = Date.now();
    setBatchElapsed(0);
    const id = window.setInterval(() => setBatchElapsed(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [batchLoading]);

  const handleSearch = async () => {
    const q = query.trim();
    if (!q) {
      setSearchResult(null);
      return;
    }
    try {
      const res = await api.searchBook(book.id, q);
      setSearchResult(res);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '搜索失败', true);
    }
  };

  const handleCreateChapter = async () => {
    try {
      const ch = await api.createChapter(book.id, { title: '新章节' });
      await onBookRefresh();
      onSelectChapter(ch.id);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '新建章节失败', true);
    }
  };

  const handleDeleteChapter = async (e: React.MouseEvent, ch: ChapterSummary) => {
    e.stopPropagation();
    if (!window.confirm(`删除第 ${ch.chapter_no} 章《${ch.title || '未命名'}》？`)) return;
    try {
      await api.deleteChapter(ch.id);
      await onBookRefresh();
      onNotify('章节已删除');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '删除失败', true);
    }
  };

  const handleBatchPlan = async () => {
    const controller = new AbortController();
    batchAbortRef.current = controller;
    setBatchLoading(true);
    setBatchPhase('working');
    setBatchStageText('正在准备批量规划章节细纲…');
    setBatchThinkChars(0);
    setBatchThinkPreview('');
    setBatchOutputChars(0);
    setBatchMetrics(null);
    try {
      const res = await api.planChaptersBatch(
        book.id,
        {
          count: batchCount,
          direction: batchDir.trim(),
        },
        {
          signal: controller.signal,
          onEvent: (ev) => {
            if (ev.type === 'stage') {
              setBatchPhase('working');
              setBatchStageText(ev.message);
            } else if (ev.type === 'thinking') {
              setBatchPhase('thinking');
              setBatchThinkChars((c) => c + ev.text.length);
              setBatchThinkPreview((p) => (p + ev.text).slice(-1400));
            } else if (ev.type === 'delta') {
              setBatchPhase('working');
              setBatchStageText('正在整理批量细纲 JSON…');
              setBatchOutputChars((c) => c + ev.text.length);
            }
          },
        },
      );
      if (res.metrics) setBatchMetrics(res.metrics);
      await onBookRefresh();
      await onUsageRefresh();
      setBatchDir('');
      onNotify(`已规划 ${res.chapters.length} 章细纲`);
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        onNotify('已取消批量规划');
      } else {
        onNotify(err instanceof Error ? err.message : '批量规划失败', true);
      }
    } finally {
      setBatchLoading(false);
      batchAbortRef.current = null;
    }
  };

  const handleSaveBible = async () => {
    setSavingBible(true);
    try {
      await api.updateBook(book.id, {
        title: bible.title,
        genre: bible.genre,
        pov: bible.pov,
        target_chapter_words: Number(bible.target_chapter_words),
        premise: bible.premise,
        writing_rules: bible.writing_rules,
        style_sample: bible.style_sample,
      });
      await onBookRefresh();
      onNotify('书本圣经已保存');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败', true);
    } finally {
      setSavingBible(false);
    }
  };

  const handleSaveChar = async () => {
    if (!editingChar || !editingChar.name?.trim()) {
      onNotify('角色姓名不能为空', true);
      return;
    }
    try {
      if (editingChar.id) {
        await api.updateCharacter(editingChar.id, editingChar);
      } else {
        await api.createCharacter(book.id, editingChar);
      }
      setEditingChar(null);
      await onBookRefresh();
      onNotify('角色已保存');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存角色失败', true);
    }
  };

  const handleSaveThread = async () => {
    if (!editingThread || !editingThread.title?.trim()) {
      onNotify('线索标题不能为空', true);
      return;
    }
    try {
      if (editingThread.id) {
        await api.updateThread(editingThread.id, editingThread);
      } else {
        await api.createThread(book.id, editingThread);
      }
      setEditingThread(null);
      await onBookRefresh();
      onNotify('伏笔/主线已保存');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败', true);
    }
  };

  const handleSaveLore = async () => {
    if (!editingLore || !editingLore.title?.trim()) {
      onNotify('设定标题不能为空', true);
      return;
    }
    try {
      if (editingLore.id) {
        await api.updateLore(editingLore.id, editingLore);
      } else {
        await api.createLore(book.id, editingLore);
      }
      setEditingLore(null);
      await onBookRefresh();
      onNotify('设定已保存');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败', true);
    }
  };

  return (
    <aside className="pane-left">
      <div className="tabs-bar">
        <button
          type="button"
          className={`tab-btn${tab === 'toc' ? ' active' : ''}`}
          onClick={() => setTab('toc')}
        >
          目录
        </button>
        <button
          type="button"
          className={`tab-btn${tab === 'bible' ? ' active' : ''}`}
          onClick={() => setTab('bible')}
        >
          圣经
        </button>
        <button
          type="button"
          className={`tab-btn${tab === 'chars' ? ' active' : ''}`}
          onClick={() => setTab('chars')}
        >
          角色
        </button>
        <button
          type="button"
          className={`tab-btn${tab === 'lore' ? ' active' : ''}`}
          onClick={() => setTab('lore')}
        >
          设定与伏笔
        </button>
      </div>

      <div className="pane-scroll">
        {tab === 'toc' && (
          <>
            <div style={{ display: 'flex', gap: 6 }}>
              <input
                className="input"
                placeholder="全文检索 (FTS5)…"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  if (!e.target.value.trim()) setSearchResult(null);
                }}
                onKeyDown={(e) => e.key === 'Enter' && handleSearch()}
              />
              <button type="button" className="btn btn-sm" onClick={handleSearch}>
                查
              </button>
            </div>

            {searchResult && (
              <div className="item-card">
                <div className="item-card-head">
                  <strong style={{ fontSize: 12 }}>
                    检索命中：{searchResult.chapters.length} 章 · {searchResult.characters.length} 角
                  </strong>
                  <button
                    type="button"
                    className="btn btn-xs btn-ghost"
                    onClick={() => setSearchResult(null)}
                  >
                    收起
                  </button>
                </div>
                {searchResult.chapters.length === 0 && searchResult.characters.length === 0 ? (
                  <span className="muted" style={{ fontSize: 12 }}>未找到匹配内容</span>
                ) : (
                  searchResult.chapters.map((hit) => (
                    <button
                      key={hit.chapter_id}
                      type="button"
                      className="chapter-row"
                      onClick={() => {
                        if (onSelectSearchHit) {
                          onSelectSearchHit(hit.chapter_id, query.trim());
                        } else {
                          onSelectChapter(hit.chapter_id);
                        }
                      }}
                    >
                      <div className="chapter-row-main">
                        <div className="chapter-row-title">
                          第{hit.chapter_no}章《{hit.title || '未命名'}》
                        </div>
                        <div className="muted" style={{ fontSize: 11 }}>{hit.snippet}</div>
                      </div>
                    </button>
                  ))
                )}
              </div>
            )}

            <div style={{ display: 'flex', gap: 6 }}>
              <button
                type="button"
                className="btn btn-sm btn-primary"
                style={{ flex: 1 }}
                onClick={handleCreateChapter}
              >
                + 新建章节
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setShowBatch((v) => !v)}
              >
                ✦ 批量规划
              </button>
            </div>

            {showBatch && (
              <div className="item-card">
                <div className="form-grid-2">
                  <div className="field">
                    <label>新增章数</label>
                    <input
                      type="number"
                      min={1}
                      max={10}
                      className="input mono"
                      value={batchCount}
                      onChange={(e) => setBatchCount(Number(e.target.value))}
                    />
                  </div>
                  <div className="field" style={{ justifyContent: 'flex-end' }}>
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      onClick={handleBatchPlan}
                      disabled={batchLoading}
                    >
                      {batchLoading ? '规划中…' : '生成细纲'}
                    </button>
                  </div>
                </div>
                <input
                  className="input"
                  placeholder="剧情方向（可选）"
                  value={batchDir}
                  onChange={(e) => setBatchDir(e.target.value)}
                />
                <MetricsBar
                  streaming={batchLoading}
                  phase={batchPhase}
                  stageText={batchStageText}
                  elapsedMs={batchElapsed}
                  thinkingChars={batchThinkChars}
                  thinkingPreview={batchThinkPreview}
                  outputChars={batchOutputChars}
                  metrics={batchMetrics}
                  compact
                  onCancel={() => batchAbortRef.current?.abort()}
                />
              </div>
            )}

            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              {chapters.map((ch) => (
                <div
                  key={ch.id}
                  className={`chapter-row${activeChapterId === ch.id ? ' active' : ''}`}
                  onClick={() => onSelectChapter(ch.id)}
                  data-testid={`chapter-item-${ch.chapter_no}`}
                >
                  <span
                    className={`status-dot ${ch.status}`}
                    title={CHAPTER_STATUS_LABEL[ch.status] || ch.status}
                  />
                  <div className="chapter-row-main">
                    <div className="chapter-row-title">
                      第{ch.chapter_no}章 {ch.title || '待起名'}
                    </div>
                    <div className="chapter-row-meta">
                      <span>{formatTokens(ch.word_count)} 字</span>
                      <span>{CHAPTER_STATUS_LABEL[ch.status] || ch.status}</span>
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-xs btn-danger"
                    disabled={draftStreaming}
                    onClick={(e) => handleDeleteChapter(e, ch)}
                    title={draftStreaming ? '正在起草中，暂不可删除章节' : '删除章节'}
                  >
                    ✕
                  </button>
                </div>
              ))}
              {chapters.length === 0 && (
                <p className="muted" style={{ fontSize: 12, textAlign: 'center', margin: '18px 0' }}>
                  点击「+ 新建章节」开始创作
                </p>
              )}
            </div>
          </>
        )}

        {tab === 'bible' && (
          <>
            <div className="field">
              <label>书名</label>
              <input
                className="input"
                value={bible.title}
                onChange={(e) => setBible({ ...bible, title: e.target.value })}
              />
            </div>
            <div className="form-grid-2">
              <div className="field">
                <label>题材</label>
                <input
                  className="input"
                  value={bible.genre}
                  onChange={(e) => setBible({ ...bible, genre: e.target.value })}
                />
              </div>
              <div className="field">
                <label>视角</label>
                <input
                  className="input"
                  value={bible.pov}
                  onChange={(e) => setBible({ ...bible, pov: e.target.value })}
                />
              </div>
            </div>
            <div className="field">
              <label>单章目标字数</label>
              <input
                type="number"
                className="input mono"
                value={bible.target_chapter_words}
                onChange={(e) =>
                  setBible({ ...bible, target_chapter_words: Number(e.target.value) })
                }
              />
            </div>
            <div className="field">
              <label>核心卖点与主线冲突</label>
              <textarea
                className="textarea"
                rows={3}
                value={bible.premise}
                onChange={(e) => setBible({ ...bible, premise: e.target.value })}
              />
            </div>
            <div className="field">
              <label>写作铁律（每行一条，硬注入每章简报）</label>
              <textarea
                className="textarea"
                rows={4}
                value={bible.writing_rules}
                onChange={(e) => setBible({ ...bible, writing_rules: e.target.value })}
              />
            </div>
            <div className="field">
              <label>文风样文（原样喂给模型对齐语感）</label>
              <textarea
                className="textarea"
                rows={5}
                value={bible.style_sample}
                onChange={(e) => setBible({ ...bible, style_sample: e.target.value })}
              />
            </div>
            <button
              type="button"
              className="btn btn-primary"
              onClick={handleSaveBible}
              disabled={savingBible}
            >
              {savingBible ? '保存中…' : '保存书本圣经'}
            </button>
          </>
        )}

        {tab === 'chars' && (
          <>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              onClick={() =>
                setEditingChar({
                  name: '',
                  role: '配角',
                  profile: '',
                  voice: '',
                  secrets: '',
                  relationships: '',
                  current_state: '',
                  always_include: 0,
                })
              }
            >
              + 新建角色
            </button>

            {editingChar && (
              <div className="item-card">
                <div className="form-grid-2">
                  <input
                    className="input"
                    placeholder="姓名"
                    value={editingChar.name || ''}
                    onChange={(e) => setEditingChar({ ...editingChar, name: e.target.value })}
                  />
                  <input
                    className="input"
                    placeholder="定位(主角/反派)"
                    value={editingChar.role || ''}
                    onChange={(e) => setEditingChar({ ...editingChar, role: e.target.value })}
                  />
                </div>
                <textarea
                  className="textarea"
                  rows={2}
                  placeholder="人设与动机"
                  value={editingChar.profile || ''}
                  onChange={(e) => setEditingChar({ ...editingChar, profile: e.target.value })}
                />
                <input
                  className="input"
                  placeholder="说话语气 + 例句"
                  value={editingChar.voice || ''}
                  onChange={(e) => setEditingChar({ ...editingChar, voice: e.target.value })}
                />
                <input
                  className="input"
                  placeholder="秘密与弱点"
                  value={editingChar.secrets || ''}
                  onChange={(e) => setEditingChar({ ...editingChar, secrets: e.target.value })}
                />
                <textarea
                  className="textarea"
                  rows={2}
                  placeholder="当前状态（随章节推进更新）"
                  value={editingChar.current_state || ''}
                  onChange={(e) =>
                    setEditingChar({ ...editingChar, current_state: e.target.value })
                  }
                />
                <label style={{ fontSize: 12, display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={Boolean(editingChar.always_include)}
                    onChange={(e) =>
                      setEditingChar({ ...editingChar, always_include: e.target.checked ? 1 : 0 })
                    }
                  />
                  每章常驻简报
                </label>
                <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    className="btn btn-xs btn-ghost"
                    onClick={() => setEditingChar(null)}
                  >
                    取消
                  </button>
                  <button type="button" className="btn btn-xs btn-primary" onClick={handleSaveChar}>
                    保存
                  </button>
                </div>
              </div>
            )}

            {characters.map((ch) => (
              <div key={ch.id} className="item-card">
                <div className="item-card-head">
                  <div>
                    <strong style={{ fontSize: 13 }}>{ch.name}</strong>{' '}
                    <span className="pill">{ch.role}</span>
                    {ch.always_include ? <span className="pill pill-accent" style={{ marginLeft: 4 }}>常驻</span> : null}
                  </div>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button
                      type="button"
                      className="btn btn-xs"
                      onClick={() => setEditingChar(ch)}
                    >
                      编
                    </button>
                    <button
                      type="button"
                      className="btn btn-xs btn-danger"
                      onClick={async () => {
                        if (!window.confirm(`删除角色「${ch.name}」？`)) return;
                        await api.deleteCharacter(ch.id);
                        await onBookRefresh();
                      }}
                    >
                      ✕
                    </button>
                  </div>
                </div>
                {ch.voice && <div className="muted" style={{ fontSize: 12 }}>语气：{ch.voice}</div>}
                {ch.current_state && (
                  <div style={{ fontSize: 12 }}>现状：{ch.current_state}</div>
                )}
              </div>
            ))}
          </>
        )}

        {tab === 'lore' && (
          <>
            <div className="section-head">
              <span>伏笔与主线 ({threads.length})</span>
              <button
                type="button"
                className="btn btn-xs btn-primary"
                onClick={() =>
                  setEditingThread({
                    title: '',
                    kind: 'foreshadow',
                    status: 'open',
                    description: '',
                    payoff_plan: '',
                  })
                }
              >
                + 线索
              </button>
            </div>

            {editingThread && (
              <div className="item-card">
                <input
                  className="input"
                  placeholder="标题"
                  value={editingThread.title || ''}
                  onChange={(e) => setEditingThread({ ...editingThread, title: e.target.value })}
                />
                <div className="form-grid-2">
                  <select
                    className="select"
                    value={editingThread.kind || 'foreshadow'}
                    onChange={(e) => setEditingThread({ ...editingThread, kind: e.target.value })}
                  >
                    <option value="foreshadow">伏笔</option>
                    <option value="main_plot">主线</option>
                    <option value="subplot">支线</option>
                    <option value="debt">债务/承诺</option>
                  </select>
                  <select
                    className="select"
                    value={editingThread.status || 'open'}
                    onChange={(e) => setEditingThread({ ...editingThread, status: e.target.value })}
                  >
                    <option value="open">未收</option>
                    <option value="escalated">升级</option>
                    <option value="resolved">已收</option>
                    <option value="dropped">放弃</option>
                  </select>
                </div>
                <textarea
                  className="textarea"
                  rows={2}
                  placeholder="描述"
                  value={editingThread.description || ''}
                  onChange={(e) =>
                    setEditingThread({ ...editingThread, description: e.target.value })
                  }
                />
                <input
                  className="input"
                  placeholder="回收计划（可选）"
                  value={editingThread.payoff_plan || ''}
                  onChange={(e) =>
                    setEditingThread({ ...editingThread, payoff_plan: e.target.value })
                  }
                />
                <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    className="btn btn-xs btn-ghost"
                    onClick={() => setEditingThread(null)}
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    className="btn btn-xs btn-primary"
                    onClick={handleSaveThread}
                  >
                    保存
                  </button>
                </div>
              </div>
            )}

            {threads.map((t) => (
              <div key={t.id} className="item-card">
                <div className="item-card-head">
                  <strong style={{ fontSize: 12 }}>{t.title}</strong>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button
                      type="button"
                      className={`pill ${
                        t.status === 'resolved'
                          ? 'pill-ok'
                          : t.status === 'escalated'
                          ? 'pill-accent'
                          : ''
                      }`}
                      style={{ cursor: 'pointer' }}
                      onClick={async () => {
                        await api.updateThread(t.id, { status: THREAD_CYCLE[t.status] || 'open' });
                        await onBookRefresh();
                      }}
                      title="点击切换状态"
                    >
                      {THREAD_STATUS_LABEL[t.status] || t.status}
                    </button>
                    <button
                      type="button"
                      className="btn btn-xs"
                      onClick={() => setEditingThread(t)}
                    >
                      编
                    </button>
                    <button
                      type="button"
                      className="btn btn-xs btn-danger"
                      onClick={async () => {
                        if (!window.confirm(`删除线索「${t.title}」？`)) return;
                        try {
                          await api.deleteThread(t.id);
                          await onBookRefresh();
                          onNotify('线索已删除');
                        } catch (err) {
                          onNotify(err instanceof Error ? err.message : '删除失败', true);
                        }
                      }}
                      title="删除线索"
                    >
                      ✕
                    </button>
                  </div>
                </div>
                {t.description && (
                  <div className="muted" style={{ fontSize: 11 }}>{t.description}</div>
                )}
              </div>
            ))}

            <div className="section-head" style={{ marginTop: 10 }}>
              <span>世界观设定 ({lore.length})</span>
              <button
                type="button"
                className="btn btn-xs btn-primary"
                onClick={() =>
                  setEditingLore({
                    category: 'world_rule',
                    title: '',
                    content: '',
                    keywords: '',
                    always_include: 0,
                  })
                }
              >
                + 设定
              </button>
            </div>

            {editingLore && (
              <div className="item-card">
                <input
                  className="input"
                  placeholder="标题"
                  value={editingLore.title || ''}
                  onChange={(e) => setEditingLore({ ...editingLore, title: e.target.value })}
                />
                <select
                  className="select"
                  value={editingLore.category || 'world_rule'}
                  onChange={(e) => setEditingLore({ ...editingLore, category: e.target.value })}
                >
                  <option value="world_rule">规则</option>
                  <option value="location">地点</option>
                  <option value="faction">势力</option>
                  <option value="item">器物</option>
                  <option value="timeline">时间线</option>
                </select>
                <textarea
                  className="textarea"
                  rows={2}
                  placeholder="具体设定内容"
                  value={editingLore.content || ''}
                  onChange={(e) => setEditingLore({ ...editingLore, content: e.target.value })}
                />
                <input
                  className="input"
                  placeholder="触发关键词（逗号分隔）"
                  value={editingLore.keywords || ''}
                  onChange={(e) => setEditingLore({ ...editingLore, keywords: e.target.value })}
                />
                <label style={{ fontSize: 12, display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={Boolean(editingLore.always_include)}
                    onChange={(e) =>
                      setEditingLore({ ...editingLore, always_include: e.target.checked ? 1 : 0 })
                    }
                  />
                  每章常驻简报
                </label>
                <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    className="btn btn-xs btn-ghost"
                    onClick={() => setEditingLore(null)}
                  >
                    取消
                  </button>
                  <button type="button" className="btn btn-xs btn-primary" onClick={handleSaveLore}>
                    保存
                  </button>
                </div>
              </div>
            )}

            {lore.map((item) => (
              <div key={item.id} className="item-card">
                <div className="item-card-head">
                  <strong style={{ fontSize: 12 }}>
                    <span className="pill" style={{ marginRight: 4 }}>
                      {LORE_CATEGORY_LABEL[item.category] || item.category}
                    </span>
                    {item.title}
                  </strong>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button
                      type="button"
                      className="btn btn-xs"
                      onClick={() => setEditingLore(item)}
                    >
                      编
                    </button>
                    <button
                      type="button"
                      className="btn btn-xs btn-danger"
                      onClick={async () => {
                        if (!window.confirm(`删除设定「${item.title}」？`)) return;
                        await api.deleteLore(item.id);
                        await onBookRefresh();
                      }}
                    >
                      ✕
                    </button>
                  </div>
                </div>
                {item.content && <div className="muted" style={{ fontSize: 11 }}>{item.content}</div>}
              </div>
            ))}
          </>
        )}
      </div>
    </aside>
  );
}
