import { useEffect, useRef, useState } from 'react';
import {
  BriefResponse,
  CallMetrics,
  Chapter,
  CraftReport,
  CritiqueResult,
  MemoryProposal,
  MemorySelection,
  api,
  formatShortTime,
} from '../api';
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

  useEffect(() => {
    setCritique(null);
    setCritiqueMetrics(null);
    setAppliedFixIndices([]);
    setSelectedIssues({});
    setSelectedTopFixes({});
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
      setSelectedIssues(
        Object.fromEntries(
          (res.critique.character_and_continuity?.issues || []).map((_, i) => [i, true]),
        ),
      );
      setSelectedTopFixes(
        Object.fromEntries((res.critique.top_3_fixes || []).map((_, i) => [i, true])),
      );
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
          <>
            {chapter && (chapter.content || '').trim().length >= 20 && (
              <div className="craft-card" data-testid="craft-report-card">
                <div className="item-card-head">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <strong style={{ fontSize: 12 }}>零 LLM 文风体检</strong>
                    {craft && (
                      <span
                        className={`pill craft-score-pill ${
                          craft.craft_score >= 85
                            ? 'pill-ok'
                            : craft.craft_score >= 68
                              ? 'pill-warn'
                              : 'pill-danger'
                        }`}
                      >
                        体检 {craft.craft_score} 分
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    className="btn btn-xs btn-ghost"
                    disabled={craftLoading}
                    onClick={() => void loadCraft(chapter.id)}
                  >
                    {craftLoading ? '检测中…' : '重检'}
                  </button>
                </div>

                {craft && (
                  <>
                    <div className="craft-pills">
                      <span
                        className={`pill ${
                          craft.length_status === 'ok' ? 'pill-ok' : 'pill-warn'
                        }`}
                      >
                        篇幅 {Math.round(craft.length_ratio * 100)}%
                      </span>
                      <span className="pill">
                        对白 {Math.round(craft.dialogue_ratio * 100)}%
                      </span>
                      <span
                        className={`pill ${
                          craft.short_narrative_ratio > 0.58 ? 'pill-warn' : ''
                        }`}
                      >
                        短段 {Math.round(craft.short_narrative_ratio * 100)}%
                      </span>
                      <span className="pill">均段 {craft.avg_paragraph_chars} 字</span>
                    </div>

                    {craft.cliche_hits.length > 0 && (
                      <div className="craft-hits">
                        {craft.cliche_hits.map((hit) => (
                          <button
                            key={hit.phrase}
                            type="button"
                            className="craft-hit-chip"
                            title={`点击定位：${hit.snippet}`}
                            onClick={() => onLocateQuote?.(hit.snippet)}
                          >
                            {hit.phrase} ×{hit.count}
                          </button>
                        ))}
                      </div>
                    )}

                    {craft.alerts.length > 0 ? (
                      <ul className="craft-alerts">
                        {craft.alerts.map((a, idx) => (
                          <li key={idx}>{a}</li>
                        ))}
                      </ul>
                    ) : (
                      <div style={{ fontSize: 12, color: 'var(--ok)' }}>
                        节奏、对白与洁净度良好，未发现常见 AI 套话。
                      </div>
                    )}

                    {craft.overdue_threads.length > 0 && (
                      <div className="craft-overdue">
                        {craft.overdue_threads.slice(0, 3).map((t) => (
                          <span key={t.id} className="pill pill-warn">
                            超期伏笔：{t.title}（{t.chapters_open} 章未收）
                          </span>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}

            <div className="field">
              <label>审读重点（可选）</label>
              <input
                className="input"
                placeholder="默认全面毒舌审读：开场、AI味、对白、连续性、钩子"
                value={critiqueFocus}
                onChange={(e) => setCritiqueFocus(e.target.value)}
              />
            </div>
            <button
              type="button"
              className="btn btn-primary"
              onClick={handleCritique}
              disabled={critiquing || draftStreaming}
            >
              {critiquing ? '审读中…' : '主编毒舌审读'}
            </button>

            <MetricsBar
              streaming={critiquing}
              phase={critiquePhase}
              stageText={critiqueStageText}
              elapsedMs={critiqueElapsed}
              thinkingChars={critiqueThinkChars}
              thinkingPreview={critiqueThinkPreview}
              outputChars={critiqueOutputChars}
              metrics={critiqueMetrics}
              onCancel={() => critiqueAbortRef.current?.abort()}
            />

            {critique && (
              <>
                <div className="critique-card">
                  <strong style={{ fontSize: 12, color: 'var(--accent)' }}>总评</strong>
                  <div>{critique.overall_verdict}</div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 4 }}>
                    <span className="pill">
                      开场钩子：{critique.opening_hook?.score || '-'}
                    </span>
                    <span className="pill">
                      章末钩子：{critique.pacing_and_ending_hook?.score || '-'}
                    </span>
                  </div>
                  {critique.opening_hook?.comment && (
                    <div className="muted" style={{ fontSize: 12 }}>
                      开场：{critique.opening_hook.comment}
                    </div>
                  )}
                  {critique.pacing_and_ending_hook?.comment && (
                    <div className="muted" style={{ fontSize: 12 }}>
                      节奏/钩子：{critique.pacing_and_ending_hook.comment}
                    </div>
                  )}
                </div>

                {(critique.ai_smell_and_fluff || []).length > 0 && (
                  <div className="critique-card">
                    <strong style={{ fontSize: 12 }}>AI 味 / 水词点名</strong>
                    {(critique.ai_smell_and_fluff || []).map((item, i) => (
                      <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <blockquote className="quote-block">{item.quote}</blockquote>
                        <div style={{ fontSize: 12 }}>问题：{item.issue}</div>
                        {item.rewrite_example && (
                          <div style={{ fontSize: 12, color: 'var(--ok)' }}>
                            示范：{item.rewrite_example}
                          </div>
                        )}
                        {(onLocateQuote || (onReplaceQuote && item.rewrite_example)) && (
                          <div className="critique-actions">
                            {onLocateQuote && (
                              <button
                                type="button"
                                className="btn btn-xs"
                                onClick={() => onLocateQuote(item.quote)}
                              >
                                定位原文
                              </button>
                            )}
                            {onReplaceQuote && item.rewrite_example && (
                              <button
                                type="button"
                                className="btn btn-xs btn-primary"
                                disabled={appliedFixIndices.includes(i)}
                                onClick={async () => {
                                  const ok = await onReplaceQuote(item.quote, item.rewrite_example);
                                  if (ok !== false) {
                                    setAppliedFixIndices((prev) =>
                                      prev.includes(i) ? prev : [...prev, i],
                                    );
                                  }
                                }}
                              >
                                {appliedFixIndices.includes(i) ? '已采用 ✓' : '一键采用示范'}
                              </button>
                            )}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                <div className="critique-card">
                  <strong style={{ fontSize: 12 }}>人设与连续性</strong>
                  {(critique.character_and_continuity?.issues || []).length === 0 ? (
                    <div className="muted" style={{ fontSize: 12 }}>未发现明显设定漏洞</div>
                  ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
                      {(critique.character_and_continuity?.issues || []).map((x, i) => (
                        <label key={i} className="critique-check-item">
                          <input
                            type="checkbox"
                            checked={Boolean(selectedIssues[i])}
                            onChange={(e) =>
                              setSelectedIssues((prev) => ({ ...prev, [i]: e.target.checked }))
                            }
                          />
                          <span>{x}</span>
                        </label>
                      ))}
                    </div>
                  )}
                  {(critique.character_and_continuity?.highlights || []).length > 0 && (
                    <div style={{ marginTop: 4 }}>
                      <strong style={{ fontSize: 11, color: 'var(--ok)' }}>写活了的亮点</strong>
                      <ul style={{ margin: '4px 0 0', paddingLeft: 18, fontSize: 12 }}>
                        {(critique.character_and_continuity?.highlights || []).map((x, i) => (
                          <li key={i}>{x}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>

                {(critique.top_3_fixes || []).length > 0 && (
                  <div className="critique-card">
                    <strong style={{ fontSize: 12, color: 'var(--accent)' }}>最该立刻改的 3 条</strong>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 5, fontSize: 12 }}>
                      {(critique.top_3_fixes || []).map((x, i) => (
                        <label key={i} className="critique-check-item">
                          <input
                            type="checkbox"
                            checked={Boolean(selectedTopFixes[i])}
                            onChange={(e) =>
                              setSelectedTopFixes((prev) => ({ ...prev, [i]: e.target.checked }))
                            }
                          />
                          <span>{x}</span>
                        </label>
                      ))}
                    </div>
                    <div style={{ display: 'flex', gap: 6, marginTop: 6, flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        className="btn btn-xs btn-primary"
                        disabled={draftStreaming || !compileSelectedCritiqueFixes()}
                        onClick={() => {
                          const compiled = compileSelectedCritiqueFixes();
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
                      >
                        ✦ 一键按选中意见改稿
                      </button>
                      <button
                        type="button"
                        className="btn btn-xs"
                        disabled={!compileSelectedCritiqueFixes()}
                        onClick={() => {
                          const compiled = compileSelectedCritiqueFixes();
                          if (!compiled) {
                            onNotify('请先勾选至少一条修改意见', true);
                            return;
                          }
                          setMode('revise');
                          setInstruction(compiled);
                          setTab('write');
                        }}
                      >
                        带入改稿栏微调
                      </button>
                    </div>
                  </div>
                )}
              </>
            )}
          </>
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
