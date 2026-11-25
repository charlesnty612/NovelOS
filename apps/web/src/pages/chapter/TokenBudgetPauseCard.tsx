// token 预算超限恢复卡片（S4 · 2026-11-25 · 竞品对标 Wave 2）。
//
// 后端在 AI 节点完成后检查「单章累计 effective token」，超阈值时 run 进 PAUSED
// 并在 checkpoint 顶层写 `__pause_payload__`（pause_reason=token_budget_exceeded）。
// 本卡片替代 ApprovalCard 显示：已用/预算/分阶段明细 + 一键按建议额度或自定义额度续跑。
//
// 为什么不是「失败」：暂停**不丢进度**——已完成节点不重跑，resume 从下一节点继续。

import { useState } from 'react';

export function isTokenBudgetPause(pausePayload: Record<string, unknown> | undefined): boolean {
  return pausePayload?.['pause_reason'] === 'token_budget_exceeded';
}

export function TokenBudgetPauseCard({
  pausePayload,
  submitting,
  onResume,
}: {
  pausePayload: Record<string, unknown>;
  submitting: boolean;
  onResume: (override: number, reason: string | null) => Promise<void> | void;
}) {
  const used = Number(pausePayload['used_effective_tokens'] ?? 0);
  const budget = Number(pausePayload['budget_tokens'] ?? 0);
  const suggested = Number(
    pausePayload['suggested_new_budget'] ?? Math.max(used + 20000, budget * 2),
  );
  const breakdown = Array.isArray(pausePayload['breakdown'])
    ? (pausePayload['breakdown'] as Array<Record<string, unknown>>)
    : [];

  const [value, setValue] = useState<string>(String(suggested));
  const [reason, setReason] = useState('');
  const [err, setErr] = useState<string | null>(null);

  const submit = async () => {
    const parsed = Number(value);
    if (!Number.isFinite(parsed) || parsed <= used) {
      setErr(`新预算必须大于已用量 ${used.toLocaleString()}`);
      return;
    }
    setErr(null);
    await onResume(Math.floor(parsed), reason.trim() ? reason.trim() : null);
  };

  return (
    <div className="panel" data-testid="token-budget-pause-card">
      <div className="panel__title">本章 token 预算超限</div>
      <div className="panel__section">
        <p>
          本章累计消耗 <strong>{used.toLocaleString()}</strong> / 预算{' '}
          <strong>{budget.toLocaleString()}</strong>，工作流已暂停（
          <strong>进度不会丢失</strong>，续跑从下一节点继续）。
        </p>
        {breakdown.length > 0 ? (
          <div className="kv-list" data-testid="token-budget-breakdown">
            {breakdown.slice(0, 8).map((row, idx) => (
              <div className="kv-list__row" key={`${String(row['node_id'] ?? idx)}`}>
                <span className="kv-list__title">
                  {String(row['node_id'] ?? row['run_id'] ?? `节点 ${idx + 1}`)}
                </span>
                <span className="muted small">
                  有效 {Number(row['effective'] ?? 0).toLocaleString()} / 调用{' '}
                  {Number(row['calls'] ?? 0)}
                </span>
              </div>
            ))}
          </div>
        ) : null}
        <label className="field">
          <span className="field__label">新预算（tokens）</span>
          <input
            type="number"
            min={0}
            step={1000}
            value={value}
            data-testid="token-budget-input"
            onChange={(e) => setValue(e.target.value)}
          />
        </label>
        <label className="field">
          <span className="field__label">提额理由（可选，落审计）</span>
          <input
            type="text"
            value={reason}
            data-testid="token-budget-reason"
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
        {err ? (
          <div className="error small" role="alert">
            {err}
          </div>
        ) : null}
        <button
          type="button"
          className="btn btn--primary"
          disabled={submitting}
          data-testid="token-budget-resume"
          onClick={() => {
            void submit();
          }}
        >
          {submitting ? '续跑中…' : '提额并继续'}
        </button>
      </div>
    </div>
  );
}
