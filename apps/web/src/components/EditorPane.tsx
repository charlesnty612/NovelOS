import { useCallback, useEffect, useRef, useState } from 'react';
import {
  CallMetrics,
  Chapter,
  ChapterVersion,
  VERSION_SOURCE_LABEL,
  Volume,
  api,
  countWordsClient,
  formatShortTime,
  formatTokens,
} from '../api';
import { DiffModal } from './DiffModal';
import { MetricsBar } from './MetricsBar';

export interface EditorActionsHandle {
  locateQuote: (quote: string) => boolean;
  replaceQuote: (quote: string, replacement: string) => Promise<boolean>;
}

interface EditorPaneProps {
  chapter: Chapter | null;
  volumes?: Volume[];
  targetWords?: number;
  draftStreaming: boolean;
  draftStreamMode: 'full' | 'continue' | 'revise';
  draftStreamText: string;
  reviseDiff?: { chapterId: string; before: string; after: string } | null;
  onDismissReviseDiff?: () => void;
  hasPrevChapter?: boolean;
  hasNextChapter?: boolean;
  onNavigateChapter?: (dir: 'prev' | 'next') => void;
  onCreateNextChapter?: () => void;
  onOpenMemoryTab?: () => void;
  pendingLocateQuote?: string | null;
  onPendingLocateHandled?: () => void;
  flushRef?: React.MutableRefObject<(() => Promise<void>) | null>;
  editorActionsRef?: React.MutableRefObject<EditorActionsHandle | null>;
  onChapterUpdated: (ch: Chapter) => void;
  onBookRefresh: () => Promise<void>;
  onUsageRefresh: () => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
  onDirtyChange: (dirty: boolean) => void;
}

const REWRITE_PRESETS = [
  { key: 'de_ai', label: '去AI味' },
  { key: 'tension', label: '加冲突' },
  { key: 'dialogue', label: '磨对白' },
  { key: 'imagery', label: '补画面' },
  { key: 'tighten', label: '精简' },
  { key: 'expand', label: '展开' },
];

function _findOnce(haystack: string, needle: string): { start: number; end: number } | null {
  const exactIdx = haystack.indexOf(needle);
  if (exactIdx >= 0) {
    return { start: exactIdx, end: exactIdx + needle.length };
  }
  const tokens = needle.split(/\s+/).filter(Boolean);
  if (tokens.length > 1) {
    const pattern = tokens.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+');
    try {
      const m = new RegExp(pattern).exec(haystack);
      if (m && m.index >= 0) {
        return { start: m.index, end: m.index + m[0].length };
      }
    } catch {
      return null;
    }
  }
  return null;
}

function findQuoteRange(
  haystack: string,
  needle: string,
  allowPrefixFallback = false,
): { start: number; end: number } | null {
  const q = (needle || '').trim();
  if (!q || !haystack) return null;
  const direct = _findOnce(haystack, q);
  if (direct) return direct;
  const stripped = q.replace(/^[「『“"'\s]+|[」』”"'\s]+$/g, '').trim();
  if (stripped && stripped !== q) {
    const unquoted = _findOnce(haystack, stripped);
    if (unquoted) return unquoted;
  }
  const compact = (stripped || q).replace(/\s+/g, '');
  if (allowPrefixFallback && compact.length >= 8) {
    const prefix = compact.slice(0, Math.min(10, compact.length));
    const pIdx = haystack.indexOf(prefix);
    if (pIdx >= 0) {
      return { start: pIdx, end: Math.min(haystack.length, pIdx + compact.length) };
    }
  }
  return null;
}

export function EditorPane({
  chapter,
  volumes = [],
  targetWords = 2800,
  draftStreaming,
  draftStreamMode,
  draftStreamText,
  reviseDiff = null,
  onDismissReviseDiff,
  hasPrevChapter = false,
  hasNextChapter = false,
  onNavigateChapter,
  onCreateNextChapter,
  onOpenMemoryTab,
  pendingLocateQuote,
  onPendingLocateHandled,
  flushRef,
  editorActionsRef,
  onChapterUpdated,
  onBookRefresh,
  onUsageRefresh,
  onNotify,
  onDirtyChange,
}: EditorPaneProps) {
  const [title, setTitle] = useState('');
  const [timeline, setTimeline] = useState('');
  const [outline, setOutline] = useState('');
  const [outlineDirection, setOutlineDirection] = useState('');
  const [content, setContent] = useState('');
  const [status, setStatus] = useState('outline');
  const [saveState, setSaveState] = useState<'saved' | 'dirty' | 'saving'>('saved');
  const [showOutline, setShowOutline] = useState(true);
  const [viewMode, setViewMode] = useState<'edit' | 'read'>('edit');
  const [fontSize, setFontSize] = useState<number>(() => {
    try {
      return localStorage.getItem('novelos_editor_font_size') === '18' ? 18 : 16;
    } catch {
      return 16;
    }
  });

  // Version history & Diff review modals
  const [showVersions, setShowVersions] = useState(false);
  const [versions, setVersions] = useState<ChapterVersion[]>([]);
  const [compareVersion, setCompareVersion] = useState<ChapterVersion | null>(null);
  const [showReviseDiffModal, setShowReviseDiffModal] = useState(false);

  // Outline AI generator (streaming + cancellable)
  const [planning, setPlanning] = useState(false);
  const [planPhase, setPlanPhase] = useState<'thinking' | 'writing' | 'working'>('working');
  const [planStageText, setPlanStageText] = useState('');
  const [planThinkChars, setPlanThinkChars] = useState(0);
  const [planThinkPreview, setPlanThinkPreview] = useState('');
  const [planOutputChars, setPlanOutputChars] = useState(0);
  const [planElapsed, setPlanElapsed] = useState(0);
  const [planMetrics, setPlanMetrics] = useState<CallMetrics | null>(null);
  const planAbortRef = useRef<AbortController | null>(null);

  // Selection rewrite state
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const [selRange, setSelRange] = useState<{ start: number; end: number; text: string } | null>(
    null,
  );
  const [customInstruction, setCustomInstruction] = useState('');
  const [rewriting, setRewriting] = useState(false);
  const [rewritePhase, setRewritePhase] = useState<'thinking' | 'writing'>('thinking');
  const [rewriteElapsed, setRewriteElapsed] = useState(0);
  const [rewriteTtft, setRewriteTtft] = useState<number | null>(null);
  const [rewriteThinkChars, setRewriteThinkChars] = useState(0);
  const [rewriteThinkPreview, setRewriteThinkPreview] = useState('');
  const [rewriteOutput, setRewriteOutput] = useState('');
  const [rewriteMetrics, setRewriteMetrics] = useState<CallMetrics | null>(null);
  const rewriteAbortRef = useRef<AbortController | null>(null);

  const chapterIdRef = useRef<string | null>(null);
  const lastSnapshotLenRef = useRef(0);
  const dirtyRef = useRef(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    if (!chapter) return;
    chapterIdRef.current = chapter.id;
    lastSnapshotLenRef.current = (chapter.content || '').length;
    setTitle(chapter.title || '');
    setTimeline(chapter.timeline_marker || '');
    setOutline(chapter.outline || '');
    setContent(chapter.content || '');
    setStatus(chapter.status || 'outline');
    setSaveState('saved');
    dirtyRef.current = false;
    onDirtyChange(false);
    setSelRange(null);
    setRewriteOutput('');
    setRewriteMetrics(null);
  }, [chapter?.id, chapter?.updated_at]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!planning) return;
    const t0 = Date.now();
    setPlanElapsed(0);
    const id = window.setInterval(() => setPlanElapsed(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [planning]);

  const flushSave = useCallback(
    async (overrides?: Partial<Chapter>, forceSnapshot = false) => {
      if (!chapter) return;
      if (timerRef.current) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      const nextContent = overrides?.content ?? content;
      const shouldSnapshot =
        forceSnapshot ||
        overrides?.content !== undefined ||
        Math.abs(nextContent.length - lastSnapshotLenRef.current) >= 120;
      setSaveState('saving');
      try {
        const updated = await api.updateChapter(chapter.id, {
          title: overrides?.title ?? title,
          timeline_marker: overrides?.timeline_marker ?? timeline,
          outline: overrides?.outline ?? outline,
          content: nextContent,
          status: overrides?.status ?? status,
          source: 'manual',
          snapshot_previous: shouldSnapshot,
        });
        if (shouldSnapshot) {
          lastSnapshotLenRef.current = nextContent.length;
        }
        dirtyRef.current = false;
        onDirtyChange(false);
        setSaveState('saved');
        onChapterUpdated(updated);
      } catch (err) {
        setSaveState('dirty');
        onNotify(err instanceof Error ? err.message : '自动保存失败', true);
      }
    },
    [chapter, title, timeline, outline, content, status, onChapterUpdated, onDirtyChange, onNotify],
  );

  const scheduleSave = () => {
    dirtyRef.current = true;
    onDirtyChange(true);
    setSaveState('dirty');
    if (timerRef.current) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      if (dirtyRef.current) void flushSave();
    }, 1200);
  };

  useEffect(() => {
    return () => {
      if (timerRef.current) window.clearTimeout(timerRef.current);
    };
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem('novelos_editor_font_size', String(fontSize));
    } catch {
      // Ignore storage errors.
    }
  }, [fontSize]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el || draftStreaming) return;
    el.style.height = 'auto';
    el.style.height = `${Math.max(el.scrollHeight, 380)}px`;
  }, [content, fontSize, draftStreaming, chapter?.id]);

  useEffect(() => {
    if (!flushRef) return;
    flushRef.current = () => (dirtyRef.current ? flushSave() : Promise.resolve());
    return () => {
      flushRef.current = null;
    };
  }, [flushRef, flushSave]);

  useEffect(() => {
    if (!editorActionsRef) return;
    editorActionsRef.current = {
      locateQuote: (quote: string) => {
        const range = findQuoteRange(content, quote, true);
        if (!range) {
          onNotify('未在当前正文中找到该引用片段', true);
          return false;
        }
        const text = content.slice(range.start, range.end);
        setSelRange({ start: range.start, end: range.end, text });
        setRewriteOutput('');
        setRewriteMetrics(null);
        window.setTimeout(() => {
          const el = textareaRef.current;
          if (!el) return;
          el.focus();
          el.setSelectionRange(range.start, range.end);
          if (typeof el.scrollIntoView === 'function') {
            el.scrollIntoView({ behavior: 'smooth', block: 'center' });
          }
        }, 0);
        return true;
      },
      replaceQuote: async (quote: string, replacement: string) => {
        const rep = (replacement || '').trim();
        const range = findQuoteRange(content, quote, false);
        if (!range || !rep) {
          onNotify('未能定位原文片段，请先手动选中改写', true);
          return false;
        }
        const nextContent = content.slice(0, range.start) + rep + content.slice(range.end);
        setContent(nextContent);
        setSelRange(null);
        setRewriteOutput('');
        setRewriteMetrics(null);
        await flushSave({ content: nextContent }, true);
        onNotify('已一键采用示范句并保存快照');
        return true;
      },
    };
    return () => {
      editorActionsRef.current = null;
    };
  }, [editorActionsRef, content, flushSave, onNotify]);

  useEffect(() => {
    if (!pendingLocateQuote || !chapter || draftStreaming) return;
    if (!content) return;
    editorActionsRef?.current?.locateQuote(pendingLocateQuote);
    onPendingLocateHandled?.();
  }, [pendingLocateQuote, chapter?.id, content, draftStreaming]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (dirtyRef.current) {
        e.preventDefault();
        e.returnValue = '';
      }
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, []);

  const handlePlanChapter = async () => {
    if (!chapter) return;
    const controller = new AbortController();
    planAbortRef.current = controller;
    setPlanning(true);
    setPlanPhase('working');
    setPlanStageText('正在准备构思本章细纲…');
    setPlanThinkChars(0);
    setPlanThinkPreview('');
    setPlanOutputChars(0);
    setPlanMetrics(null);
    try {
      const res = await api.planChapter(chapter.id, outlineDirection.trim(), {
        signal: controller.signal,
        onEvent: (ev) => {
          if (ev.type === 'stage') {
            setPlanPhase('working');
            setPlanStageText(ev.message);
          } else if (ev.type === 'thinking') {
            setPlanPhase('thinking');
            setPlanThinkChars((c) => c + ev.text.length);
            setPlanThinkPreview((p) => (p + ev.text).slice(-1400));
          } else if (ev.type === 'delta') {
            setPlanPhase('writing');
            setPlanOutputChars((c) => c + ev.text.length);
          }
        },
      });
      setOutline(res.chapter.outline || '');
      if (res.metrics) setPlanMetrics(res.metrics);
      onChapterUpdated(res.chapter);
      await onUsageRefresh();
      onNotify('已生成 6 板块细纲');
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        onNotify('已取消生成细纲');
      } else {
        onNotify(err instanceof Error ? err.message : '生成细纲失败', true);
      }
    } finally {
      setPlanning(false);
      planAbortRef.current = null;
    }
  };

  const handleOpenVersions = async () => {
    if (!chapter) return;
    if (showVersions) {
      setShowVersions(false);
      return;
    }
    try {
      const list = await api.listVersions(chapter.id);
      setVersions(list);
      setShowVersions(true);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '读取版本失败', true);
    }
  };

  const handleRestore = async (versionId: string) => {
    if (!chapter) return;
    try {
      const restored = await api.restoreVersion(chapter.id, versionId);
      setContent(restored.content);
      setShowVersions(false);
      onChapterUpdated(restored);
      await onBookRefresh();
      onNotify('已恢复选定版本');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '恢复失败', true);
    }
  };

  const handleSelectText = () => {
    const el = textareaRef.current;
    if (!el || draftStreaming || rewriting) return;
    const start = el.selectionStart;
    const end = el.selectionEnd;
    if (end - start >= 8) {
      const text = el.value.slice(start, end);
      setSelRange({ start, end, text });
      setRewriteOutput('');
      setRewriteMetrics(null);
    } else if (!rewriteOutput && !rewriting) {
      setSelRange(null);
    }
  };

  const runRewrite = async (preset: string) => {
    if (!chapter || !selRange) return;
    const controller = new AbortController();
    rewriteAbortRef.current = controller;
    setRewriting(true);
    setRewritePhase('thinking');
    setRewriteOutput('');
    setRewriteMetrics(null);
    setRewriteThinkChars(0);
    setRewriteThinkPreview('');
    setRewriteTtft(null);
    const t0 = Date.now();
    let gotFirstDelta = false;
    const ticker = window.setInterval(() => setRewriteElapsed(Date.now() - t0), 150);

    try {
      await api.streamRewrite(
        chapter.id,
        {
          selection: selRange.text,
          before_context: content.slice(Math.max(0, selRange.start - 500), selRange.start),
          after_context: content.slice(selRange.end, selRange.end + 500),
          preset,
          instruction: customInstruction.trim(),
        },
        (ev) => {
          if (ev.type === 'thinking') {
            setRewriteThinkChars((c) => c + ev.text.length);
            setRewriteThinkPreview((prev) => (prev + ev.text).slice(-1200));
          } else if (ev.type === 'delta') {
            if (!gotFirstDelta) {
              gotFirstDelta = true;
              setRewriteTtft(Date.now() - t0);
              setRewritePhase('writing');
            }
            setRewriteOutput((prev) => prev + ev.text);
          } else if (ev.type === 'done') {
            if (ev.rewritten_text) setRewriteOutput(ev.rewritten_text);
            if (ev.metrics) setRewriteMetrics(ev.metrics);
          } else if (ev.type === 'error') {
            throw new Error(ev.error);
          }
        },
        controller.signal,
      );
      await onUsageRefresh();
    } catch (err) {
      if ((err as Error).name !== 'AbortError') {
        onNotify(err instanceof Error ? err.message : '改写失败', true);
      }
    } finally {
      window.clearInterval(ticker);
      setRewriting(false);
      rewriteAbortRef.current = null;
    }
  };

  const handleApplyRewrite = async () => {
    if (!chapter || !selRange || !rewriteOutput.trim()) return;
    const nextContent =
      content.slice(0, selRange.start) + rewriteOutput.trim() + content.slice(selRange.end);
    setContent(nextContent);
    setSelRange(null);
    setRewriteOutput('');
    setRewriteMetrics(null);
    setCustomInstruction('');
    await flushSave({ content: nextContent });
    onNotify('已替换应用并保留旧版本');
  };

  if (!chapter) {
    return (
      <section className="pane-center" style={{ alignItems: 'center', justifyContent: 'center' }}>
        <p className="muted">从左侧目录选择或新建一章开始写作</p>
      </section>
    );
  }

  const wordCount = countWordsClient(content);
  const goalWords = Math.max(300, targetWords || 2800);
  const progressPct = Math.min(100, Math.round((wordCount / goalWords) * 100));

  return (
    <section
      className="pane-center"
      onKeyDown={(e) => {
        if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
          e.preventDefault();
          void flushSave(undefined, true);
        }
      }}
    >
      <div className="editor-header">
        <div className="editor-title-row">
          <span className="pill pill-accent">第{chapter.chapter_no}章</span>
          <input
            className="editor-title-input"
            value={title}
            placeholder="章节标题"
            onChange={(e) => {
              setTitle(e.target.value);
              scheduleSave();
            }}
          />
        </div>
        <div className="editor-meta-row">
          <input
            className="input"
            style={{ minWidth: 150, flex: '1 1 190px', maxWidth: 280, padding: '4px 8px', fontSize: 12 }}
            placeholder="时间与地点锚点"
            title={timeline || '时间与地点锚点'}
            value={timeline}
            onChange={(e) => {
              setTimeline(e.target.value);
              scheduleSave();
            }}
          />
          <select
            className="select"
            style={{ width: 88, padding: '4px 6px', fontSize: 12 }}
            value={status}
            onChange={(e) => {
              const next = e.target.value;
              setStatus(next);
              void flushSave({ status: next });
            }}
          >
            <option value="outline">细纲</option>
            <option value="draft">草稿</option>
            <option value="revised">精修</option>
            <option value="done">定稿</option>
          </select>
          {volumes.length > 0 && (
            <select
              className="select"
              style={{ width: 118, padding: '4px 6px', fontSize: 12 }}
              value={chapter.volume_id || ''}
              title="所属分卷"
              onChange={(e) => {
                const nextVol = e.target.value || null;
                void flushSave({ volume_id: nextVol });
              }}
            >
              <option value="">未分卷</option>
              {volumes.map((v) => (
                <option key={v.id} value={v.id}>
                  第{v.volume_no}卷 {v.title}
                </option>
              ))}
            </select>
          )}
          <span className="mono">{formatTokens(wordCount)}/{formatTokens(goalWords)} 字</span>
          <div className="segmented-inline" role="tablist" aria-label="视图模式">
            <button
              type="button"
              className={`btn btn-xs${viewMode === 'edit' ? ' btn-primary' : ' btn-ghost'}`}
              onClick={() => setViewMode('edit')}
            >
              编辑
            </button>
            <button
              type="button"
              className={`btn btn-xs${viewMode === 'read' ? ' btn-primary' : ' btn-ghost'}`}
              onClick={() => setViewMode('read')}
              disabled={draftStreaming}
            >
              试读
            </button>
          </div>
          <div className="btn-group-inline" style={{ display: 'inline-flex', gap: 2 }}>
            <button
              type="button"
              className="btn btn-xs btn-ghost"
              onClick={() => setFontSize(16)}
              style={fontSize === 16 ? { color: 'var(--accent)', fontWeight: 700 } : undefined}
              title="舒适字号 16px"
            >
              A-
            </button>
            <button
              type="button"
              className="btn btn-xs btn-ghost"
              onClick={() => setFontSize(18)}
              style={fontSize === 18 ? { color: 'var(--accent)', fontWeight: 700 } : undefined}
              title="大字号 18px"
            >
              A+
            </button>
          </div>
          <span
            className={`pill ${
              saveState === 'saved' ? 'pill-ok' : saveState === 'saving' ? 'pill-warn' : ''
            }`}
          >
            {saveState === 'saved' ? '已保存' : saveState === 'saving' ? '保存中…' : '未保存'}
          </span>
          {saveState === 'dirty' && (
            <button type="button" className="btn btn-xs btn-primary" onClick={() => void flushSave(undefined, true)}>
              保存
            </button>
          )}
          <div className="popover-anchor">
            <button type="button" className="btn btn-sm" onClick={handleOpenVersions}>
              版本历史
            </button>
            {showVersions && (
              <div className="popover-card" style={{ width: 320, maxHeight: 360, overflowY: 'auto' }}>
                <div className="item-card-head" style={{ marginBottom: 8 }}>
                  <strong style={{ fontSize: 12 }}>历史快照 ({versions.length})</strong>
                  <button
                    type="button"
                    className="btn btn-xs btn-ghost"
                    onClick={() => setShowVersions(false)}
                  >
                    ✕
                  </button>
                </div>
                {versions.length === 0 ? (
                  <p className="muted" style={{ fontSize: 12, margin: 0 }}>暂无快照</p>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {versions.map((v) => (
                      <div key={v.id} className="item-card" style={{ padding: 8 }}>
                        <div className="item-card-head">
                          <span className="pill">{VERSION_SOURCE_LABEL[v.source] || v.source}</span>
                          <span className="muted mono" style={{ fontSize: 11 }}>
                            {formatTokens(v.word_count)} 字 · {formatShortTime(v.created_at)}
                          </span>
                        </div>
                        <div className="muted" style={{ fontSize: 11 }}>
                          {v.content.slice(0, 80)}…
                        </div>
                        <div style={{ display: 'flex', gap: 6 }}>
                          <button
                            type="button"
                            className="btn btn-xs"
                            onClick={() => {
                              setCompareVersion(v);
                              setShowVersions(false);
                            }}
                          >
                            对比
                          </button>
                          <button
                            type="button"
                            className="btn btn-xs btn-primary"
                            onClick={() => handleRestore(v.id)}
                          >
                            恢复此版本
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="word-progress-track" title={`本章进度 ${progressPct}%（目标 ${goalWords} 字）`}>
        <div
          className={`word-progress-fill${progressPct >= 100 ? ' complete' : ''}`}
          style={{ width: `${progressPct}%` }}
        />
      </div>

      <div className="editor-scroll">
        <div className="editor-column">
          {reviseDiff && reviseDiff.chapterId === chapter.id && !draftStreaming && (
            <div className="revise-diff-banner" data-testid="revise-diff-banner">
              <span>
                ✦ 定向改稿已完成（较原稿{' '}
                {(() => {
                  const d = countWordsClient(reviseDiff.after) - countWordsClient(reviseDiff.before);
                  return d >= 0 ? `+${d}` : `${d}`;
                })()}{' '}
                字，已保留原稿快照）
              </span>
              <div style={{ display: 'inline-flex', gap: 6 }}>
                <button
                  type="button"
                  className="btn btn-xs btn-primary"
                  onClick={() => setShowReviseDiffModal(true)}
                >
                  逐段对比 / 精细采纳
                </button>
                <button
                  type="button"
                  className="btn btn-xs"
                  onClick={async () => {
                    setContent(reviseDiff.before);
                    await flushSave({ content: reviseDiff.before }, true);
                    onDismissReviseDiff?.();
                    onNotify('已撤回定向改稿并恢复原稿');
                  }}
                >
                  撤回原稿
                </button>
                <button
                  type="button"
                  className="btn btn-xs btn-ghost"
                  onClick={() => onDismissReviseDiff?.()}
                >
                  ✕
                </button>
              </div>
            </div>
          )}
          {viewMode === 'read' && !draftStreaming ? (
            <article className="reader-article" style={{ fontSize }} data-testid="reader-article">
              <header className="reader-head">
                <div className="reader-chapter-no">第 {chapter.chapter_no} 章</div>
                <h1 className="reader-title">{title || '待起名'}</h1>
                {timeline && <div className="reader-timeline">{timeline}</div>}
              </header>
              {content.trim() ? (
                <div className="reader-body">
                  {content
                    .split(/\n+/)
                    .map((p) => p.trim())
                    .filter(Boolean)
                    .map((p, idx) => (
                      <p key={idx}>{p}</p>
                    ))}
                </div>
              ) : (
                <p className="muted" style={{ textAlign: 'center', marginTop: 40 }}>
                  本章尚无正文，切回「编辑」开始落笔。
                </p>
              )}
            </article>
          ) : (
            <>
              <div className="outline-box">
                <div className="outline-toggle" onClick={() => setShowOutline((v) => !v)}>
                  <strong style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                    {showOutline ? '▾' : '▸'} 本章细纲
                  </strong>
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center' }} onClick={(e) => e.stopPropagation()}>
                    <input
                      className="input"
                      style={{ width: 210, padding: '3px 8px', fontSize: 12 }}
                      placeholder="细纲方向（可选，如：先埋伏笔）"
                      value={outlineDirection}
                      onChange={(e) => setOutlineDirection(e.target.value)}
                      disabled={planning || draftStreaming}
                    />
                    <button
                      type="button"
                      className="btn btn-xs btn-primary"
                      disabled={planning || draftStreaming}
                      onClick={() => void handlePlanChapter()}
                    >
                      {planning
                        ? '生成中…'
                        : outline.trim().length > 0 && outline.trim().length < 220
                          ? '✦ 扩写 6 板块细纲'
                          : '✦ AI 生成细纲'}
                    </button>
                  </div>
                </div>
                {(planning || planMetrics) && (
                  <div style={{ marginTop: 8 }}>
                    <MetricsBar
                      streaming={planning}
                      phase={planPhase}
                      stageText={planStageText}
                      elapsedMs={planElapsed}
                      thinkingChars={planThinkChars}
                      thinkingPreview={planThinkPreview}
                      outputChars={planOutputChars}
                      metrics={planMetrics}
                      compact
                      onCancel={() => planAbortRef.current?.abort()}
                    />
                  </div>
                )}
                {showOutline && (
                  <textarea
                    className="textarea"
                    style={{ marginTop: 8, background: 'var(--bg-panel)' }}
                    rows={4}
                    placeholder="写下本章冲突、转折与章末钩子，或点右上角让 AI 生成 6 板块细纲…"
                    value={outline}
                    onChange={(e) => {
                      setOutline(e.target.value);
                      scheduleSave();
                    }}
                  />
                )}
              </div>

              {draftStreaming ? (
                <>
                  <div className="prose-streaming-banner">
                    <span>
                      <span className="pulse-dot" style={{ marginRight: 6 }} />
                      {draftStreamMode === 'continue'
                        ? 'AI 正在无缝续写下文…'
                        : draftStreamMode === 'revise'
                          ? 'AI 正在按意见定向精修本章…'
                          : 'AI 正在流式起草本章…'}
                    </span>
                    <span className="mono">{countWordsClient(draftStreamText)} 字</span>
                  </div>
                  {draftStreamMode === 'continue' && content.trim() && (
                    <div className="prose-streaming-preview" style={{ opacity: 0.72, paddingBottom: 0 }}>
                      {content}
                    </div>
                  )}
                  <div className="prose-streaming-preview" data-testid="draft-stream-preview">
                    {draftStreamText || '正在等待首个正文字符（右侧可查看思考进度）…'}
                  </div>
                </>
              ) : (
                <textarea
                  ref={textareaRef}
                  className="prose-textarea"
                  style={{ fontSize }}
                  data-testid="prose-editor"
                  placeholder="从这里落笔。选中任意 8 字以上段落可呼出 AI 划词精修工具条…"
                  value={content}
                  onChange={(e) => {
                    setContent(e.target.value);
                    scheduleSave();
                  }}
                  onSelect={handleSelectText}
                  onMouseUp={handleSelectText}
                />
              )}
            </>
          )}

          {!draftStreaming &&
            (hasPrevChapter ||
              hasNextChapter ||
              Boolean(onCreateNextChapter) ||
              (wordCount >= 200 && !chapter.summary.trim())) && (
              <div className="editor-footer-nav">
                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={!hasPrevChapter}
                    onClick={() => onNavigateChapter?.('prev')}
                  >
                    ← 上一章
                  </button>
                  {hasNextChapter ? (
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => onNavigateChapter?.('next')}
                    >
                      下一章 →
                    </button>
                  ) : onCreateNextChapter ? (
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      onClick={onCreateNextChapter}
                    >
                      + 新建下一章 →
                    </button>
                  ) : (
                    <button type="button" className="btn btn-sm" disabled>
                      下一章 →
                    </button>
                  )}
                </div>
                {wordCount >= 200 && !chapter.summary.trim() && onOpenMemoryTab && (
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={onOpenMemoryTab}
                  >
                    ✦ 本章尚未同步记忆 → 去提炼记忆
                  </button>
                )}
              </div>
            )}
        </div>
      </div>

      {selRange && !draftStreaming && viewMode === 'edit' && (
        <div className="rewrite-bar" data-testid="rewrite-bar">
          <div className="rewrite-presets">
            <span className="pill pill-accent">已选 {selRange.text.length} 字</span>
            {REWRITE_PRESETS.map((p) => (
              <button
                key={p.key}
                type="button"
                className="btn btn-xs"
                disabled={rewriting}
                onClick={() => runRewrite(p.key)}
              >
                {p.label}
              </button>
            ))}
            <button
              type="button"
              className="btn btn-xs btn-ghost"
              style={{ marginLeft: 'auto' }}
              onClick={() => {
                rewriteAbortRef.current?.abort();
                setSelRange(null);
                setRewriteOutput('');
                setRewriteMetrics(null);
              }}
            >
              关闭
            </button>
          </div>

          <div style={{ display: 'flex', gap: 6 }}>
            <input
              className="input"
              placeholder="或输入自定义精修要求（如：把节奏再压紧半拍）…"
              value={customInstruction}
              onChange={(e) => setCustomInstruction(e.target.value)}
              disabled={rewriting}
            />
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={rewriting}
              onClick={() => runRewrite('custom')}
            >
              {rewriting ? '改写中…' : '执行'}
            </button>
          </div>

          <MetricsBar
            streaming={rewriting}
            phase={rewritePhase}
            elapsedMs={rewriteElapsed}
            ttftMs={rewriteTtft}
            thinkingChars={rewriteThinkChars}
            thinkingPreview={rewriteThinkPreview}
            outputChars={rewriteOutput.length}
            metrics={rewriteMetrics}
            compact
            onCancel={() => rewriteAbortRef.current?.abort()}
          />

          {(rewriteOutput || rewriting) && (
            <>
              <div className="diff-grid">
                <div className="diff-box before">{selRange.text}</div>
                <div className="diff-box after" data-testid="rewrite-after">
                  {rewriteOutput || '正在构思替换句…'}
                </div>
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => {
                    rewriteAbortRef.current?.abort();
                    setRewriteOutput('');
                    setRewriteMetrics(null);
                  }}
                >
                  放弃
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={rewriting || !rewriteOutput.trim()}
                  onClick={handleApplyRewrite}
                >
                  替换应用
                </button>
              </div>
            </>
          )}
        </div>
      )}

      {compareVersion && (
        <DiffModal
          mode="version"
          title={`版本对比 · ${VERSION_SOURCE_LABEL[compareVersion.source] || compareVersion.source}`}
          subtitle={`快照时间：${formatShortTime(compareVersion.created_at)}`}
          beforeText={content}
          afterText={compareVersion.content}
          beforeLabel="当前正文"
          afterLabel="历史快照"
          onClose={() => setCompareVersion(null)}
          onApply={async () => {
            const vid = compareVersion.id;
            setCompareVersion(null);
            await handleRestore(vid);
          }}
        />
      )}

      {showReviseDiffModal && reviseDiff && reviseDiff.chapterId === chapter.id && (
        <DiffModal
          mode="revise"
          title="定向改稿 · 逐段审阅"
          subtitle="可逐段选择采用改稿或保留原稿段落，保存时自动保留快照"
          beforeText={reviseDiff.before}
          afterText={reviseDiff.after}
          beforeLabel="原稿"
          afterLabel="改稿"
          onClose={() => setShowReviseDiffModal(false)}
          onApply={async (finalText, action) => {
            setShowReviseDiffModal(false);
            setContent(finalText);
            await flushSave({ content: finalText }, true);
            onDismissReviseDiff?.();
            onNotify(
              action === 'all_before'
                ? '已全部撤回原稿'
                : action === 'all_after'
                  ? '已保留全部改稿'
                  : '已按勾选段落合并保存',
            );
          }}
        />
      )}
    </section>
  );
}
