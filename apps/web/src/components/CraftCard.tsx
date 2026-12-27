import { CraftReport } from '../api';

interface CraftCardProps {
  craft: CraftReport | null;
  loading: boolean;
  onRefresh: () => void;
  onLocateQuote?: (quote: string) => void;
}

export function CraftCard({ craft, loading, onRefresh, onLocateQuote }: CraftCardProps) {
  return (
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
          disabled={loading}
          onClick={onRefresh}
        >
          {loading ? '检测中…' : '重检'}
        </button>
      </div>

      {craft && (
        <>
          <div className="craft-pills">
            <span className={`pill ${craft.length_status === 'ok' ? 'pill-ok' : 'pill-warn'}`}>
              篇幅 {Math.round(craft.length_ratio * 100)}%
            </span>
            <span className="pill">对白 {Math.round(craft.dialogue_ratio * 100)}%</span>
            <span className={`pill ${craft.short_narrative_ratio > 0.58 ? 'pill-warn' : ''}`}>
              短段 {Math.round(craft.short_narrative_ratio * 100)}%
            </span>
            {((craft.exclamation_per_1k ?? 0) >= 6.5 || (craft.double_exclamation_count ?? 0) >= 2) && (
              <span
                className={`pill ${
                  (craft.exclamation_per_1k ?? 0) >= 10 || (craft.double_exclamation_count ?? 0) >= 4
                    ? 'pill-danger'
                    : 'pill-warn'
                }`}
              >
                叹号 {craft.exclamation_count ?? 0}（{craft.exclamation_per_1k ?? 0}/千字）
              </span>
            )}
            <span className="pill">均段 {craft.avg_paragraph_chars} 字</span>
          </div>

          {((craft.markdown_hits?.length ?? 0) > 0 ||
            (craft.duplicate_phrase_hits?.length ?? 0) > 0 ||
            (craft.traditional_hits?.length ?? 0) > 0 ||
            (craft.tic_alerts?.length ?? 0) > 0 ||
            craft.cliche_hits.length > 0) && (
            <div className="craft-hits">
              {(craft.markdown_hits ?? []).map((hit, idx) => (
                <button
                  key={`md-${idx}`}
                  type="button"
                  className="craft-hit-chip danger"
                  title={`点击定位 Markdown 残留：${hit.snippet}`}
                  onClick={() => onLocateQuote?.(hit.snippet)}
                >
                  MD残留: {hit.text.slice(0, 14)}
                </button>
              ))}
              {(craft.duplicate_phrase_hits ?? []).map((hit, idx) => (
                <button
                  key={`dup-${idx}`}
                  type="button"
                  className="craft-hit-chip danger"
                  title={`点击定位重复短语：${hit.snippet}`}
                  onClick={() => onLocateQuote?.(hit.snippet)}
                >
                  重复短语: {hit.phrase.slice(0, 10)}
                </button>
              ))}
              {(craft.traditional_hits ?? []).map((hit, idx) => (
                <button
                  key={`trad-${idx}`}
                  type="button"
                  className="craft-hit-chip"
                  title={`点击定位繁体漏字：${hit.snippet}`}
                  onClick={() => onLocateQuote?.(hit.snippet)}
                >
                  繁体漏字: {hit.char} ×{hit.count}
                </button>
              ))}
              {(craft.tic_alerts ?? []).map((hit) => (
                <button
                  key={`tic-${hit.word}`}
                  type="button"
                  className="craft-hit-chip"
                  title={`点击定位高频口癖：${hit.snippet}`}
                  onClick={() => onLocateQuote?.(hit.snippet)}
                >
                  口癖: {hit.word} ×{hit.count}
                </button>
              ))}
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
  );
}
