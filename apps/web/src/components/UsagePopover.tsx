import { BookUsageSummary, formatDuration, formatShortTime, formatTokens, taskLabel } from '../api';

interface UsagePopoverProps {
  title?: string;
  usage: BookUsageSummary | null;
  loading: boolean;
  onRefresh: () => void;
  onClose: () => void;
}

export function UsagePopover({
  title = '本书模型用量与速度',
  usage,
  loading,
  onRefresh,
  onClose,
}: UsagePopoverProps) {
  return (
    <div className="popover-card usage-popover" data-testid="usage-popover">
      <div className="item-card-head" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 13 }}>{title}</strong>
        <div style={{ display: 'flex', gap: 4 }}>
          <button type="button" className="btn btn-xs" onClick={onRefresh} disabled={loading}>
            {loading ? '刷新中…' : '刷新'}
          </button>
          <button type="button" className="btn btn-xs btn-ghost" onClick={onClose}>
            ✕
          </button>
        </div>
      </div>

      {!usage ? (
        <p className="muted" style={{ fontSize: 12, margin: 0 }}>
          暂无用量数据
        </p>
      ) : (
        <>
          <div className="usage-stats-grid">
            <div className="stat-tile">
              <div className="stat-tile-label">调用次数</div>
              <div className="stat-tile-val">{usage.calls}</div>
            </div>
            <div className="stat-tile">
              <div className="stat-tile-label">总 Token</div>
              <div className="stat-tile-val">{formatTokens(usage.total_tokens)}</div>
            </div>
            <div className="stat-tile">
              <div className="stat-tile-label">平均速度</div>
              <div className="stat-tile-val">{usage.avg_tokens_per_sec.toFixed(1)} tok/s</div>
            </div>
            <div className="stat-tile">
              <div className="stat-tile-label">累计耗时</div>
              <div className="stat-tile-val">{formatDuration(usage.total_duration_ms)}</div>
            </div>
          </div>

          <div className="muted mono" style={{ fontSize: 11, marginBottom: 10 }}>
            输入 {formatTokens(usage.prompt_tokens)} · 输出 {formatTokens(usage.completion_tokens)}
            （含思考 {formatTokens(usage.reasoning_tokens)}）
          </div>

          {usage.recent.length === 0 ? (
            <p className="muted" style={{ fontSize: 12, margin: 0 }}>
              还没有内置模型调用记录（外部 Agent 写作不消耗此处用量）。
            </p>
          ) : (
            <div style={{ overflowX: 'auto' }}>
              <table className="usage-table">
                <thead>
                  <tr>
                    <th>任务</th>
                    <th>模型</th>
                    <th>速度</th>
                    <th>首字</th>
                    <th>入/出(思)</th>
                    <th>耗时</th>
                    <th>时间</th>
                  </tr>
                </thead>
                <tbody>
                  {usage.recent.map((row) => (
                    <tr key={row.id}>
                      <td>{taskLabel(row.task)}</td>
                      <td>{row.model}</td>
                      <td>{(row.tokens_per_sec || 0).toFixed(1)} tok/s</td>
                      <td>{row.ttft_ms ? `${(row.ttft_ms / 1000).toFixed(1)}s` : '-'}</td>
                      <td>
                        {formatTokens(row.prompt_tokens)}/{formatTokens(row.completion_tokens)}
                        {row.reasoning_tokens > 0 ? `(${formatTokens(row.reasoning_tokens)})` : ''}
                      </td>
                      <td>{formatDuration(row.duration_ms)}</td>
                      <td className="muted">{formatShortTime(row.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
