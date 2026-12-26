import { useEffect, useRef, useState } from 'react';
import {
  BriefResponse,
  CallMetrics,
  Chapter,
  CraftReport,
  CritiqueRecord,
  CritiqueResult,
  MemoryProposal,
  MemorySelection,
  api,
  formatShortTime,
} from '../api';
import { CritiqueSection } from './CritiqueSection';
import { MetricsBar } from './MetricsBar';

const DRAFT_DIRECTION_CHIPS = ['压紧节奏', '强化打脸爽感', '拉满悬疑压迫', '多写活人对白'];

interface CopilotPaneProps {
  chapter: Chapter | null;
  defaultTargetWords: number;
  activeTab?: 'write' | 'critique' | 'memory';
  onTabChange?: (tab: 'write' | 'critique' | 'memory') => void;
  onLocateQuote?: (quote: string) => void;
  onReplaceQuote?: (quote: string, replacement: string) => Promise<boolean | void>;
  draftStreaming: boolean;
  draftPhase: 'thinking' | 'writing';
  draftElapsedMs: number;
  draftTtftMs: number | null;
  draftThinkChars: number;
  draftThinkPreview: string;
  draftOutputChars: number;
  draftMetrics: CallMetrics | null;
  onStartDraft: (opts: {
    mode: 'full' | 'continue' | 'revise';
    instruction: string;
    targetWords: number;
  }) => void;
  onStopDraft: () => void;
  proposals: MemoryProposal[];
  onProposalsRefresh: () => Promise<void>;
  onBookRefresh: () => Promise<void>;
  onUsageRefresh: () => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

type ProposalDraftSel = {
  summary: boolean;
  timeline_marker: boolean;
  character_updates: Record<number, boolean>;
  new_characters: Record<number, boolean>;
  thread_updates: Record<number, boolean>;
  lore_updates: Record<number, boolean>;
};

function buildDefaultSelection(p: MemoryProposal): ProposalDraftSel {
  const payload = p.payload || {};
  const mapAll = (len: number) =>
    Object.fromEntries(Array.from({ length: len }, (_, i) => [i, true]));
  return {
    summary: Boolean(payload.summary),
    timeline_marker: Boolean(payload.timeline_marker),
    character_updates: mapAll((payload.character_updates || []).length),
    new_characters: mapAll((payload.new_characters || []).length),
    thread_updates: mapAll((payload.thread_updates || []).length),
    lore_updates: mapAll((payload.lore_updates || []).length),
  };
}

function toApiSelection(sel: ProposalDraftSel): MemorySelection {
  const picked = (rec: Record<number, boolean>) =>
    Object.entries(rec)
      .filter(([, v]) => v)
      .map(([k]) => Number(k));
  return {
    summary: sel.summary,
    timeline_marker: sel.timeline_marker,
    character_updates: picked(sel.character_updates),
    new_characters: picked(sel.new_characters),
    thread_updates: picked(sel.thread_updates),
    lore_updates: picked(sel.lore_updates),
  };
}

export function CopilotPane({
  chapter,
  defaultTargetWords,
  activeTab,
  onTabChange,
  onLocateQuote,
  onReplaceQuote,
  draftStreaming,
  draftPhase,
  draftElapsedMs,
  draftTtftMs,
  draftThinkChars,
  draftThinkPreview,
  draftOutputChars,
  draftMetrics,
  onStartDraft,
  onStopDraft,
  proposals,
  onProposalsRefresh,
  onBookRefresh,
  onUsageRefresh,
  onNotify,
}: CopilotPaneProps) {
  const [internalTab, setInternalTab] = useState<'write' | 'critique' | 'memory'>('write');
  const tab = activeTab ?? internalTab;
  const setTab = (next: 'write' | 'critique' | 'memory') => {
    setInternalTab(next);
    onTabChange?.(next);
  };

  // Draft controls
  const [mode, setMode] = useState<'full' | 'continue' | 'revise'>('full');
  const [targetWords, setTargetWords] = useState(defaultTargetWords || 2800);
  const [instruction, setInstruction] = useState('');
  const [brief, setBrief] = useState<BriefResponse | null>(null);
  const [showBrief, setShowBrief] = useState(false);

  // Instant zero-LLM Craft check state
  const [craft, setCraft] = useState<CraftReport | null>(null);
  const [craftLoading, setCraftLoading] = useState(false);

  // Critique state (streaming + cancellable)
  const [critiqueFocus, setCritiqueFocus] = useState('');
  const [critiquing, setCritiquing] = useState(false);
  const [critiquePhase, setCritiquePhase] = useState<'thinking' | 'writing' | 'working'>('working');
  const [critiqueStageText, setCritiqueStageText] = useState('');
  const [critiqueThinkChars, setCritiqueThinkChars] = useState(0);
  const [critiqueThinkPreview, setCritiqueThinkPreview] = useState('');
  const [critiqueOutputChars, setCritiqueOutputChars] = useState(0);
  const [critiqueElapsed, setCritiqueElapsed] = useState(0);
  const [critiqueMetrics, setCritiqueMetrics] = useState<CallMetrics | null>(null);
  const [critique, setCritique] = useState<CritiqueResult | null>(null);
  const [critiqueHistory, setCritiqueHistory] = useState<CritiqueRecord[]>([]);
  const [activeCritiqueId, setActiveCritiqueId] = useState<string | null>(null);
  const [appliedFixIndices, setAppliedFixIndices] = useState<number[]>([]);
  const [selectedIssues, setSelectedIssues] = useState<Record<number, boolean>>({});
  const [selectedTopFixes, setSelectedTopFixes] = useState<Record<number, boolean>>({});
  const critiqueAbortRef = useRef<AbortController | null>(null);

  // Memory state (streaming + cancellable)
  const [extracting, setExtracting] = useState(false);
  const [extractPhase, setExtractPhase] = useState<'thinking' | 'writing' | 'working'>('working');
  const [extractStageText, setExtractStageText] = useState('');
  const [extractThinkChars, setExtractThinkChars] = useState(0);
  const [extractThinkPreview, setExtractThinkPreview] = useState('');
  const [extractOutputChars, setExtractOutputChars] = useState(0);
  const [extractElapsed, setExtractElapsed] = useState(0);
  const [extractMetrics, setExtractMetrics] = useState<CallMetrics | null>(null);
  const [selMap, setSelMap] = useState<Record<string, ProposalDraftSel>>({});
  const [showProcessed, setShowProcessed] = useState(false);
  const extractAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setTargetWords(defaultTargetWords || 2800);
  }, [defaultTargetWords]);

  const applyCritiqueSelectionDefaults = (result: CritiqueResult | null) => {
    setAppliedFixIndices([]);
    setSelectedIssues(
      Object.fromEntries(
        (result?.character_and_continuity?.issues || []).map((_, i) => [i, true]),
      ),
    );
    setSelectedTopFixes(
      Object.fromEntries((result?.top_3_fixes || []).map((_, i) => [i, true])),
    );
  };

  useEffect(() => {
    setCritique(null);
    setCritiqueHistory([]);
    setActiveCritiqueId(null);
    setCritiqueMetrics(null);
    setAppliedFixIndices([]);
    setSelectedIssues({});
    setSelectedTopFixes({});
    if (!chapter?.id) return;
    let cancelled = false;
    api
      .listCritiques(chapter.id)
      .then((list) => {
        if (cancelled || !Array.isArray(list)) return;
        setCritiqueHistory(list);
        if (list.length > 0 && list[0]?.critique) {
          setActiveCritiqueId(list[0].id);
          setCritique(list[0].critique);
          applyCritiqueSelectionDefaults(list[0].critique);
        }
      })
      .catch(() => {
        // Quiet fallback if endpoint is unavailable.
      });
    return () => {
      cancelled = true;
    };
  }, [chapter?.id]);

  const loadCraft = async (chapterId: string) => {
    setCraftLoading(true);
    try {
      const report = await api.getChapterCraft(chapterId);
      setCraft(report);
    } catch {
      // Quiet fallback so editing isn't disrupted.
    } finally {
      setCraftLoading(false);
    }
  };

  useEffect(() => {
    if (!chapter || (chapter.content || '').trim().length < 20) {
      setCraft(null);
      return;
    }
    if (tab !== 'critique') return;
    void loadCraft(chapter.id);
  }, [chapter?.id, chapter?.updated_at, tab]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    setSelMap((prev) => {
      const next = { ...prev };
      for (const p of proposals) {
        if (p.status === 'pending' && !next[p.id]) {
          next[p.id] = buildDefaultSelection(p);
        }
      }
      return next;
    });
  }, [proposals]);

  useEffect(() => {
    if (!critiquing) return;
    const t0 = Date.now();
    setCritiqueElapsed(0);
    const id = window.setInterval(() => setCritiqueElapsed(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [critiquing]);

  useEffect(() => {
    if (!extracting) return;
    const t0 = Date.now();
    setExtractElapsed(0);
    const id = window.setInterval(() => setExtractElapsed(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [extracting]);

  const handleOpenBrief = async () => {
    if (!chapter) return;
    try {
      const data = await api.getBrief(chapter.id, mode === 'continue');
      setBrief(data);
      setShowBrief(true);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '读取简报失败', true);
    }
  };

  const handleCritique = async () => {
    if (!chapter) return;
    const controller = new AbortController();
    critiqueAbortRef.current = controller;
    setCritiquing(true);
    setCritiquePhase('working');
    setCritiqueStageText('正在准备主编毒舌审读…');
    setCritiqueThinkChars(0);
    setCritiqueThinkPreview('');
    setCritiqueOutputChars(0);
    setCritiqueMetrics(null);
    setAppliedFixIndices([]);
    try {
      const res = await api.critiqueChapter(chapter.id, critiqueFocus.trim(), {
        signal: controller.signal,
        onEvent: (ev) => {
          if (ev.type === 'stage') {
            setCritiquePhase('working');
            setCritiqueStageText(ev.message);
          } else if (ev.type === 'thinking') {
            setCritiquePhase('thinking');
            setCritiqueThinkChars((c) => c + ev.text.length);
            setCritiqueThinkPreview((p) => (p + ev.text).slice(-1400));
          } else if (ev.type === 'delta') {
            setCritiquePhase('working');
            setCritiqueStageText('正在整理审读报告 JSON…');
            setCritiqueOutputChars((c) => c + ev.text.length);
          }
        },
      });
      setCritique(res.critique);
      if (res.critique_record) {
        setCritiqueHistory((prev) => [
          res.critique_record!,
          ...prev.filter((item) => item.id !== res.critique_record!.id),
        ]);
        setActiveCritiqueId(res.critique_record.id);
      }
      applyCritiqueSelectionDefaults(res.critique);
      if (res.metrics) setCritiqueMetrics(res.metrics);
      await onUsageRefresh();
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        onNotify('已取消审读');
      } else {
        onNotify(err instanceof Error ? err.message : '审读失败', true);
      }
    } finally {
      setCritiquing(false);
      critiqueAbortRef.current = null;
    }
  };

  const handleExtractMemory = async () => {
    if (!chapter) return;
    const controller = new AbortController();
    extractAbortRef.current = controller;
    setExtracting(true);
    setExtractPhase('working');
    setExtractStageText('正在准备提炼本章记忆…');
    setExtractThinkChars(0);
    setExtractThinkPreview('');
    setExtractOutputChars(0);
    setExtractMetrics(null);
    try {
      const res = await api.extractMemory(chapter.id, {
        signal: controller.signal,
        onEvent: (ev) => {
          if (ev.type === 'stage') {
            setExtractPhase('working');
            setExtractStageText(ev.message);
          } else if (ev.type === 'thinking') {
            setExtractPhase('thinking');
            setExtractThinkChars((c) => c + ev.text.length);
            setExtractThinkPreview((p) => (p + ev.text).slice(-1400));
          } else if (ev.type === 'delta') {
            setExtractPhase('working');
            setExtractStageText('正在整理记忆变更 JSON…');
            setExtractOutputChars((c) => c + ev.text.length);
          }
        },
      });
      if (res.metrics) setExtractMetrics(res.metrics);
      await onProposalsRefresh();
      await onUsageRefresh();
      onNotify('已生成待确认记忆提议');
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        onNotify('已取消提炼记忆');
      } else {
        onNotify(err instanceof Error ? err.message : '提炼记忆失败', true);
      }
    } finally {
      setExtracting(false);
      extractAbortRef.current = null;
    }
  };

  const handleApplyProposal = async (p: MemoryProposal) => {
    try {
      const draftSel = selMap[p.id] || buildDefaultSelection(p);
      await api.applyProposal(p.id, toApiSelection(draftSel));
      await onProposalsRefresh();
      await onBookRefresh();
      onNotify('已应用所选记忆到设定与台账');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '应用失败', true);
    }
  };

  const handleDismissProposal = async (p: MemoryProposal) => {
    try {
      await api.dismissProposal(p.id);
      await onProposalsRefresh();
      onNotify('已忽略该提议');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '操作失败', true);
    }
  };

  const pendingProposals = proposals.filter((p) => p.status === 'pending');
  const otherProposals = proposals.filter((p) => p.status !== 'pending');

  const compileSelectedCritiqueFixes = () => {
    if (!critique) return '';
    const lines: string[] = [];
    (critique.top_3_fixes || []).forEach((fix, i) => {
      if (selectedTopFixes[i]) lines.push(`- ${fix}`);
    });
    (critique.character_and_continuity?.issues || []).forEach((issue, i) => {
      if (selectedIssues[i]) lines.push(`- [逻辑/人设] ${issue}`);
    });
    return lines.join('\n');
  };

  return (
    <aside className="pane-right">
      <div className="tabs-bar">
        <button
          type="button"
          className={`tab-btn${tab === 'write' ? ' active' : ''}`}
          onClick={() => setTab('write')}
        >
          写作
        </button>
        <button
          type="button"
          className={`tab-btn${tab === 'critique' ? ' active' : ''}`}
          onClick={() => setTab('critique')}
        >
          审读
        </button>
        <button
          type="button"
          className={`tab-btn${tab === 'memory' ? ' active' : ''}`}
          onClick={() => setTab('memory')}
        >
          记忆同步
          {pendingProposals.length > 0 && (
            <span className="pill pill-accent" style={{ padding: '0 6px' }}>
              {pendingProposals.length}
            </span>
          )}
        </button>
      </div>

      <div className="pane-scroll">
        {!chapter ? (
          <p className="muted" style={{ fontSize: 12 }}>先选择一章</p>
        ) : tab === 'write' ? (
          <>
            <div className="form-grid-2">
              <div className="field">
                <label>写作模式</label>
                <select
                  className="select"
                  value={mode}
                  onChange={(e) => setMode(e.target.value as 'full' | 'continue' | 'revise')}
                  disabled={draftStreaming}
                >
                  <option value="full">起草全章</option>
                  <option value="continue">无缝续写</option>
                  <option value="revise" disabled={!(chapter.content || '').trim()}>
                    定向改稿（保底精修）
                  </option>
                </select>
              </div>
              <div className="field">
                <label>目标字数</label>
                <input
                  type="number"
                  min={300}
                  step={100}
                  className="input mono"
                  value={targetWords}
                  onChange={(e) => setTargetWords(Number(e.target.value))}
                  disabled={draftStreaming}
                />
              </div>
            </div>

            <div className="field">
              <label>本轮特别要求（可选）</label>
              <div className="chip-group" style={{ marginBottom: 4 }}>
                {DRAFT_DIRECTION_CHIPS.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    className="chip"
                    style={{ padding: '2px 8px', fontSize: 11 }}
                    disabled={draftStreaming}
                    onClick={() =>
                      setInstruction((prev) =>
                        prev.includes(chip) ? prev : prev.trim() ? `${prev.trim()}，${chip}` : chip,
                      )
                    }
                  >
                    + {chip}
                  </button>
                ))}
              </div>
              <textarea
                className="textarea"
                rows={4}
                placeholder="例如：这一场把反派的压迫感写冷一点，别急着摊牌…"
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                disabled={draftStreaming}
              />
            </div>

            {mode === 'full' && (chapter.content || '').trim().length > 50 && (
              <div className="draft-warn-banner">
                <span>已有 {chapter.content.trim().length} 字草稿，重起草会自动保留历史快照。</span>
                <button
                  type="button"
                  className="btn btn-xs"
                  onClick={() => setMode('continue')}
                >
                  切为无缝续写
                </button>
              </div>
            )}

            {mode === 'revise' && (
              <div className="draft-info-banner">
                保底精修：保留好开场与强钩子，只按下方修改意见定点修补逻辑、节奏与 AI 味，原稿会自动留快照。
              </div>
            )}

            <div style={{ display: 'flex', gap: 6 }}>
              {draftStreaming ? (
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ flex: 1, background: 'var(--danger)', borderColor: 'var(--danger)' }}
                  onClick={onStopDraft}
                >
                  ■ 停止生成
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ flex: 1 }}
                  onClick={() =>
                    onStartDraft({
                      mode,
                      instruction: instruction.trim(),
                      targetWords,
                    })
                  }
                >
                  {mode === 'continue'
                    ? '继续往下写'
                    : mode === 'revise'
                      ? '开始定向改稿'
                      : '开始起草'}
                </button>
              )}
              <button type="button" className="btn" onClick={handleOpenBrief}>
                查看简报
              </button>
            </div>

            <MetricsBar
              streaming={draftStreaming}
              phase={draftPhase}
              elapsedMs={draftElapsedMs}
              ttftMs={draftTtftMs}
              thinkingChars={draftThinkChars}
              thinkingPreview={draftThinkPreview}
              outputChars={draftOutputChars}
              metrics={draftMetrics}
            />

            <p className="muted" style={{ fontSize: 12, margin: '4px 0 0', lineHeight: 1.6 }}>
              提示：起草自动装配五层高信噪比简报（铁律 / 文风样文 / 出场角色 / 触发设定与未完伏笔 / 上一章实文尾段），且会保存原有草稿快照。
            </p>
          </>
        ) : tab === 'critique' ? (
          <CritiqueSection
            hasContent={Boolean(chapter && (chapter.content || '').trim().length >= 20)}
            craft={craft}
            craftLoading={craftLoading}
            onRefreshCraft={() => {
              if (chapter) void loadCraft(chapter.id);
            }}
            critiqueFocus={critiqueFocus}
            onFocusChange={setCritiqueFocus}
            critiquing={critiquing}
            draftStreaming={draftStreaming}
            critiquePhase={critiquePhase}
            critiqueStageText={critiqueStageText}
            critiqueElapsed={critiqueElapsed}
            critiqueThinkChars={critiqueThinkChars}
            critiqueThinkPreview={critiqueThinkPreview}
            critiqueOutputChars={critiqueOutputChars}
            critiqueMetrics={critiqueMetrics}
            onRunCritique={() => void handleCritique()}
            onCancelCritique={() => critiqueAbortRef.current?.abort()}
            history={critiqueHistory}
            activeRecordId={activeCritiqueId}
            onSelectRecord={(rec) => {
              setActiveCritiqueId(rec.id);
              setCritique(rec.critique);
              applyCritiqueSelectionDefaults(rec.critique);
            }}
            critique={critique}
            appliedFixIndices={appliedFixIndices}
            selectedIssues={selectedIssues}
            selectedTopFixes={selectedTopFixes}
            onToggleIssue={(i, checked) =>
              setSelectedIssues((prev) => ({ ...prev, [i]: checked }))
            }
            onToggleTopFix={(i, checked) =>
              setSelectedTopFixes((prev) => ({ ...prev, [i]: checked }))
            }
            compiledFixes={compileSelectedCritiqueFixes()}
            onLocateQuote={onLocateQuote}
            onReplaceQuote={onReplaceQuote}
            onMarkAppliedFix={(i) =>
              setAppliedFixIndices((prev) => (prev.includes(i) ? prev : [...prev, i]))
            }
            onTriggerRevise={(compiled) => {
              if (!compiled) {
                onNotify('请先勾选至少一条修改意见', true);
                return;
              }
              setMode('revise');
              setInstruction(compiled);
              setTab('write');
              onStartDraft({
                mode: 'revise',
                instruction: compiled,
                targetWords,
              });
            }}
            onSendFixesToDraft={(compiled) => {
              if (!compiled) {
                onNotify('请先勾选至少一条修改意见', true);
                return;
              }
              setMode('revise');
              setInstruction(compiled);
              setTab('write');
            }}
          />
        ) : (
          <>
            <button
              type="button"
              className="btn btn-primary"
              onClick={handleExtractMemory}
              disabled={extracting || draftStreaming}
            >
              {extracting ? '提炼中…' : '✦ AI 提炼本章记忆'}
            </button>

            <MetricsBar
              streaming={extracting}
              phase={extractPhase}
              stageText={extractStageText}
              elapsedMs={extractElapsed}
              thinkingChars={extractThinkChars}
              thinkingPreview={extractThinkPreview}
              outputChars={extractOutputChars}
              metrics={extractMetrics}
              onCancel={() => extractAbortRef.current?.abort()}
            />

            {pendingProposals.length === 0 ? (
              <p className="muted" style={{ fontSize: 12, margin: '4px 0' }}>
                暂无待确认提议。网页 AI 提炼或外部 Agent 使用 <code>--propose</code> 提交的记忆变化会出现在这里。
              </p>
            ) : (
              pendingProposals.map((p) => {
                const payload = p.payload || {};
                const sel = selMap[p.id] || buildDefaultSelection(p);
                const updateSel = (patch: Partial<ProposalDraftSel>) =>
                  setSelMap((prev) => ({ ...prev, [p.id]: { ...sel, ...patch } }));

                return (
                  <div key={p.id} className="item-card" data-testid={`proposal-card-${p.id}`}>
                    <div className="item-card-head">
                      <span className="pill pill-accent">待确认记忆</span>
                      <span className="muted" style={{ fontSize: 11 }}>
                        {formatShortTime(p.created_at)}
                      </span>
                    </div>

                    <div className="mem-group">
                      {payload.summary && (
                        <label className="mem-item">
                          <input
                            type="checkbox"
                            checked={sel.summary}
                            onChange={(e) => updateSel({ summary: e.target.checked })}
                          />
                          <div>
                            <strong>摘要：</strong>
                            {payload.summary}
                          </div>
                        </label>
                      )}
                      {payload.timeline_marker && (
                        <label className="mem-item">
                          <input
                            type="checkbox"
                            checked={sel.timeline_marker}
                            onChange={(e) => updateSel({ timeline_marker: e.target.checked })}
                          />
                          <div>
                            <strong>时间锚点：</strong>
                            {payload.timeline_marker}
                          </div>
                        </label>
                      )}
                      {(payload.character_updates || []).map((cu, idx) => (
                        <label key={`cu-${idx}`} className="mem-item">
                          <input
                            type="checkbox"
                            checked={Boolean(sel.character_updates[idx])}
                            onChange={(e) =>
                              updateSel({
                                character_updates: {
                                  ...sel.character_updates,
                                  [idx]: e.target.checked,
                                },
                              })
                            }
                          />
                          <div>
                            <strong>角色现状 · {cu.name}：</strong>
                            {cu.current_state}
                          </div>
                        </label>
                      ))}
                      {(payload.new_characters || []).map((nc, idx) => (
                        <label key={`nc-${idx}`} className="mem-item">
                          <input
                            type="checkbox"
                            checked={Boolean(sel.new_characters[idx])}
                            onChange={(e) =>
                              updateSel({
                                new_characters: { ...sel.new_characters, [idx]: e.target.checked },
                              })
                            }
                          />
                          <div>
                            <strong>新角色 · {nc.name}：</strong>
                            {nc.profile || nc.current_state}
                          </div>
                        </label>
                      ))}
                      {(payload.thread_updates || []).map((tu, idx) => (
                        <label key={`tu-${idx}`} className="mem-item">
                          <input
                            type="checkbox"
                            checked={Boolean(sel.thread_updates[idx])}
                            onChange={(e) =>
                              updateSel({
                                thread_updates: { ...sel.thread_updates, [idx]: e.target.checked },
                              })
                            }
                          />
                          <div>
                            <strong>伏笔[{tu.action || 'new'}] · {tu.title}：</strong>
                            {tu.description}
                          </div>
                        </label>
                      ))}
                      {(payload.lore_updates || []).map((lu, idx) => (
                        <label key={`lu-${idx}`} className="mem-item">
                          <input
                            type="checkbox"
                            checked={Boolean(sel.lore_updates[idx])}
                            onChange={(e) =>
                              updateSel({
                                lore_updates: { ...sel.lore_updates, [idx]: e.target.checked },
                              })
                            }
                          />
                          <div>
                            <strong>设定 · {lu.title}：</strong>
                            {lu.content}
                          </div>
                        </label>
                      ))}
                    </div>

                    <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
                      <button
                        type="button"
                        className="btn btn-xs btn-ghost"
                        onClick={() => handleDismissProposal(p)}
                      >
                        忽略
                      </button>
                      <button
                        type="button"
                        className="btn btn-xs btn-primary"
                        onClick={() => handleApplyProposal(p)}
                      >
                        应用所选
                      </button>
                    </div>
                  </div>
                );
              })
            )}

            {otherProposals.length > 0 && (
              <div>
                <button
                  type="button"
                  className="btn btn-xs btn-ghost"
                  onClick={() => setShowProcessed((v) => !v)}
                >
                  {showProcessed ? '▾' : '▸'} 已处理记录 ({otherProposals.length})
                </button>
                {showProcessed && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 6 }}>
                    {otherProposals.map((p) => (
                      <div key={p.id} className="item-card" style={{ opacity: 0.72, padding: 8 }}>
                        <div className="item-card-head">
                          <span className={`pill ${p.status === 'applied' ? 'pill-ok' : ''}`}>
                            {p.status === 'applied' ? '已应用' : '已忽略'}
                          </span>
                          <span className="muted" style={{ fontSize: 11 }}>
                            {formatShortTime(p.applied_at || p.created_at)}
                          </span>
                        </div>
                        {p.payload?.summary && (
                          <div className="muted" style={{ fontSize: 11 }}>
                            {p.payload.summary.slice(0, 90)}…
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>

      {showBrief && brief && (
        <div className="modal-backdrop" onClick={() => setShowBrief(false)}>
          <div className="modal-card wide" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <h2>
                第{brief.chapter_no}章 · 五层高信噪比简报（{brief.stats.char_count} 字）
              </h2>
              <div style={{ display: 'flex', gap: 6 }}>
                <button
                  type="button"
                  className="btn btn-xs"
                  onClick={async () => {
                    await navigator.clipboard.writeText(brief.brief_markdown);
                    onNotify('已复制简报 Markdown');
                  }}
                >
                  复制全文
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => setShowBrief(false)}
                >
                  ✕
                </button>
              </div>
            </div>
            <div className="modal-body">
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                <span className="pill">角色 {brief.stats.character_count}</span>
                <span className="pill">设定 {brief.stats.lore_count}</span>
                <span className="pill">伏笔 {brief.stats.thread_count}</span>
                <span className="pill">近期摘要 {brief.stats.recent_summary_count}</span>
                <span className="pill">
                  上章尾段 {brief.stats.has_previous_tail ? '已挂载' : '无'}
                </span>
                <span className="pill">跨章召回 {brief.stats.recalled_passage_count}</span>
              </div>
              <pre className="code-block">{brief.brief_markdown}</pre>
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}
