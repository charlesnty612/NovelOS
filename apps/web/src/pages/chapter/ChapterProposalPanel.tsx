import { useCallback, useEffect, useState } from 'react';
import { proposalApi } from '../../api/endpoints';
import type { ProposalResponse } from '../../api/types.generated';

/**
 * A4（2026-11-25）提案制修订：列出 pending 提案 → 应用（三向合并）/ 驳回。
 *
 * 为什么默认走 three_way：strict 在作者手改过稿后必 409；three_way 段落级合并、
 * 冲突段保留作者当前稿 ⇒ 日常路径不会因一次手改就卡死。应用是**新建 draft version+1**，
 * 旧版本永不覆盖。
 */
export interface ChapterProposalPanelProps {
  projectId: string;
  chapterId: string;
  /** 应用成功后通知父级刷新章节与草稿列表（版本号已变）。 */
  onApplied?: () => void;
}

function _excerpt(text: string, max = 120): string {
  const flat = text.replace(/\s+/g, ' ').trim();
  return flat.length > max ? `${flat.slice(0, max)}…` : flat;
}

export function ChapterProposalPanel({
  projectId,
  chapterId,
  onApplied,
}: ChapterProposalPanelProps) {
  const [rows, setRows] = useState<ProposalResponse[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      setRows(await proposalApi.list(projectId, chapterId, 'pending'));
    } catch (e) {
      // F14（2026-11-28）：加载失败不能静默成「无提案」空态——否则用户看不出是失败。
      setRows([]);
      setError(`加载提案失败：${(e as Error).message}`);
    } finally {
      setLoaded(true);
    }
  }, [projectId, chapterId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function apply(proposalId: string) {
    setBusy(proposalId);
    setError('');
    setMessage('');
    try {
      const result = await proposalApi.apply(projectId, chapterId, proposalId, 'three_way');
      setMessage(`已应用提案，新建草稿 v${result.draft_version}（旧版本保留）。`);
      await load();
      onApplied?.();
    } catch (e) {
      setError(`应用失败：${(e as Error).message}`);
    } finally {
      setBusy('');
    }
  }

  async function reject(proposalId: string) {
    setBusy(proposalId);
    setError('');
    setMessage('');
    try {
      await proposalApi.reject(projectId, chapterId, proposalId);
      setMessage('已驳回该提案。');
      await load();
    } catch (e) {
      setError(`驳回失败：${(e as Error).message}`);
    } finally {
      setBusy('');
    }
  }

  // F14（2026-11-28）：列表清空但仍有成功/失败提示时不得整体消失（否则提示被吞）。
  if (!loaded || (rows.length === 0 && !message && !error)) return null;

  return (
    <div className="chapter-proposal-panel" data-testid="chapter-proposal-panel">
      {rows.length > 0 ? (
        <div className="small">
          <strong>待处理修改提案（{rows.length}）</strong>
        </div>
      ) : null}
      {rows.map((row) => (
        <div key={row.proposal_id} className="chapter-proposal-row" data-testid="proposal-row">
          <div className="muted small">
            来源：{row.source} · 基线 v{row.base_draft_version}
            {row.rationale ? ` · ${row.rationale}` : ''}
          </div>
          <div className="small">{_excerpt(row.proposed_content)}</div>
          <div className="row" style={{ gap: 8 }}>
            <button
              type="button"
              className="btn"
              disabled={busy === row.proposal_id}
              onClick={() => void apply(row.proposal_id)}
            >
              应用（三向合并）
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              disabled={busy === row.proposal_id}
              onClick={() => void reject(row.proposal_id)}
            >
              驳回
            </button>
          </div>
        </div>
      ))}
      {message ? (
        <div className="small" data-testid="proposal-message">
          {message}
        </div>
      ) : null}
      {error ? (
        <div className="alert small" data-testid="proposal-error">
          {error}
        </div>
      ) : null}
    </div>
  );
}
