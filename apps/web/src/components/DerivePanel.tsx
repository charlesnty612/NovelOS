import {
  BrainstormPrefill,
  CallMetrics,
  SEARCH_PROVIDER_LABEL,
  TrendDerivative,
  WebSearchSource,
} from '../api';
import { MetricsBar } from './MetricsBar';
import { MAX_VISIBLE_TAGS, buildBrainstormPrefill, parseCardFormula, splitTags } from './TrendCard';

export interface ExpandSeed {
  label: string;
  mode?: 'both' | 'keep_gf' | 'keep_genre';
  trendId?: string;
  goldenFinger?: string;
  genre?: string;
  keyword?: string;
  title?: string;
  hook?: string;
  platform?: string;
}

export interface LiveStreamState {
  phase: 'thinking' | 'writing' | 'working';
  stageText: string;
  thinkChars: number;
  thinkPreview: string;
  outputChars: number;
}

interface DerivePanelProps {
  seed: ExpandSeed;
  direction: string;
  loading: boolean;
  elapsedMs: number;
  stream: LiveStreamState;
  metrics: CallMetrics | null;
  sourcesInfo: {
    provider: string;
    note?: string;
    sources: WebSearchSource[];
  } | null;
  derivatives: TrendDerivative[];
  savedTitles: string[];
  onDirectionChange: (value: string) => void;
  onExpand: (seed: ExpandSeed, opts?: { isNextBatch?: boolean; directionOverride?: string }) => void;
  onCancel: () => void;
  onClose: () => void;
  onSaveDerivative: (item: TrendDerivative, alsoSelect?: boolean) => void;
  onLaunchBrainstorm: (prefill: BrainstormPrefill) => void;
}

export function DerivePanel({
  seed,
  direction,
  loading,
  elapsedMs,
  stream,
  metrics,
  sourcesInfo,
  derivatives,
  savedTitles,
  onDirectionChange,
  onExpand,
  onCancel,
  onClose,
  onSaveDerivative,
  onLaunchBrainstorm,
}: DerivePanelProps) {
  return (
    <div className="derive-panel" data-testid="derive-panel">
      <div className="item-card-head" style={{ flexWrap: 'wrap', gap: 8 }}>
        <strong style={{ fontSize: 15 }}>
          🌱 「{seed.label}」的衍生组合与玩法
        </strong>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
          {seed.goldenFinger && seed.genre && (
            <div className="chip-group">
              <button
                type="button"
                className={`chip${seed.mode === 'keep_gf' ? ' active' : ''}`}
                style={{ padding: '2px 8px', fontSize: 11 }}
                disabled={loading}
                onClick={() =>
                  onExpand({
                    ...seed,
                    mode: 'keep_gf',
                    label: `⚡ ${seed.goldenFinger} → 换题材`,
                  })
                }
              >
                ⚡ 锁定金手指换题材
              </button>
              <button
                type="button"
                className={`chip${seed.mode === 'keep_genre' ? ' active' : ''}`}
                style={{ padding: '2px 8px', fontSize: 11 }}
                disabled={loading}
                onClick={() =>
                  onExpand({
                    ...seed,
                    mode: 'keep_genre',
                    label: `📖 ${seed.genre} → 换金手指`,
                  })
                }
              >
                📖 锁定题材换金手指
              </button>
            </div>
          )}
          <button type="button" className="btn btn-xs btn-ghost" onClick={onClose}>
            ✕ 收起
          </button>
        </div>
      </div>

      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <input
          className="input"
          style={{ flex: 1, minWidth: 180 }}
          placeholder="补充衍生方向（可选，如：偏轻松 / 融合民俗 / 都市日常）…"
          value={direction}
          onChange={(e) => onDirectionChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !loading) {
              onExpand(seed, { isNextBatch: false });
            }
          }}
          disabled={loading}
        />
        <button
          type="button"
          className="btn btn-sm"
          data-testid="derive-next-batch"
          onClick={() => onExpand(seed, { isNextBatch: true })}
          disabled={loading}
        >
          {loading ? '推演中…' : '🔀 换一批衍生'}
        </button>
      </div>

      <MetricsBar
        streaming={loading}
        phase={stream.phase}
        stageText={stream.stageText}
        elapsedMs={elapsedMs}
        thinkingChars={stream.thinkChars}
        thinkingPreview={stream.thinkPreview}
        outputChars={stream.outputChars}
        metrics={metrics}
        compact
        onCancel={onCancel}
      />

      {sourcesInfo && (
        <div className="search-sources-box">
          <strong>
            {sourcesInfo.sources.length > 0
              ? `已参考 ${SEARCH_PROVIDER_LABEL[sourcesInfo.provider] || sourcesInfo.provider} 实时结果 (${sourcesInfo.sources.length} 条)`
              : '未使用联网结果'}
          </strong>
          {sourcesInfo.note && <span style={{ color: 'var(--warn)' }}>{sourcesInfo.note}</span>}
          {sourcesInfo.sources.length > 0 && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 12px' }}>
              {sourcesInfo.sources.slice(0, 4).map((s, i) => (
                <a key={i} href={s.url} target="_blank" rel="noreferrer">
                  [{i + 1}] {s.title.slice(0, 28)}
                </a>
              ))}
            </div>
          )}
        </div>
      )}

      {derivatives.length > 0 && (
        <div className="derive-grid">
          {derivatives.map((item, idx) => {
            const isSaved = savedTitles.includes(item.title);
            const dTags = splitTags(item.tags);
            const { gf: dGf, genre: dGenre } = parseCardFormula(item);
            return (
              <article
                key={`${item.title}-${idx}`}
                className="derive-card"
                data-testid={`derive-card-${idx}`}
              >
                <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', alignItems: 'center' }}>
                  <span className="pill pill-accent">{item.platform || '综合'}</span>
                  {item.category && <span className="pill">{item.category}</span>}
                </div>
                {dGf ? (
                  <div className="gf-formula">
                    <div className="gf-row">
                      <span className="gf-tag gf-tag-cheat">⚡ 金手指</span>
                      <strong className="gf-value">{dGf}</strong>
                    </div>
                    {dGenre && (
                      <div className="gf-row">
                        <span className="gf-tag gf-tag-genre">📖 题材</span>
                        <strong className="gf-value gf-value-genre">{dGenre}</strong>
                      </div>
                    )}
                  </div>
                ) : (
                  <h4
                    style={{
                      margin: 0,
                      fontFamily: 'var(--font-serif)',
                      fontSize: 15,
                      fontWeight: 700,
                    }}
                  >
                    {item.title}
                  </h4>
                )}
                {dTags.length > 0 && (
                  <div className="chip-group">
                    {dTags.slice(0, MAX_VISIBLE_TAGS).map((tag) => (
                      <button
                        key={tag}
                        type="button"
                        className="pill pill-clickable"
                        title={`点击继续看「#${tag}」的更多组合与衍生玩法`}
                        disabled={loading}
                        onClick={() =>
                          onExpand({
                            label: `#${tag}`,
                            keyword: tag,
                            platform: item.platform,
                          })
                        }
                      >
                        #{tag}
                      </button>
                    ))}
                    {dTags.length > MAX_VISIBLE_TAGS && (
                      <span className="pill muted">+{dTags.length - MAX_VISIBLE_TAGS}</span>
                    )}
                  </div>
                )}
                {item.sample_idea && (
                  <div className="trend-sample">
                    <strong>样板脑洞：</strong>
                    {item.sample_idea}
                  </div>
                )}
                {item.twist_mechanic && (
                  <div className="trend-detail">
                    <strong>玩法变体：</strong>
                    {item.twist_mechanic}
                  </div>
                )}
                {item.hook_formula && (
                  <div className="trend-detail">
                    <strong>卖点 / 钩子：</strong>
                    {item.hook_formula}
                  </div>
                )}
                {item.pitfalls && (
                  <div className="trend-detail muted">
                    <strong>避坑：</strong>
                    {item.pitfalls}
                  </div>
                )}
                <div
                  className="trend-card-actions"
                  style={{ marginTop: 'auto', paddingTop: 6, borderTop: '1px solid var(--border)' }}
                >
                  <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                    {dGf && (
                      <button
                        type="button"
                        className="btn btn-xs"
                        title="保留这个金手指，看看配其他题材的 3 种玩法"
                        disabled={loading}
                        onClick={() =>
                          onExpand({
                            label: `⚡ ${dGf} → 换题材`,
                            mode: 'keep_gf',
                            goldenFinger: dGf,
                            genre: dGenre,
                            title: item.title,
                            hook: `${item.twist_mechanic} ${item.hook_formula}`.trim(),
                            platform: item.platform,
                          })
                        }
                      >
                        ⚡ 换题材
                      </button>
                    )}
                    {dGenre && (
                      <button
                        type="button"
                        className="btn btn-xs"
                        title="保留这个题材，看看配其他金手指的 3 种玩法"
                        disabled={loading}
                        onClick={() =>
                          onExpand({
                            label: `📖 ${dGenre} → 换金手指`,
                            mode: 'keep_genre',
                            goldenFinger: dGf,
                            genre: dGenre,
                            title: item.title,
                            hook: `${item.twist_mechanic} ${item.hook_formula}`.trim(),
                            platform: item.platform,
                          })
                        }
                      >
                        📖 换金手指
                      </button>
                    )}
                  </div>
                  <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn btn-xs"
                      disabled={isSaved}
                      onClick={() => onSaveDerivative(item, false)}
                    >
                      {isSaved ? '已存入 ✓' : '+ 存入选题池'}
                    </button>
                    <button
                      type="button"
                      className="btn btn-xs"
                      onClick={() => onSaveDerivative(item, true)}
                    >
                      加入碰撞
                    </button>
                    <button
                      type="button"
                      className="btn btn-xs btn-primary"
                      onClick={() =>
                        onLaunchBrainstorm(
                          buildBrainstormPrefill({
                            title: item.title,
                            gf: dGf,
                            genre: dGenre,
                            category: item.category,
                            platform: item.platform,
                            sampleIdea: item.sample_idea,
                          }),
                        )
                      }
                    >
                      一键开书
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
