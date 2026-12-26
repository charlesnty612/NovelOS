import { useState } from 'react';
import { CallMetrics, formatDuration, formatTokens } from '../api';

export interface MetricsBarProps {
  streaming?: boolean;
  phase?: 'thinking' | 'writing' | 'working';
  stageText?: string;
  elapsedMs?: number;
  ttftMs?: number | null;
  thinkingChars?: number;
  thinkingPreview?: string;
  outputChars?: number;
  metrics?: CallMetrics | null;
  compact?: boolean;
  onCancel?: () => void;
}

export function MetricsBar({
  streaming = false,
  phase = 'working',
  stageText = '',
  elapsedMs = 0,
  ttftMs = null,
  thinkingChars = 0,
  thinkingPreview = '',
  outputChars = 0,
  metrics = null,
  compact = false,
  onCancel,
}: MetricsBarProps) {
  const [showThink, setShowThink] = useState(false);

  if (!streaming && !metrics) return null;

  if (streaming) {
    const elapsedSec = Math.max(elapsedMs / 1000, 0.1);
    const writeWindowSec =
      ttftMs !== null && elapsedMs > ttftMs ? Math.max((elapsedMs - ttftMs) / 1000, 0.1) : elapsedSec;
    const charsPerSec = outputChars > 0 ? (outputChars / writeWindowSec).toFixed(1) : '0.0';

    return (
      <div className={`metrics-bar live${compact ? ' compact' : ''}`} data-testid="metrics-bar-live">
        <div className="metrics-row">
          <span className="pulse-dot" />
          {phase === 'thinking' && (
            <>
              <span className="metrics-strong">{stageText || '深度思考中'}</span>
              <span>{(elapsedMs / 1000).toFixed(1)}s</span>
              <span>已思考 {thinkingChars} 字</span>
            </>
          )}
          {phase === 'writing' && (
            <>
              <span className="metrics-strong">撰写中 · {charsPerSec} 字/s</span>
              <span>已写 {outputChars} 字</span>
              {ttftMs !== null && <span>首字 {(ttftMs / 1000).toFixed(1)}s</span>}
              <span>{(elapsedMs / 1000).toFixed(1)}s</span>
            </>
          )}
          {phase === 'working' && (
            <>
              <span className="metrics-strong">{stageText || '模型处理中'}</span>
              <span>{(elapsedMs / 1000).toFixed(1)}s</span>
              {thinkingChars > 0 && <span>已思考 {thinkingChars} 字</span>}
              {outputChars > 0 && <span>已输出 {outputChars} 字</span>}
            </>
          )}
          {thinkingPreview && (
            <button
              type="button"
              className="btn btn-xs btn-ghost"
              onClick={() => setShowThink((v) => !v)}
            >
              {showThink ? '收起思考' : '看思考'}
            </button>
          )}
          {onCancel && (
            <button
              type="button"
              className="btn btn-xs btn-danger"
              style={{ marginLeft: 'auto' }}
              onClick={onCancel}
            >
              取消
            </button>
          )}
        </div>
        {showThink && thinkingPreview && (
          <div className="think-preview">{thinkingPreview.slice(-800)}</div>
        )}
      </div>
    );
  }

  if (!metrics) return null;
  const showGenTps =
    metrics.gen_tokens_per_sec > 0 &&
    Math.abs(metrics.gen_tokens_per_sec - metrics.tokens_per_sec) >= 0.5;

  return (
    <div className={`metrics-bar${compact ? ' compact' : ''}`} data-testid="metrics-bar-done">
      <div className="metrics-row">
        <span className="pill pill-accent">{metrics.model}</span>
        <span className="metrics-strong">{metrics.tokens_per_sec.toFixed(1)} tok/s</span>
        {showGenTps && <span>纯出字 {metrics.gen_tokens_per_sec.toFixed(1)} tok/s</span>}
        <span>首字 {(metrics.ttft_ms / 1000).toFixed(1)}s</span>
        <span>耗时 {formatDuration(metrics.duration_ms)}</span>
      </div>
      <div className="metrics-row muted">
        <span>输入 {formatTokens(metrics.prompt_tokens)}</span>
        <span>·</span>
        <span>
          输出 {formatTokens(metrics.completion_tokens)}
          {metrics.reasoning_tokens > 0 ? `(含思考 ${formatTokens(metrics.reasoning_tokens)})` : ''}
        </span>
        <span>·</span>
        <span>合计 {formatTokens(metrics.total_tokens)} tok</span>
      </div>
    </div>
  );
}
