import { BrainstormPrefill, TrendTopic } from '../api';
import { ExpandSeed } from './DerivePanel';

export const SOURCE_LABEL: Record<string, string> = {
  curated: '内置精选',
  live_rss: '联网风向',
  agent: 'Agent 投喂',
  user: '我的灵感',
};

export const MAX_VISIBLE_TAGS = 4;

export function splitTags(raw: string): string[] {
  return (raw || '')
    .replace(/，/g, ',')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
}

export function parseCardFormula(item: {
  golden_finger?: string;
  genre?: string;
  title?: string;
  category?: string;
}): { gf: string; genre: string } {
  const gfIn = (item.golden_finger || '').trim();
  const genreIn = (item.genre || '').trim();
  if (gfIn && genreIn) return { gf: gfIn, genre: genreIn };
  const raw = (item.title || '').trim();
  const parts = raw.split(/\s*[+＋×]\s*/);
  if (parts.length >= 2 && parts[0].trim() && parts[1].trim()) {
    return {
      gf: gfIn || parts[0].trim(),
      genre: genreIn || parts.slice(1).join(' · ').trim(),
    };
  }
  return { gf: gfIn, genre: genreIn || (item.category || '').trim() };
}

export function buildBrainstormPrefill(params: {
  title: string;
  gf: string;
  genre: string;
  category: string;
  platform: string;
  sampleIdea: string;
}): BrainstormPrefill {
  const sample = (params.sampleIdea || '').trim();
  const gf = (params.gf || '').trim();
  const gn = (params.genre || params.category || '').trim();
  const hasGfInSample = Boolean(gf && sample.includes(gf.slice(0, Math.min(6, gf.length))));
  let idea = sample || params.title;
  if (gf && !hasGfInSample) {
    idea = sample
      ? `金手指：${gf}｜题材：${gn || params.category || '综合'}。${sample}`
      : `金手指：${gf}｜题材：${gn || params.category || '综合'}（${params.title}）`;
  }
  const genreLabel = [params.platform || '综合', gn || params.title].filter(Boolean).join(' · ');
  return { idea, genre: genreLabel };
}

interface TrendCardProps {
  topic: TrendTopic;
  isSelected: boolean;
  isFresh: boolean;
  expandLoading: boolean;
  onTogglePin: (topic: TrendTopic) => void;
  onToggleSelect: (id: string) => void;
  onExpand: (seed: ExpandSeed) => void;
  onLaunchBrainstorm: (prefill: BrainstormPrefill) => void;
  onDelete: (topic: TrendTopic) => void;
}

export function TrendCard({
  topic: t,
  isSelected,
  isFresh,
  expandLoading,
  onTogglePin,
  onToggleSelect,
  onExpand,
  onLaunchBrainstorm,
  onDelete,
}: TrendCardProps) {
  const tagList = splitTags(t.tags);
  const { gf, genre } = parseCardFormula(t);

  return (
    <article
      className={`trend-card${isSelected ? ' selected' : ''}${isFresh ? ' fresh' : ''}`}
      data-testid={`trend-card-${t.id}`}
    >
      <div className="item-card-head">
        <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', alignItems: 'center' }}>
          {isFresh && <span className="pill pill-fresh">✨ 刚刷新</span>}
          <span className="pill pill-accent">{t.platform}</span>
          <span className="pill">{SOURCE_LABEL[t.source] || t.source}</span>
          {t.category && <span className="pill">{t.category}</span>}
        </div>
        <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
          <span className="mono" style={{ fontSize: 12, color: 'var(--accent)', fontWeight: 600 }}>
            🔥 {t.heat_score}
          </span>
          <button
            type="button"
            className="btn btn-xs btn-ghost"
            onClick={() => onTogglePin(t)}
            title={t.pinned ? '取消置顶' : '置顶'}
          >
            {t.pinned ? '★' : '☆'}
          </button>
        </div>
      </div>

      {gf ? (
        <div className="gf-formula">
          <div className="gf-row">
            <span className="gf-tag gf-tag-cheat">⚡ 金手指</span>
            <strong className="gf-value">{gf}</strong>
          </div>
          {genre && (
            <div className="gf-row">
              <span className="gf-tag gf-tag-genre">📖 题材</span>
              <strong className="gf-value gf-value-genre">{genre}</strong>
            </div>
          )}
        </div>
      ) : (
        <h3 className="trend-card-title">{t.title}</h3>
      )}

      {tagList.length > 0 && (
        <div className="chip-group">
          {tagList.slice(0, MAX_VISIBLE_TAGS).map((tag) => (
            <button
              key={tag}
              type="button"
              className="pill pill-clickable"
              title={`点击看「#${tag}」的更多组合与衍生玩法`}
              disabled={expandLoading}
              onClick={() =>
                onExpand({
                  label: `#${tag}`,
                  keyword: tag,
                  trendId: t.id,
                  platform: t.platform,
                })
              }
            >
              #{tag}
            </button>
          ))}
          {tagList.length > MAX_VISIBLE_TAGS && (
            <span className="pill muted">+{tagList.length - MAX_VISIBLE_TAGS}</span>
          )}
        </div>
      )}

      {t.sample_idea && (
        <div className="trend-sample">
          <strong>样板脑洞：</strong>
          {t.sample_idea}
        </div>
      )}

      {t.hook_formula && (
        <div className="trend-detail">
          <strong>卖点 / 钩子：</strong>
          {t.hook_formula}
        </div>
      )}

      {t.pitfalls && (
        <div className="trend-detail muted">
          <strong>避坑：</strong>
          {t.pitfalls}
        </div>
      )}

      <div className="trend-card-foot">
        {(t.published_at || t.source_url) && (
          <span className="muted" style={{ fontSize: 11, width: '100%' }}>
            {t.published_at || ''}
            {t.source_url && (
              <>
                {' · '}
                <a
                  href={t.source_url}
                  target="_blank"
                  rel="noreferrer"
                  style={{ color: 'var(--accent)' }}
                >
                  来源链接
                </a>
              </>
            )}
          </span>
        )}
        <div className="trend-card-actions">
          <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
            {gf && genre ? (
              <>
                <button
                  type="button"
                  className="btn btn-xs"
                  data-testid={`expand-gf-${t.id}`}
                  title="保留这个金手指，看看配其他小说题材的 3 种玩法"
                  disabled={expandLoading}
                  onClick={() =>
                    onExpand({
                      label: `⚡ ${gf} → 换题材`,
                      mode: 'keep_gf',
                      trendId: t.id,
                      goldenFinger: gf,
                      genre,
                      platform: t.platform,
                    })
                  }
                >
                  ⚡ 换题材
                </button>
                <button
                  type="button"
                  className="btn btn-xs"
                  data-testid={`expand-genre-${t.id}`}
                  title="保留这个小说题材，看看配其他金手指的 3 种玩法"
                  disabled={expandLoading}
                  onClick={() =>
                    onExpand({
                      label: `📖 ${genre} → 换金手指`,
                      mode: 'keep_genre',
                      trendId: t.id,
                      goldenFinger: gf,
                      genre,
                      platform: t.platform,
                    })
                  }
                >
                  📖 换金手指
                </button>
              </>
            ) : (
              <button
                type="button"
                className="btn btn-xs"
                data-testid={`expand-trend-${t.id}`}
                disabled={expandLoading}
                onClick={() =>
                  onExpand({
                    label: t.title,
                    mode: 'both',
                    trendId: t.id,
                    platform: t.platform,
                  })
                }
              >
                🌱 看衍生
              </button>
            )}
          </div>
          <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
            <button
              type="button"
              className={`btn btn-xs${isSelected ? ' btn-primary' : ''}`}
              onClick={() => onToggleSelect(t.id)}
            >
              {isSelected ? '已选 ✓' : '加入碰撞'}
            </button>
            <button
              type="button"
              className="btn btn-xs"
              onClick={() =>
                onLaunchBrainstorm(
                  buildBrainstormPrefill({
                    title: t.title,
                    gf,
                    genre,
                    category: t.category,
                    platform: t.platform,
                    sampleIdea: t.sample_idea,
                  }),
                )
              }
            >
              一键开书
            </button>
            {t.source !== 'curated' && (
              <button
                type="button"
                className="btn btn-xs btn-danger"
                onClick={() => onDelete(t)}
              >
                删
              </button>
            )}
          </div>
        </div>
      </div>
    </article>
  );
}
