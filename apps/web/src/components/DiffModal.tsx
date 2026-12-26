import { useMemo, useState } from 'react';
import {
  InlineSegment,
  applyDiffSelections,
  computeInlineDiff,
  computeParagraphDiff,
} from '../utils/textDiff';

function renderInlineSide(segments: InlineSegment[], side: 'before' | 'after') {
  return segments.map((seg, idx) => {
    if (seg.type === 'equal') return <span key={idx}>{seg.text}</span>;
    if (side === 'before' && seg.type === 'del') {
      return (
        <del key={idx} className="diff-inline-del">
          {seg.text}
        </del>
      );
    }
    if (side === 'after' && seg.type === 'ins') {
      return (
        <ins key={idx} className="diff-inline-ins">
          {seg.text}
        </ins>
      );
    }
    return null;
  });
}

interface DiffModalProps {
  mode: 'version' | 'revise';
  title: string;
  subtitle?: string;
  beforeText: string;
  afterText: string;
  beforeLabel?: string;
  afterLabel?: string;
  onClose: () => void;
  onApply: (finalText: string, action: 'selected' | 'all_after' | 'all_before') => void | Promise<void>;
}

export function DiffModal({
  mode,
  title,
  subtitle,
  beforeText,
  afterText,
  beforeLabel = '原稿',
  afterLabel = '新稿',
  onClose,
  onApply,
}: DiffModalProps) {
  const diff = useMemo(() => computeParagraphDiff(beforeText, afterText), [beforeText, afterText]);
  const [keepAfterMap, setKeepAfterMap] = useState<Record<number, boolean>>(() =>
    Object.fromEntries(diff.hunks.filter((h) => h.type !== 'equal').map((h) => [h.id, true])),
  );
  const [onlyChanges, setOnlyChanges] = useState(false);
  const [showInlineDiff, setShowInlineDiff] = useState(true);

  const visibleHunks = onlyChanges ? diff.hunks.filter((h) => h.type !== 'equal') : diff.hunks;
  const deltaStr = diff.deltaWords >= 0 ? `+${diff.deltaWords}` : `${diff.deltaWords}`;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card wide diff-modal" data-testid="diff-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div>
            <h2>{title}</h2>
            {subtitle && <div className="muted" style={{ fontSize: 12 }}>{subtitle}</div>}
          </div>
          <button type="button" className="btn btn-sm btn-ghost" onClick={onClose}>
            ✕
          </button>
        </div>

        <div className="diff-modal-toolbar">
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
            <span className="pill">{diff.changedHunks} 处段落差异</span>
            <span className="pill mono">
              {beforeLabel} {diff.beforeWords} 字 → {afterLabel} {diff.afterWords} 字 ({deltaStr})
            </span>
          </div>
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
            <label style={{ fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={showInlineDiff}
                onChange={(e) => setShowInlineDiff(e.target.checked)}
              />
              高亮字词差异
            </label>
            <label style={{ fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={onlyChanges}
                onChange={(e) => setOnlyChanges(e.target.checked)}
              />
              只看差异段落
            </label>
          </div>
        </div>

        <div className="modal-body diff-modal-list">
          {diff.changedHunks === 0 ? (
            <p className="muted" style={{ textAlign: 'center', margin: '24px 0' }}>
              两份文本段落内容完全一致。
            </p>
          ) : (
            visibleHunks.map((h) => {
              if (h.type === 'equal') {
                return (
                  <div key={h.id} className="diff-hunk diff-hunk-equal">
                    {h.beforeParas.length <= 2 ? (
                      h.beforeParas.map((p, idx) => <p key={idx}>{p}</p>)
                    ) : (
                      <div className="muted" style={{ fontSize: 12 }}>
                        …… {h.beforeParas.length} 个未改动段落 ……
                      </div>
                    )}
                  </div>
                );
              }

              const keepAfter = keepAfterMap[h.id] ?? true;
              return (
                <div
                  key={h.id}
                  className={`diff-hunk diff-hunk-changed${keepAfter ? '' : ' keep-before'}`}
                  data-testid={`diff-hunk-${h.id}`}
                >
                  <div className="diff-hunk-head">
                    <span className="pill">
                      {h.type === 'replace' ? '改写' : h.type === 'insert' ? '新增' : '删除'}
                    </span>
                    {mode === 'revise' && (
                      <div style={{ display: 'inline-flex', gap: 4 }}>
                        <button
                          type="button"
                          className={`btn btn-xs${keepAfter ? ' btn-primary' : ''}`}
                          onClick={() => setKeepAfterMap((prev) => ({ ...prev, [h.id]: true }))}
                        >
                          采用{afterLabel}
                        </button>
                        <button
                          type="button"
                          className={`btn btn-xs${!keepAfter ? ' btn-primary' : ''}`}
                          onClick={() => setKeepAfterMap((prev) => ({ ...prev, [h.id]: false }))}
                        >
                          保留{beforeLabel}
                        </button>
                      </div>
                    )}
                  </div>
                  {h.beforeParas.length > 0 && (
                    <div className="diff-hunk-del">
                      {showInlineDiff && h.type === 'replace' ? (
                        h.beforeParas.length === h.afterParas.length ? (
                          h.beforeParas.map((p, idx) => (
                            <p key={idx}>− {renderInlineSide(computeInlineDiff(p, h.afterParas[idx]), 'before')}</p>
                          ))
                        ) : (
                          <p style={{ whiteSpace: 'pre-wrap' }}>
                            − {renderInlineSide(computeInlineDiff(h.beforeParas.join('\n'), h.afterParas.join('\n')), 'before')}
                          </p>
                        )
                      ) : (
                        h.beforeParas.map((p, idx) => <p key={idx}>− {p}</p>)
                      )}
                    </div>
                  )}
                  {h.afterParas.length > 0 && (
                    <div className="diff-hunk-add">
                      {showInlineDiff && h.type === 'replace' ? (
                        h.beforeParas.length === h.afterParas.length ? (
                          h.afterParas.map((p, idx) => (
                            <p key={idx}>+ {renderInlineSide(computeInlineDiff(h.beforeParas[idx], p), 'after')}</p>
                          ))
                        ) : (
                          <p style={{ whiteSpace: 'pre-wrap' }}>
                            + {renderInlineSide(computeInlineDiff(h.beforeParas.join('\n'), h.afterParas.join('\n')), 'after')}
                          </p>
                        )
                      ) : (
                        h.afterParas.map((p, idx) => <p key={idx}>+ {p}</p>)
                      )}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>

        <div className="modal-foot">
          {mode === 'version' ? (
            <>
              <button type="button" className="btn btn-ghost" onClick={onClose}>
                取消
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void onApply(afterText, 'all_after')}
              >
                确认恢复此版本
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => void onApply(beforeText, 'all_before')}
              >
                全部撤回{beforeLabel}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => void onApply(afterText, 'all_after')}
              >
                全部采用{afterLabel}
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void onApply(applyDiffSelections(diff.hunks, keepAfterMap), 'selected')}
              >
                按勾选应用
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
