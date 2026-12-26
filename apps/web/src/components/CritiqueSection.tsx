import { CallMetrics, CraftReport, CritiqueRecord, CritiqueResult, formatShortTime } from '../api';
import { CraftCard } from './CraftCard';
import { MetricsBar } from './MetricsBar';

interface CritiqueSectionProps {
  hasContent: boolean;
  craft: CraftReport | null;
  craftLoading: boolean;
  onRefreshCraft: () => void;
  critiqueFocus: string;
  onFocusChange: (val: string) => void;
  critiquing: boolean;
  draftStreaming: boolean;
  critiquePhase: 'thinking' | 'writing' | 'working';
  critiqueStageText: string;
  critiqueElapsed: number;
  critiqueThinkChars: number;
  critiqueThinkPreview: string;
  critiqueOutputChars: number;
  critiqueMetrics: CallMetrics | null;
  onRunCritique: () => void;
  onCancelCritique: () => void;
  history: CritiqueRecord[];
  activeRecordId: string | null;
  onSelectRecord: (record: CritiqueRecord) => void;
  critique: CritiqueResult | null;
  appliedFixIndices: number[];
  selectedIssues: Record<number, boolean>;
  selectedTopFixes: Record<number, boolean>;
  onToggleIssue: (idx: number, checked: boolean) => void;
  onToggleTopFix: (idx: number, checked: boolean) => void;
  compiledFixes: string;
  onLocateQuote?: (quote: string) => void;
  onReplaceQuote?: (quote: string, replacement: string) => Promise<boolean | void>;
  onMarkAppliedFix: (idx: number) => void;
  onTriggerRevise: (compiled: string) => void;
  onSendFixesToDraft: (compiled: string) => void;
}

export function CritiqueSection({
  hasContent,
  craft,
  craftLoading,
  onRefreshCraft,
  critiqueFocus,
  onFocusChange,
  critiquing,
  draftStreaming,
  critiquePhase,
  critiqueStageText,
  critiqueElapsed,
  critiqueThinkChars,
  critiqueThinkPreview,
  critiqueOutputChars,
  critiqueMetrics,
  onRunCritique,
  onCancelCritique,
  history,
  activeRecordId,
  onSelectRecord,
  critique,
  appliedFixIndices,
  selectedIssues,
  selectedTopFixes,
  onToggleIssue,
  onToggleTopFix,
  compiledFixes,
  onLocateQuote,
  onReplaceQuote,
  onMarkAppliedFix,
  onTriggerRevise,
  onSendFixesToDraft,
}: CritiqueSectionProps) {
  return (
    <>
      {hasContent && (
        <CraftCard
          craft={craft}
          loading={craftLoading}
          onRefresh={onRefreshCraft}
          onLocateQuote={onLocateQuote}
        />
      )}

      <div className="field">
        <label>审读重点（可选）</label>
        <input
          className="input"
          placeholder="默认全面毒舌审读：开场、AI味、对白、连续性、钩子"
          value={critiqueFocus}
          onChange={(e) => onFocusChange(e.target.value)}
        />
      </div>
      <button
        type="button"
        className="btn btn-primary"
        onClick={onRunCritique}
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
        onCancel={onCancelCritique}
      />

      {history.length > 0 && (
        <div className="field" data-testid="critique-history-select">
          <label>历史审读记录（已自动落库，刷新不丢）</label>
          <select
            className="select"
            value={activeRecordId || history[0].id}
            onChange={(e) => {
              const rec = history.find((item) => item.id === e.target.value);
              if (rec) onSelectRecord(rec);
            }}
          >
            {history.map((rec, idx) => (
              <option key={rec.id} value={rec.id}>
                {idx === 0 ? '[最新] ' : ''}
                {formatShortTime(rec.created_at)} · {(rec.critique?.overall_verdict || rec.focus || '审读报告').slice(0, 18)}
              </option>
            ))}
          </select>
        </div>
      )}

      {critique && (
        <>
          <div className="critique-card">
            <strong style={{ fontSize: 12, color: 'var(--accent)' }}>总评</strong>
            <div>{critique.overall_verdict}</div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 4 }}>
              <span className="pill">开场钩子：{critique.opening_hook?.score || '-'}</span>
              <span className="pill">章末钩子：{critique.pacing_and_ending_hook?.score || '-'}</span>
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
                            if (ok !== false) onMarkAppliedFix(i);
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
                      onChange={(e) => onToggleIssue(i, e.target.checked)}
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
                      onChange={(e) => onToggleTopFix(i, e.target.checked)}
                    />
                    <span>{x}</span>
                  </label>
                ))}
              </div>
              <div style={{ display: 'flex', gap: 6, marginTop: 6, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="btn btn-xs btn-primary"
                  disabled={draftStreaming || !compiledFixes}
                  onClick={() => onTriggerRevise(compiledFixes)}
                >
                  ✦ 一键按选中意见改稿
                </button>
                <button
                  type="button"
                  className="btn btn-xs"
                  disabled={!compiledFixes}
                  onClick={() => onSendFixesToDraft(compiledFixes)}
                >
                  带入改稿栏微调
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </>
  );
}
