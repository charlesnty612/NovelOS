import { useEffect, useRef, useState } from 'react';
import {
  Book,
  CHAPTER_STATUS_LABEL,
  CallMetrics,
  ChapterSummary,
  Character,
  LoreEntry,
  PlotThread,
  SearchResult,
  Volume,
  api,
  formatTokens,
} from '../api';
import { MetricsBar } from './MetricsBar';
import { SidebarBibleTabs } from './SidebarBibleTabs';

interface LeftSidebarProps {
  book: Book;
  volumes?: Volume[];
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

export function LeftSidebar({
  book,
  volumes = [],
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

  // Volume state
  const [editingVolume, setEditingVolume] = useState<Partial<Volume> | null>(null);
  const [collapsedVolumes, setCollapsedVolumes] = useState<Record<string, boolean>>({});
  const [summarizingVolId, setSummarizingVolId] = useState<string | null>(null);
  const [volSumPhase, setVolSumPhase] = useState<'thinking' | 'writing' | 'working'>('working');
  const [volSumStage, setVolSumStage] = useState('');
  const [volSumThinkChars, setVolSumThinkChars] = useState(0);
  const [volSumThinkPreview, setVolSumThinkPreview] = useState('');
  const [volSumOutputChars, setVolSumOutputChars] = useState(0);
  const [volSumElapsed, setVolSumElapsed] = useState(0);
  const [volSumMetrics, setVolSumMetrics] = useState<CallMetrics | null>(null);
  const volSumAbortRef = useRef<AbortController | null>(null);
  const [batchLoading, setBatchLoading] = useState(false);
  const [batchPhase, setBatchPhase] = useState<'thinking' | 'writing' | 'working'>('working');
  const [batchStageText, setBatchStageText] = useState('');
  const [batchThinkChars, setBatchThinkChars] = useState(0);
  const [batchThinkPreview, setBatchThinkPreview] = useState('');
  const [batchOutputChars, setBatchOutputChars] = useState(0);
  const [batchElapsed, setBatchElapsed] = useState(0);
  const [batchMetrics, setBatchMetrics] = useState<CallMetrics | null>(null);
  const batchAbortRef = useRef<AbortController | null>(null);

  // AI reverse-engineering (bootstrap memory) state
  const [bootstrapping, setBootstrapping] = useState(false);
  const [bootPhase, setBootPhase] = useState<'thinking' | 'writing' | 'working'>('working');
  const [bootStage, setBootStage] = useState('');
  const [bootThinkChars, setBootThinkChars] = useState(0);
  const [bootThinkPreview, setBootThinkPreview] = useState('');
  const [bootOutputChars, setBootOutputChars] = useState(0);
  const [bootElapsed, setBootElapsed] = useState(0);
  const [bootMetrics, setBootMetrics] = useState<CallMetrics | null>(null);
  const bootAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!bootstrapping) return;
    const t0 = Date.now();
    setBootElapsed(0);
    const id = window.setInterval(() => setBootElapsed(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [bootstrapping]);

  const hasProseChapters = chapters.some((c) => c.word_count > 0);

  const handleBootstrapMemory = async () => {
    if (bootstrapping || !hasProseChapters) return;
    const controller = new AbortController();
    bootAbortRef.current = controller;
    setBootstrapping(true);
    setBootPhase('working');
    setBootStage('正在分析正文并反推设定与人物档案…');
    setBootThinkChars(0);
    setBootThinkPreview('');
    setBootOutputChars(0);
    setBootMetrics(null);
    try {
      const res = await api.bootstrapBookMemory(
        book.id,
        { max_chapters: 6, overwrite_book_meta: false },
        {
          signal: controller.signal,
          onEvent: (ev) => {
            if (ev.type === 'stage') {
              setBootPhase('working');
              setBootStage(ev.message);
            } else if (ev.type === 'thinking') {
              setBootPhase('thinking');
              setBootThinkChars((c) => c + ev.text.length);
              setBootThinkPreview((p) => (p + ev.text).slice(-1200));
            } else if (ev.type === 'delta') {
              setBootPhase('working');
              setBootStage('正在整理结构化档案 JSON…');
              setBootOutputChars((c) => c + ev.text.length);
            }
          },
        },
      );
      if (res.metrics) setBootMetrics(res.metrics);
      await onBookRefresh();
      await onUsageRefresh();
      const a = res.applied;
      onNotify(
        `逆向建档完成：角色 ${a.characters}、设定 ${a.lore}、伏笔 ${a.threads}、章摘要 ${a.chapter_summaries}`,
      );
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        onNotify('已取消逆向建档');
      } else {
        onNotify(err instanceof Error ? err.message : '逆向建档失败', true);
      }
    } finally {
      setBootstrapping(false);
      bootAbortRef.current = null;
    }
  };

  useEffect(() => {
    if (!batchLoading) return;
    const t0 = Date.now();
    setBatchElapsed(0);
    const id = window.setInterval(() => setBatchElapsed(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [batchLoading]);

  useEffect(() => {
    if (!summarizingVolId) return;
    const t0 = Date.now();
    setVolSumElapsed(0);
    const id = window.setInterval(() => setVolSumElapsed(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [summarizingVolId]);

  const handleSaveVolume = async () => {
    if (!editingVolume || !editingVolume.title?.trim()) {
      onNotify('分卷标题不能为空', true);
      return;
    }
    try {
      if (editingVolume.id) {
        await api.updateVolume(editingVolume.id, editingVolume);
      } else {
        await api.createVolume(book.id, editingVolume);
      }
      setEditingVolume(null);
      await onBookRefresh();
      onNotify('分卷已保存');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存分卷失败', true);
    }
  };

  const handleDeleteVolume = async (vol: Volume) => {
    if (!window.confirm(`删除第 ${vol.volume_no} 卷《${vol.title}》？（下属章节不会被删除，会转为未分卷）`)) {
      return;
    }
    try {
      await api.deleteVolume(vol.id);
      await onBookRefresh();
      onNotify('分卷已删除');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '删除分卷失败', true);
    }
  };

  const handleSummarizeVolume = async (vol: Volume) => {
    const controller = new AbortController();
    volSumAbortRef.current = controller;
    setSummarizingVolId(vol.id);
    setVolSumPhase('working');
    setVolSumStage(`正在提炼第 ${vol.volume_no} 卷总览摘要…`);
    setVolSumThinkChars(0);
    setVolSumThinkPreview('');
    setVolSumOutputChars(0);
    setVolSumMetrics(null);
    try {
      const res = await api.summarizeVolume(vol.id, {
        signal: controller.signal,
        onEvent: (ev) => {
          if (ev.type === 'stage') {
            setVolSumPhase('working');
            setVolSumStage(ev.message);
          } else if (ev.type === 'thinking') {
            setVolSumPhase('thinking');
            setVolSumThinkChars((c) => c + ev.text.length);
            setVolSumThinkPreview((p) => (p + ev.text).slice(-1200));
          } else if (ev.type === 'delta') {
            setVolSumPhase('writing');
            setVolSumOutputChars((c) => c + ev.text.length);
          }
        },
      });
      if (res.metrics) setVolSumMetrics(res.metrics);
      await onBookRefresh();
      await onUsageRefresh();
      onNotify(`已更新第 ${vol.volume_no} 卷总览摘要`);
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        onNotify('已取消卷级摘要');
      } else {
        onNotify(err instanceof Error ? err.message : '卷级摘要生成失败', true);
      }
    } finally {
      setSummarizingVolId(null);
      volSumAbortRef.current = null;
    }
  };

  const handleMoveChapter = async (e: React.MouseEvent, chId: string, dir: -1 | 1) => {
    e.stopPropagation();
    const idx = chapters.findIndex((c) => c.id === chId);
    const targetIdx = idx + dir;
    if (idx < 0 || targetIdx < 0 || targetIdx >= chapters.length) return;
    const ids = chapters.map((c) => c.id);
    const tmp = ids[idx];
    ids[idx] = ids[targetIdx];
    ids[targetIdx] = tmp;
    try {
      await api.reorderChapters(book.id, ids);
      await onBookRefresh();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '调整顺序失败', true);
    }
  };

  const handleInsertAfter = async (e: React.MouseEvent, ch: ChapterSummary) => {
    e.stopPropagation();
    try {
      const created = await api.insertChapter(book.id, {
        after_chapter_no: ch.chapter_no,
        title: '新插入章节',
        volume_id: ch.volume_id ?? null,
      });
      await onBookRefresh();
      onSelectChapter(created.id);
      onNotify(`已在第 ${ch.chapter_no} 章后插入新章节`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '插章失败', true);
    }
  };

  const renderChapterRow = (ch: ChapterSummary) => {
    const globalIdx = chapters.findIndex((c) => c.id === ch.id);
    return (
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
        <div className="chapter-row-actions">
          <button
            type="button"
            className="btn btn-xs btn-ghost"
            disabled={draftStreaming || globalIdx <= 0}
            onClick={(e) => void handleMoveChapter(e, ch.id, -1)}
            title="上移一章"
          >
            ↑
          </button>
          <button
            type="button"
            className="btn btn-xs btn-ghost"
            disabled={draftStreaming || globalIdx < 0 || globalIdx >= chapters.length - 1}
            onClick={(e) => void handleMoveChapter(e, ch.id, 1)}
            title="下移一章"
          >
            ↓
          </button>
          <button
            type="button"
            className="btn btn-xs btn-ghost"
            disabled={draftStreaming}
            onClick={(e) => void handleInsertAfter(e, ch)}
            title="在本章后插入一章"
          >
            +
          </button>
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
      </div>
    );
  };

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
            {characters.length === 0 && hasProseChapters && (
              <div className="bootstrap-callout" data-testid="bootstrap-callout">
                <div>
                  <strong style={{ fontSize: 12 }}>检测到已有正文但尚无角色档案</strong>
                  <div className="muted" style={{ fontSize: 11 }}>
                    可一键扫描前 6 章正文，自动反推简介、角色、设定、伏笔与章摘要
                  </div>
                </div>
                <button
                  type="button"
                  className="btn btn-xs btn-primary"
                  data-testid="bootstrap-memory-btn"
                  disabled={bootstrapping}
                  onClick={() => void handleBootstrapMemory()}
                >
                  {bootstrapping ? '分析中…' : '🤖 AI 逆向建档'}
                </button>
              </div>
            )}

            {(bootstrapping || bootMetrics) && (
              <MetricsBar
                streaming={bootstrapping}
                phase={bootPhase}
                stageText={bootStage}
                elapsedMs={bootElapsed}
                thinkingChars={bootThinkChars}
                thinkingPreview={bootThinkPreview}
                outputChars={bootOutputChars}
                metrics={bootMetrics}
                compact
                onCancel={() => bootAbortRef.current?.abort()}
              />
            )}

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

            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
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
                onClick={() =>
                  setEditingVolume({
                    title: `第${volumes.length + 1}卷`,
                    goal: '',
                    summary: '',
                  })
                }
              >
                + 分卷
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setShowBatch((v) => !v)}
              >
                ✦ 规划
              </button>
            </div>

            {editingVolume && (
              <div className="item-card" data-testid="volume-editor-card">
                <input
                  className="input"
                  placeholder="分卷标题（如：风起江城）"
                  value={editingVolume.title || ''}
                  onChange={(e) => setEditingVolume({ ...editingVolume, title: e.target.value })}
                />
                <input
                  className="input"
                  placeholder="本卷主线目标（可选）"
                  value={editingVolume.goal || ''}
                  onChange={(e) => setEditingVolume({ ...editingVolume, goal: e.target.value })}
                />
                <textarea
                  className="textarea"
                  rows={3}
                  placeholder="本卷总览摘要（用于后续卷压缩前情，也可点「AI总结」）"
                  value={editingVolume.summary || ''}
                  onChange={(e) => setEditingVolume({ ...editingVolume, summary: e.target.value })}
                />
                <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    className="btn btn-xs btn-ghost"
                    onClick={() => setEditingVolume(null)}
                  >
                    取消
                  </button>
                  <button type="button" className="btn btn-xs btn-primary" onClick={() => void handleSaveVolume()}>
                    保存分卷
                  </button>
                </div>
              </div>
            )}

            {(summarizingVolId || volSumMetrics) && (
              <MetricsBar
                streaming={Boolean(summarizingVolId)}
                phase={volSumPhase}
                stageText={volSumStage}
                elapsedMs={volSumElapsed}
                thinkingChars={volSumThinkChars}
                thinkingPreview={volSumThinkPreview}
                outputChars={volSumOutputChars}
                metrics={volSumMetrics}
                compact
                onCancel={() => volSumAbortRef.current?.abort()}
              />
            )}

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

            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {volumes.length === 0 ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {chapters.map((ch) => renderChapterRow(ch))}
                </div>
              ) : (
                <>
                  {volumes.map((vol) => {
                    const volChs = chapters.filter((c) => c.volume_id === vol.id);
                    const collapsed = Boolean(collapsedVolumes[vol.id]);
                    return (
                      <div key={vol.id} className="volume-group" data-testid={`volume-group-${vol.volume_no}`}>
                        <div
                          className="volume-head"
                          onClick={() =>
                            setCollapsedVolumes((prev) => ({ ...prev, [vol.id]: !prev[vol.id] }))
                          }
                        >
                          <div className="volume-head-title">
                            <span>{collapsed ? '▸' : '▾'}</span>
                            <strong>
                              第{vol.volume_no}卷 {vol.title}
                            </strong>
                            <span className="muted mono" style={{ fontSize: 11 }}>
                              {volChs.length}章
                            </span>
                          </div>
                          <div
                            style={{ display: 'inline-flex', gap: 2 }}
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              className="btn btn-xs btn-ghost"
                              disabled={Boolean(summarizingVolId) || volChs.length === 0}
                              onClick={() => void handleSummarizeVolume(vol)}
                              title="AI 提炼本卷总览摘要"
                            >
                              ✦
                            </button>
                            <button
                              type="button"
                              className="btn btn-xs btn-ghost"
                              onClick={() => setEditingVolume(vol)}
                              title="编辑分卷"
                            >
                              编
                            </button>
                            <button
                              type="button"
                              className="btn btn-xs btn-danger"
                              onClick={() => void handleDeleteVolume(vol)}
                              title="删除分卷"
                            >
                              ✕
                            </button>
                          </div>
                        </div>
                        {!collapsed && (
                          <div style={{ display: 'flex', flexDirection: 'column', gap: 3, paddingLeft: 6 }}>
                            {volChs.length === 0 ? (
                              <span className="muted" style={{ fontSize: 11, padding: '4px 6px' }}>
                                暂无章节（可在编辑器顶栏将章节归入本卷）
                              </span>
                            ) : (
                              volChs.map((ch) => renderChapterRow(ch))
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                  {(() => {
                    const validIds = new Set(volumes.map((v) => v.id));
                    const unassigned = chapters.filter((c) => !c.volume_id || !validIds.has(c.volume_id));
                    if (unassigned.length === 0) return null;
                    return (
                      <div className="volume-group">
                        <div className="volume-head" style={{ cursor: 'default' }}>
                          <div className="volume-head-title">
                            <span className="muted">未分卷</span>
                            <span className="muted mono" style={{ fontSize: 11 }}>
                              {unassigned.length}章
                            </span>
                          </div>
                        </div>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 3, paddingLeft: 6 }}>
                          {unassigned.map((ch) => renderChapterRow(ch))}
                        </div>
                      </div>
                    );
                  })()}
                </>
              )}
              {chapters.length === 0 && (
                <p className="muted" style={{ fontSize: 12, textAlign: 'center', margin: '18px 0' }}>
                  点击「+ 新建章节」开始创作
                </p>
              )}
            </div>
          </>
        )}

        {tab !== 'toc' && (
          <SidebarBibleTabs
            tab={tab}
            book={book}
            characters={characters}
            lore={lore}
            threads={threads}
            hasProseChapters={hasProseChapters}
            bootstrapping={bootstrapping}
            onBootstrapMemory={() => void handleBootstrapMemory()}
            onBookRefresh={onBookRefresh}
            onNotify={onNotify}
          />
        )}
      </div>
    </aside>
  );
}
