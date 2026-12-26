import { useCallback, useEffect, useRef, useState } from 'react';
import {
  BrainstormPrefill,
  CallMetrics,
  LLMSettings,
  SEARCH_PROVIDER_LABEL,
  SearchSettings,
  StreamEvent,
  TrendDerivative,
  TrendPitch,
  TrendTopic,
  WebSearchSource,
  api,
} from '../api';
import { DerivePanel, ExpandSeed, LiveStreamState } from './DerivePanel';
import { MetricsBar } from './MetricsBar';
import { TrendCard, parseCardFormula } from './TrendCard';

interface TopicStudioViewProps {
  settings: LLMSettings | null;
  searchSettings: SearchSettings | null;
  onOpenSearchSettings: () => void;
  onLaunchBrainstorm: (prefill: BrainstormPrefill) => void;
  onUsageChanged?: () => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

const PLATFORM_FILTERS = ['全部', '番茄男频', '起点男频', '番茄女频', '综合'];
const SOURCE_FILTERS = [
  { key: 'all', label: '全部来源' },
  { key: 'curated', label: '内置精选' },
  { key: 'live_rss', label: '联网风向' },
  { key: 'agent', label: 'Agent 投喂' },
  { key: 'user', label: '我的灵感' },
];
const QUICK_TAGS = ['反套路', '高智商冷感', '极速打脸', '中式民俗', '硬核考据', '双强拉扯'];
const HOT_SEEDS = ['词条', '规则怪谈', '反套路修仙', '庇护所末世', '都市高武'];
const BATCH_SIZE = 6;

const INITIAL_STREAM: LiveStreamState = {
  phase: 'working',
  stageText: '',
  thinkChars: 0,
  thinkPreview: '',
  outputChars: 0,
};

function applyStreamEvent(
  ev: StreamEvent,
  setter: React.Dispatch<React.SetStateAction<LiveStreamState>>,
  deltaStageText: string,
) {
  if (ev.type === 'stage') {
    setter((s) => ({ ...s, phase: 'working', stageText: ev.message }));
  } else if (ev.type === 'thinking') {
    setter((s) => ({
      ...s,
      phase: 'thinking',
      thinkChars: s.thinkChars + ev.text.length,
      thinkPreview: (s.thinkPreview + ev.text).slice(-1400),
    }));
  } else if (ev.type === 'delta') {
    setter((s) => ({
      ...s,
      phase: 'working',
      stageText: deltaStageText,
      outputChars: s.outputChars + ev.text.length,
    }));
  }
}

export function TopicStudioView({
  settings,
  searchSettings,
  onOpenSearchSettings,
  onLaunchBrainstorm,
  onUsageChanged,
  onNotify,
}: TopicStudioViewProps) {
  const [trends, setTrends] = useState<TrendTopic[]>([]);
  const [loading, setLoading] = useState(true);
  const [platform, setPlatform] = useState('全部');
  const [source, setSource] = useState('all');
  const [search, setSearch] = useState('');
  const [freshIds, setFreshIds] = useState<string[]>([]);
  const [sortMode, setSortMode] = useState<'latest' | 'heat'>('latest');
  const [batchPage, setBatchPage] = useState(0);
  const [showAll, setShowAll] = useState(false);
  const [refreshRound, setRefreshRound] = useState(0);
  const [seenPitchTitles, setSeenPitchTitles] = useState<string[]>([]);
  const radarRef = useRef<HTMLElement | null>(null);

  // Live refresh state
  const [customQuery, setCustomQuery] = useState('');
  const [synthesize, setSynthesize] = useState(Boolean(settings?.has_api_key ?? true));
  const [refreshing, setRefreshing] = useState(false);
  const [refreshElapsed, setRefreshElapsed] = useState(0);
  const [refreshStream, setRefreshStream] = useState<LiveStreamState>(INITIAL_STREAM);
  const [refreshMetrics, setRefreshMetrics] = useState<CallMetrics | null>(null);
  const [refreshInfo, setRefreshInfo] = useState<{
    provider: string;
    note?: string;
    query?: string;
    count: number;
    savedCount: number;
    sources: WebSearchSource[];
  } | null>(null);
  const refreshAbortRef = useRef<AbortController | null>(null);

  // Derivative explorer state
  const [expandSeed, setExpandSeed] = useState<ExpandSeed | null>(null);
  const [expandDirection, setExpandDirection] = useState('');
  const [expandLoading, setExpandLoading] = useState(false);
  const [expandElapsed, setExpandElapsed] = useState(0);
  const [expandStream, setExpandStream] = useState<LiveStreamState>(INITIAL_STREAM);
  const [expandMetrics, setExpandMetrics] = useState<CallMetrics | null>(null);
  const [expandSources, setExpandSources] = useState<{
    provider: string;
    note?: string;
    sources: WebSearchSource[];
  } | null>(null);
  const [derivatives, setDerivatives] = useState<TrendDerivative[]>([]);
  const [seenDerivativeTitles, setSeenDerivativeTitles] = useState<string[]>([]);
  const [savedDerivativeTitles, setSavedDerivativeTitles] = useState<string[]>([]);
  const expandAbortRef = useRef<AbortController | null>(null);

  // Add custom note modal
  const [showAdd, setShowAdd] = useState(false);
  const [newPlatform, setNewPlatform] = useState('番茄男频');
  const [newCategory, setNewCategory] = useState('');
  const [newGoldenFinger, setNewGoldenFinger] = useState('');
  const [newGenre, setNewGenre] = useState('');
  const [newTags, setNewTags] = useState('');
  const [newHook, setNewHook] = useState('');
  const [newIdea, setNewIdea] = useState('');

  // Mashup workbench state
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [extraTags, setExtraTags] = useState<string[]>([]);
  const [customTag, setCustomTag] = useState('');
  const [mashupPlatform, setMashupPlatform] = useState('番茄男频');
  const [userIdea, setUserIdea] = useState('');
  const [mashupLoading, setMashupLoading] = useState(false);
  const [mashupElapsed, setMashupElapsed] = useState(0);
  const [mashupStream, setMashupStream] = useState<LiveStreamState>(INITIAL_STREAM);
  const [mashupMetrics, setMashupMetrics] = useState<CallMetrics | null>(null);
  const [useWebSearch, setUseWebSearch] = useState(true);
  const [mashupSources, setMashupSources] = useState<{
    provider: string;
    note?: string;
    sources: WebSearchSource[];
  } | null>(null);
  const [pitches, setPitches] = useState<TrendPitch[]>([]);
  const mashupAbortRef = useRef<AbortController | null>(null);

  const loadTrends = useCallback(async () => {
    setLoading(true);
    try {
      const list = await api.listTrends({
        platform: platform === '全部' ? '' : platform,
        source: source === 'all' ? '' : source,
        search: search.trim(),
      });
      setTrends(list);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '加载选题风向失败', true);
    } finally {
      setLoading(false);
    }
  }, [platform, source, search, onNotify]);

  useEffect(() => {
    void loadTrends();
  }, [loadTrends]);

  useEffect(() => {
    if (!refreshing) return;
    const t0 = Date.now();
    setRefreshElapsed(0);
    const id = window.setInterval(() => setRefreshElapsed(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [refreshing]);

  useEffect(() => {
    if (!mashupLoading) return;
    const t0 = Date.now();
    setMashupElapsed(0);
    const id = window.setInterval(() => setMashupElapsed(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [mashupLoading]);

  useEffect(() => {
    if (!expandLoading) return;
    const t0 = Date.now();
    setExpandElapsed(0);
    const id = window.setInterval(() => setExpandElapsed(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [expandLoading]);

  useEffect(() => {
    setBatchPage(0);
  }, [platform, source, search, sortMode]);

  useEffect(() => {
    setRefreshRound(0);
  }, [customQuery]);

  useEffect(() => {
    setSeenPitchTitles([]);
  }, [selectedIds, extraTags, userIdea, mashupPlatform]);

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      if (prev.includes(id)) return prev.filter((x) => x !== id);
      if (prev.length >= 3) {
        onNotify('最多同时选 3 个赛道进行碰撞', true);
        return prev;
      }
      return [...prev, id];
    });
  };

  const toggleExtraTag = (tag: string) => {
    setExtraTags((prev) =>
      prev.includes(tag) ? prev.filter((x) => x !== tag) : [...prev, tag],
    );
  };

  const addCustomTag = () => {
    const cleaned = customTag.trim();
    if (!cleaned) return;
    if (!extraTags.includes(cleaned)) {
      setExtraTags((prev) => [...prev, cleaned]);
    }
    setCustomTag('');
  };

  const handleRefreshLive = async (rotateNext = false, queryOverride?: string) => {
    const controller = new AbortController();
    refreshAbortRef.current = controller;
    setRefreshing(true);
    setRefreshMetrics(null);
    setRefreshStream({ ...INITIAL_STREAM, stageText: '正在准备联网检索…' });
    try {
      const targetPlatforms = platform === '全部' ? undefined : [platform];
      const excludeTitles = trends.map((t) => t.title).filter(Boolean);
      const batchIndex =
        queryOverride !== undefined ? 0 : rotateNext && refreshRound === 0 ? 1 : refreshRound;
      const trimmedQuery = (queryOverride ?? customQuery).trim();
      const res = await api.refreshTrends(
        {
          platforms: targetPlatforms,
          custom_query: trimmedQuery || undefined,
          synthesize,
          batch_index: batchIndex,
          exclude_titles: excludeTitles,
        },
        {
          signal: controller.signal,
          onEvent: (ev) => applyStreamEvent(ev, setRefreshStream, '正在整理风向卡 JSON…'),
        },
      );
      if (res.metrics) setRefreshMetrics(res.metrics);
      const savedIds = (res.saved || []).map((t) => t.id);
      setFreshIds(savedIds);
      setSortMode('latest');
      setBatchPage(0);
      setShowAll(false);
      setRefreshRound(batchIndex + 1);
      setRefreshInfo({
        provider: res.search_provider || searchSettings?.provider || 'bing_rss',
        note: res.search_note,
        query: trimmedQuery || undefined,
        count: res.fetched_count,
        savedCount: res.saved.length,
        sources: res.search_sources || [],
      });
      const hasOtherPlatform =
        Boolean(trimmedQuery) &&
        platform !== '全部' &&
        (res.saved || []).some((t) => t.platform !== platform);
      if (hasOtherPlatform) {
        setPlatform('全部');
      }
      if (source !== 'all' && source !== 'live_rss') {
        setSource('all');
      } else if (!hasOtherPlatform) {
        await loadTrends();
      }
      onUsageChanged?.();
      const label =
        SEARCH_PROVIDER_LABEL[res.search_provider || ''] || res.search_provider || '联网搜索';
      onNotify(`${label} 拉取 ${res.fetched_count} 条，更新 ${res.saved.length} 张风向卡`);
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        onNotify('已取消联网刷新');
      } else {
        onNotify(err instanceof Error ? err.message : '联网刷新失败', true);
      }
    } finally {
      setRefreshing(false);
      refreshAbortRef.current = null;
    }
  };

  const handleClearLiveCards = async () => {
    const count = trends.filter((t) => t.source === 'live_rss' && !t.pinned).length;
    if (
      !window.confirm(
        `确定清空 ${count} 张未置顶的联网风向卡吗？（内置精选、已置顶与我的灵感不受影响）`,
      )
    ) {
      return;
    }
    try {
      const res = await api.clearTrends('live_rss', true);
      setFreshIds([]);
      setSelectedIds((prev) =>
        prev.filter((id) => {
          const item = trends.find((t) => t.id === id);
          return !item || item.source !== 'live_rss' || Boolean(item.pinned);
        }),
      );
      await loadTrends();
      onNotify(`已清空 ${res.deleted} 张未置顶联网风向卡`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '清空失败', true);
    }
  };

  const handleExpand = async (
    seed: ExpandSeed,
    opts: { isNextBatch?: boolean; directionOverride?: string } = {},
  ) => {
    const isNextBatch = Boolean(opts.isNextBatch);
    const excludes = isNextBatch
      ? Array.from(
          new Set([...seenDerivativeTitles, ...derivatives.map((d) => d.title)].filter(Boolean)),
        )
      : [];
    const controller = new AbortController();
    expandAbortRef.current = controller;
    setExpandSeed(seed);
    if (!isNextBatch) {
      setSeenDerivativeTitles([]);
    }
    setExpandLoading(true);
    setExpandStream({ ...INITIAL_STREAM, stageText: '正在准备衍生推演…' });
    setExpandMetrics(null);
    setExpandSources(null);
    setDerivatives([]);
    if (typeof radarRef.current?.scrollIntoView === 'function') {
      radarRef.current.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    try {
      const res = await api.expandTrends(
        {
          trend_id: seed.trendId,
          expand_mode: seed.mode || 'both',
          seed_golden_finger: seed.goldenFinger,
          seed_genre: seed.genre,
          seed_keyword: seed.keyword,
          seed_title: seed.title,
          seed_hook: seed.hook,
          platform: seed.platform || (platform === '全部' ? '' : platform),
          direction: (opts.directionOverride ?? expandDirection).trim(),
          use_web_search: Boolean(searchSettings?.enabled ?? true),
          exclude_titles: excludes,
        },
        {
          signal: controller.signal,
          onEvent: (ev) => applyStreamEvent(ev, setExpandStream, '正在生成 3 组衍生玩法…'),
        },
      );
      const nextItems = res.derivatives || [];
      setDerivatives(nextItems);
      const newTitles = nextItems.map((d) => d.title).filter(Boolean);
      setSeenDerivativeTitles(
        isNextBatch ? Array.from(new Set([...excludes, ...newTitles])) : newTitles,
      );
      if (res.metrics) setExpandMetrics(res.metrics);
      if ((res.search_sources || []).length > 0 || res.search_note) {
        setExpandSources({
          provider: res.search_provider || '',
          note: res.search_note,
          sources: res.search_sources || [],
        });
      }
      onUsageChanged?.();
      onNotify(
        isNextBatch
          ? `已为「${seed.label}」换一批衍生（${nextItems.length} 个新玩法）`
          : `已展开「${seed.label}」的 ${nextItems.length} 个衍生玩法`,
      );
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        onNotify('已取消衍生推演');
      } else {
        onNotify(err instanceof Error ? err.message : '衍生探索失败', true);
      }
    } finally {
      setExpandLoading(false);
      expandAbortRef.current = null;
    }
  };

  const handleSaveDerivative = async (item: TrendDerivative, alsoSelect = false) => {
    const { gf, genre } = parseCardFormula(item);
    const composedTitle = item.title || (gf && genre ? `${gf} + ${genre}` : gf || genre);
    try {
      const created = await api.createTrend({
        platform: item.platform || '综合',
        category: item.category || '衍生玩法',
        title: composedTitle,
        golden_finger: gf,
        genre,
        tags: item.tags,
        hook_formula: `${item.twist_mechanic ? `【玩法】${item.twist_mechanic} ` : ''}${item.hook_formula}`.trim(),
        pitfalls: item.pitfalls,
        sample_idea: item.sample_idea,
        source: 'user',
        heat_score: 90,
      });
      setSavedDerivativeTitles((prev) =>
        prev.includes(item.title) ? prev : [...prev, item.title],
      );
      setFreshIds((prev) => [created.id, ...prev.filter((id) => id !== created.id)]);
      if (alsoSelect) {
        if (selectedIds.includes(created.id)) {
          onNotify(`《${item.title}》已在碰撞区中`);
        } else if (selectedIds.length < 3) {
          setSelectedIds((prev) => [...prev, created.id]);
          onNotify(`已存入选题池并加入碰撞：《${item.title}》`);
        } else {
          setUserIdea((prev) =>
            prev ? `${prev}\n${item.sample_idea || item.title}` : item.sample_idea || item.title,
          );
          onNotify('碰撞区已满 3 个，已将脑洞追加到右侧输入框');
        }
      } else {
        onNotify(`已将衍生玩法「${item.title}」存入选题池`);
      }
      await loadTrends();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存衍生玩法失败', true);
    }
  };

  const handleTogglePin = async (t: TrendTopic) => {
    try {
      await api.updateTrend(t.id, { pinned: t.pinned ? 0 : 1 });
      await loadTrends();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '操作失败', true);
    }
  };

  const handleDeleteTrend = async (t: TrendTopic) => {
    if (!window.confirm(`确定删除选题「${t.title}」吗？`)) return;
    try {
      await api.deleteTrend(t.id);
      setSelectedIds((prev) => prev.filter((x) => x !== t.id));
      await loadTrends();
      onNotify('已删除选题');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '删除失败', true);
    }
  };

  const handleCreateNote = async () => {
    const gf = newGoldenFinger.trim();
    const gn = newGenre.trim();
    if (!gf && !gn) {
      onNotify('请至少填写「金手指」或「小说题材」', true);
      return;
    }
    const composedTitle = gf && gn ? `${gf} + ${gn}` : gf || gn;
    try {
      const created = await api.createTrend({
        platform: newPlatform,
        category: newCategory.trim() || gn || '灵感笔记',
        title: composedTitle,
        golden_finger: gf,
        genre: gn,
        tags: newTags.trim(),
        hook_formula: newHook.trim(),
        sample_idea: newIdea.trim(),
        source: 'user',
        heat_score: 85,
      });
      setFreshIds([created.id]);
      setSortMode('latest');
      setShowAdd(false);
      setNewGoldenFinger('');
      setNewGenre('');
      setNewCategory('');
      setNewTags('');
      setNewHook('');
      setNewIdea('');
      if (source !== 'all' && source !== 'user') {
        setSource('all');
      } else {
        await loadTrends();
      }
      onNotify('已存入选题池');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败', true);
    }
  };

  const handleMashup = async (isNextBatch = false) => {
    if (selectedIds.length === 0 && extraTags.length === 0 && !userIdea.trim()) {
      onNotify('请先点选爆款赛道/标签，或输入一句脑洞', true);
      return;
    }
    const excludes = isNextBatch
      ? Array.from(new Set([...seenPitchTitles, ...pitches.map((p) => p.title)].filter(Boolean)))
      : [];
    const controller = new AbortController();
    mashupAbortRef.current = controller;
    setMashupLoading(true);
    setMashupStream({ ...INITIAL_STREAM, stageText: '正在准备碰撞方案…' });
    setMashupMetrics(null);
    setMashupSources(null);
    setPitches([]);
    try {
      const res = await api.mashupTrends(
        {
          platform: mashupPlatform,
          selected_ids: selectedIds,
          tags: extraTags,
          user_idea: userIdea.trim(),
          use_web_search: useWebSearch && Boolean(searchSettings?.enabled ?? true),
          exclude_titles: excludes,
        },
        {
          signal: controller.signal,
          onEvent: (ev) => applyStreamEvent(ev, setMashupStream, '正在生成 3 个新书方案…'),
        },
      );
      const nextPitches = res.pitches || [];
      setPitches(nextPitches);
      const newTitles = nextPitches.map((p) => p.title).filter(Boolean);
      setSeenPitchTitles(
        isNextBatch ? Array.from(new Set([...excludes, ...newTitles])) : newTitles,
      );
      if (res.metrics) setMashupMetrics(res.metrics);
      if ((res.search_sources || []).length > 0 || res.search_note) {
        setMashupSources({
          provider: res.search_provider || '',
          note: res.search_note,
          sources: res.search_sources || [],
        });
      }
      onUsageChanged?.();
      onNotify(
        isNextBatch
          ? `已换一批，新碰撞出 ${nextPitches.length} 个方案`
          : `已碰撞出 ${nextPitches.length} 个新书方案`,
      );
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        onNotify('已取消选题碰撞');
      } else {
        onNotify(err instanceof Error ? err.message : '选题碰撞失败', true);
      }
    } finally {
      setMashupLoading(false);
      mashupAbortRef.current = null;
    }
  };

  const handleSavePitch = async (pitch: TrendPitch) => {
    try {
      await api.createTrend({
        platform: pitch.target_platform || mashupPlatform,
        category: pitch.genre || '脑洞方案',
        title: pitch.title,
        golden_finger: pitch.golden_finger || '',
        genre: pitch.genre || '',
        tags: extraTags.join(','),
        hook_formula: `${pitch.one_line_hook} ${pitch.golden_three_chapters}`.trim(),
        pitfalls: pitch.differentiation,
        sample_idea: pitch.brainstorm_idea || pitch.one_line_hook,
        source: 'user',
        heat_score: 88,
      });
      await loadTrends();
      onNotify(`已将《${pitch.title}》存入选题池`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '存入失败', true);
    }
  };

  const unpinnedLiveCount = trends.filter((t) => t.source === 'live_rss' && !t.pinned).length;

  const displayedTrends =
    sortMode === 'heat'
      ? [...trends].sort(
          (a, b) =>
            b.pinned - a.pinned ||
            b.heat_score - a.heat_score ||
            b.updated_at.localeCompare(a.updated_at),
        )
      : freshIds.length > 0
        ? [
            ...freshIds
              .map((id) => trends.find((t) => t.id === id))
              .filter((t): t is TrendTopic => Boolean(t)),
            ...trends.filter((t) => !freshIds.includes(t.id)),
          ]
        : trends;

  const totalPages = Math.max(1, Math.ceil(displayedTrends.length / BATCH_SIZE));
  const safePage = batchPage % totalPages;
  const visibleTrends = showAll
    ? displayedTrends
    : displayedTrends.slice(safePage * BATCH_SIZE, (safePage + 1) * BATCH_SIZE);

  const handleNextBatch = () => {
    if (showAll) {
      setShowAll(false);
      setBatchPage(totalPages > 1 ? 1 : 0);
    } else {
      setBatchPage((prev) => (prev + 1) % totalPages);
    }
    if (typeof radarRef.current?.scrollIntoView === 'function') {
      radarRef.current.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };

  const selectedTopics = trends.filter((t) => selectedIds.includes(t.id));

  return (
    <main className="studio-container" data-testid="topic-studio">
      <div className="library-hero" style={{ marginBottom: 14 }}>
        <div>
          <h1>选题工作台</h1>
          <p>
            以「⚡ 金手指 + 📖 小说题材」拆解爆款 · 支持联网并发检索、双向衍生推演与 AI 碰撞开书
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <button
            type="button"
            className="model-pill"
            data-testid="search-engine-pill"
            onClick={onOpenSearchSettings}
            title="点击配置 MiniMax / DeepSeek / 博查 / Tavily 联网搜索工具"
          >
            <span
              className={`status-dot ${
                searchSettings?.enabled && searchSettings?.has_api_key ? 'ok' : 'warn'
              }`}
            />
            <span>
              🔍{' '}
              {SEARCH_PROVIDER_LABEL[searchSettings?.provider || 'minimax'] ||
                searchSettings?.provider ||
                'MiniMax WebSearch'}
            </span>
          </button>
          <button type="button" className="btn" onClick={() => setShowAdd(true)}>
            + 记一条灵感
          </button>
        </div>
      </div>

      <section className="studio-command-bar" aria-label="联网风向检索">
        <div className="studio-command-row">
          <input
            className="input"
            style={{ flex: 1, minWidth: 220 }}
            data-testid="refresh-query-input"
            placeholder="自定义联网关键词（如：词条 / 规则怪谈 / 历史种田 / 女频）…"
            value={customQuery}
            onChange={(e) => setCustomQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !refreshing) {
                void handleRefreshLive(false);
              }
            }}
            disabled={refreshing}
          />
          <label className="studio-check-label">
            <input
              type="checkbox"
              checked={synthesize}
              onChange={(e) => setSynthesize(e.target.checked)}
              disabled={refreshing}
            />
            AI 提炼卖点卡
          </label>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void handleRefreshLive(false)}
            disabled={refreshing}
          >
            {refreshing ? '刷新中…' : '↻ 联网刷新风向'}
          </button>
        </div>
        <div className="quick-seed-row">
          <span className="muted" style={{ fontSize: 12 }}>
            热门种子：
          </span>
          {HOT_SEEDS.map((seed) => (
            <button
              key={seed}
              type="button"
              className={`chip${customQuery.trim() === seed ? ' active' : ''}`}
              style={{ padding: '2px 9px', fontSize: 11 }}
              disabled={refreshing}
              onClick={() => {
                setCustomQuery(seed);
                void handleRefreshLive(false, seed);
              }}
            >
              {seed}
            </button>
          ))}
        </div>
      </section>

      {(refreshing || refreshMetrics || refreshInfo) && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 14 }}>
          <MetricsBar
            streaming={refreshing}
            phase={refreshStream.phase}
            stageText={refreshStream.stageText}
            elapsedMs={refreshElapsed}
            thinkingChars={refreshStream.thinkChars}
            thinkingPreview={refreshStream.thinkPreview}
            outputChars={refreshStream.outputChars}
            metrics={refreshMetrics}
            compact
            onCancel={() => refreshAbortRef.current?.abort()}
          />
          {refreshInfo && (
            <div className="search-sources-box">
              <div
                style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}
              >
                <strong>
                  本次数据来源：{refreshInfo.query ? `关键词「${refreshInfo.query}」· ` : ''}
                  {SEARCH_PROVIDER_LABEL[refreshInfo.provider] || refreshInfo.provider}
                  （命中 {refreshInfo.count} 条，已将新增/更新的 {refreshInfo.savedCount} 张风向卡置顶展示）
                </strong>
                {refreshInfo.note && (
                  <span style={{ color: 'var(--warn)' }}>{refreshInfo.note}</span>
                )}
              </div>
              {refreshInfo.sources.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 12px' }}>
                  {refreshInfo.sources.slice(0, 5).map((s, i) => (
                    <a key={i} href={s.url} target="_blank" rel="noreferrer">
                      [{i + 1}] {s.title.slice(0, 32)}
                    </a>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      <div className="studio-filter-bar">
        <div className="chip-group">
          {PLATFORM_FILTERS.map((p) => (
            <button
              key={p}
              type="button"
              className={`chip${platform === p ? ' active' : ''}`}
              onClick={() => setPlatform(p)}
            >
              {p}
            </button>
          ))}
        </div>
        <div className="chip-group">
          {SOURCE_FILTERS.map((s) => (
            <button
              key={s.key}
              type="button"
              className={`chip${source === s.key ? ' active' : ''}`}
              onClick={() => setSource(s.key)}
            >
              {s.label}
            </button>
          ))}
        </div>
        <div
          style={{
            display: 'flex',
            gap: 8,
            marginLeft: 'auto',
            alignItems: 'center',
            flexWrap: 'wrap',
          }}
        >
          {unpinnedLiveCount > 0 && (
            <button
              type="button"
              className="btn btn-xs btn-danger"
              data-testid="clear-live-trends"
              onClick={() => void handleClearLiveCards()}
              title="清理未置顶的旧联网风向卡，保留内置精选、已置顶与我的灵感"
            >
              🧹 清空未置顶联网卡 ({unpinnedLiveCount})
            </button>
          )}
          <input
            className="input"
            style={{ width: 190 }}
            placeholder="搜金手指/题材/标签…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
      </div>

      <div className="studio-layout">
        <section ref={radarRef}>
          {expandSeed && (
            <DerivePanel
              seed={expandSeed}
              direction={expandDirection}
              loading={expandLoading}
              elapsedMs={expandElapsed}
              stream={expandStream}
              metrics={expandMetrics}
              sourcesInfo={expandSources}
              derivatives={derivatives}
              savedTitles={savedDerivativeTitles}
              onDirectionChange={setExpandDirection}
              onExpand={(s, o) => void handleExpand(s, o)}
              onCancel={() => expandAbortRef.current?.abort()}
              onClose={() => setExpandSeed(null)}
              onSaveDerivative={(item, alsoSelect) => void handleSaveDerivative(item, alsoSelect)}
              onLaunchBrainstorm={onLaunchBrainstorm}
            />
          )}

          <div className="section-head" style={{ marginBottom: 10, gap: 8, flexWrap: 'wrap' }}>
            <span>
              近期爆款题材雷达（共 {displayedTrends.length} 条
              {!showAll && totalPages > 1 ? ` · 第 ${safePage + 1}/${totalPages} 批` : ''}）
            </span>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <div className="chip-group">
                <button
                  type="button"
                  className={`chip${sortMode === 'latest' ? ' active' : ''}`}
                  style={{ padding: '2px 8px', fontSize: 11 }}
                  onClick={() => setSortMode('latest')}
                >
                  最新优先
                </button>
                <button
                  type="button"
                  className={`chip${sortMode === 'heat' ? ' active' : ''}`}
                  style={{ padding: '2px 8px', fontSize: 11 }}
                  onClick={() => setSortMode('heat')}
                >
                  热度优先
                </button>
              </div>
              {totalPages > 1 && (
                <button
                  type="button"
                  className="btn btn-xs"
                  data-testid="radar-next-batch-top"
                  onClick={handleNextBatch}
                >
                  🔀 换一批
                </button>
              )}
              {displayedTrends.length > BATCH_SIZE && (
                <button
                  type="button"
                  className="btn btn-xs btn-ghost"
                  onClick={() => setShowAll((prev) => !prev)}
                >
                  {showAll ? '分批浏览' : '展开全部'}
                </button>
              )}
            </div>
          </div>

          {loading ? (
            <div className="empty-state">加载风向库中…</div>
          ) : displayedTrends.length === 0 ? (
            <div className="empty-state">当前筛选下暂无选题，试试切换平台、联网刷新或记一条灵感。</div>
          ) : (
            <>
              <div className="trend-grid">
                {visibleTrends.map((t) => (
                  <TrendCard
                    key={t.id}
                    topic={t}
                    isSelected={selectedIds.includes(t.id)}
                    isFresh={freshIds.includes(t.id)}
                    expandLoading={expandLoading}
                    onTogglePin={(item) => void handleTogglePin(item)}
                    onToggleSelect={toggleSelect}
                    onExpand={(seed) => void handleExpand(seed)}
                    onLaunchBrainstorm={onLaunchBrainstorm}
                    onDelete={(item) => void handleDeleteTrend(item)}
                  />
                ))}
              </div>

              <div className="trend-batch-bar">
                <span className="muted" style={{ fontSize: 12 }}>
                  {showAll
                    ? `已展开全部 ${displayedTrends.length} 张赛道卡`
                    : `第 ${safePage + 1} / ${totalPages} 批（每批 ${BATCH_SIZE} 张，共 ${displayedTrends.length} 张）`}
                  {' · 没有满意的？'}
                </span>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  {totalPages > 1 && (
                    <button
                      type="button"
                      className="btn btn-sm"
                      data-testid="radar-next-batch"
                      onClick={handleNextBatch}
                    >
                      🔀 换一批
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    data-testid="radar-refresh-more"
                    onClick={() => void handleRefreshLive(true)}
                    disabled={refreshing}
                  >
                    {refreshing ? '联网拉取中…' : '↻ 联网换一批新题材'}
                  </button>
                </div>
              </div>
            </>
          )}
        </section>

        <aside className="studio-collider">
          <div className="item-card" style={{ padding: 16, gap: 12 }}>
            <div className="item-card-head">
              <strong style={{ fontSize: 15 }}>✦ AI 选题碰撞器</strong>
              <select
                className="select"
                style={{ width: 112, padding: '4px 8px', fontSize: 12 }}
                value={mashupPlatform}
                onChange={(e) => setMashupPlatform(e.target.value)}
              >
                <option value="番茄男频">番茄男频</option>
                <option value="起点男频">起点男频</option>
                <option value="番茄女频">番茄女频</option>
                <option value="综合">综合</option>
              </select>
            </div>

            <div className="field">
              <label>已选赛道 ({selectedIds.length}/3)</label>
              {selectedIds.length === 0 ? (
                <div className="muted" style={{ fontSize: 12 }}>
                  在左侧点「加入碰撞」，或直接选择下方标签/输入脑洞
                </div>
              ) : (
                <div className="chip-group">
                  {selectedTopics.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      className="chip active"
                      onClick={() => toggleSelect(t.id)}
                    >
                      {t.title.slice(0, 14)} ✕
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="field">
              <label>附加爆款元素</label>
              <div className="chip-group">
                {QUICK_TAGS.map((tag) => (
                  <button
                    key={tag}
                    type="button"
                    className={`chip${extraTags.includes(tag) ? ' active' : ''}`}
                    onClick={() => toggleExtraTag(tag)}
                  >
                    {tag}
                  </button>
                ))}
                {extraTags
                  .filter((tag) => !QUICK_TAGS.includes(tag))
                  .map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      className="chip active"
                      onClick={() => toggleExtraTag(tag)}
                    >
                      {tag} ✕
                    </button>
                  ))}
              </div>
              <div style={{ display: 'flex', gap: 6, marginTop: 4 }}>
                <input
                  className="input"
                  placeholder="自定义标签…"
                  value={customTag}
                  onChange={(e) => setCustomTag(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && addCustomTag()}
                />
                <button type="button" className="btn btn-sm" onClick={addCustomTag}>
                  加
                </button>
              </div>
            </div>

            <div className="field">
              <label htmlFor="mashup-idea">你的原始脑洞（可选）</label>
              <textarea
                id="mashup-idea"
                className="textarea"
                rows={3}
                placeholder="例如：主角是个修表匠，能听到死者最后三小时的谎言…"
                value={userIdea}
                onChange={(e) => setUserIdea(e.target.value)}
                disabled={mashupLoading}
              />
            </div>

            <label className="studio-check-label">
              <input
                type="checkbox"
                checked={useWebSearch && Boolean(searchSettings?.enabled ?? true)}
                onChange={(e) => setUseWebSearch(e.target.checked)}
                disabled={mashupLoading || !searchSettings?.enabled}
              />
              先用 {SEARCH_PROVIDER_LABEL[searchSettings?.provider || 'minimax'] || '联网搜索'}{' '}
              检索最新风向再碰撞
            </label>

            <button
              type="button"
              className="btn btn-primary"
              onClick={() => void handleMashup()}
              disabled={mashupLoading}
            >
              {mashupLoading ? '碰撞生成中…' : '✦ 碰撞 3 个爆款新书方案'}
            </button>

            <MetricsBar
              streaming={mashupLoading}
              phase={mashupStream.phase}
              stageText={mashupStream.stageText}
              elapsedMs={mashupElapsed}
              thinkingChars={mashupStream.thinkChars}
              thinkingPreview={mashupStream.thinkPreview}
              outputChars={mashupStream.outputChars}
              metrics={mashupMetrics}
              compact
              onCancel={() => mashupAbortRef.current?.abort()}
            />

            {mashupSources && (
              <div className="search-sources-box" data-testid="mashup-sources">
                <strong>
                  {mashupSources.sources.length > 0
                    ? `已参考 ${SEARCH_PROVIDER_LABEL[mashupSources.provider] || mashupSources.provider} 实时结果 (${mashupSources.sources.length} 条)`
                    : '未使用联网结果'}
                </strong>
                {mashupSources.note && (
                  <span style={{ color: 'var(--warn)' }}>{mashupSources.note}</span>
                )}
                {mashupSources.sources.slice(0, 4).map((s, i) => (
                  <a key={i} href={s.url} target="_blank" rel="noreferrer">
                    [{i + 1}] {s.title}
                  </a>
                ))}
              </div>
            )}

            {pitches.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 4 }}>
                {pitches.map((pitch, idx) => (
                  <div
                    key={`${pitch.title}-${idx}`}
                    className="pitch-card"
                    data-testid={`pitch-card-${idx}`}
                  >
                    <div className="item-card-head">
                      <strong style={{ fontFamily: 'var(--font-serif)', fontSize: 15 }}>
                        《{pitch.title}》
                      </strong>
                      <span className="pill pill-accent">{pitch.genre}</span>
                    </div>
                    {(pitch.golden_finger || pitch.genre) && (
                      <div className="pitch-formula">
                        {pitch.golden_finger && (
                          <div>
                            <strong style={{ color: 'var(--accent)' }}>⚡ 金手指：</strong>
                            {pitch.golden_finger}
                          </div>
                        )}
                        {pitch.genre && (
                          <div>
                            <strong style={{ color: 'var(--ok)' }}>📖 题材：</strong>
                            {pitch.genre}
                          </div>
                        )}
                      </div>
                    )}
                    <div style={{ fontSize: 12, lineHeight: 1.55 }}>
                      <strong>卖点：</strong>
                      {pitch.one_line_hook}
                    </div>
                    <div style={{ fontSize: 12, lineHeight: 1.55 }} className="muted">
                      <strong>黄金三章：</strong>
                      {pitch.golden_three_chapters}
                    </div>
                    {pitch.differentiation && (
                      <div style={{ fontSize: 12, color: 'var(--ok)' }}>
                        差异化：{pitch.differentiation}
                      </div>
                    )}
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'flex-end',
                        gap: 6,
                        marginTop: 4,
                      }}
                    >
                      <button
                        type="button"
                        className="btn btn-xs"
                        onClick={() => void handleSavePitch(pitch)}
                      >
                        存入选题池
                      </button>
                      <button
                        type="button"
                        className="btn btn-xs btn-primary"
                        onClick={() =>
                          onLaunchBrainstorm({
                            idea:
                              pitch.brainstorm_idea || `${pitch.title}：${pitch.one_line_hook}`,
                            genre: pitch.genre,
                            styleHint: pitch.style_hint,
                          })
                        }
                      >
                        ✦ 用此方案 AI 开新书
                      </button>
                    </div>
                  </div>
                ))}
                <div className="pitch-batch-bar">
                  <span className="muted" style={{ fontSize: 12 }}>
                    不满意这 {pitches.length} 个方案？
                  </span>
                  <button
                    type="button"
                    className="btn btn-sm"
                    data-testid="mashup-next-batch"
                    onClick={() => void handleMashup(true)}
                    disabled={mashupLoading}
                  >
                    {mashupLoading ? '重新碰撞中…' : '🔀 换一批方案'}
                  </button>
                </div>
              </div>
            )}
          </div>
        </aside>
      </div>

      {showAdd && (
        <div className="modal-backdrop" onClick={() => setShowAdd(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <h2>+ 记一条选题灵感（零模型调用）</h2>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => setShowAdd(false)}
              >
                ✕
              </button>
            </div>
            <div className="modal-body">
              <div className="form-grid-2">
                <div className="field">
                  <label>平台</label>
                  <select
                    className="select"
                    value={newPlatform}
                    onChange={(e) => setNewPlatform(e.target.value)}
                  >
                    <option value="番茄男频">番茄男频</option>
                    <option value="起点男频">起点男频</option>
                    <option value="番茄女频">番茄女频</option>
                    <option value="综合">综合</option>
                  </select>
                </div>
                <div className="field">
                  <label>赛道分类</label>
                  <input
                    className="input"
                    placeholder="如：规则怪谈 / 都市高武"
                    value={newCategory}
                    onChange={(e) => setNewCategory(e.target.value)}
                  />
                </div>
              </div>
              <div className="field">
                <label>⚡ 金手指 / 核心外挂</label>
                <input
                  className="input"
                  placeholder="例如：提取并合成万物词条 / 看见副本报错日志"
                  value={newGoldenFinger}
                  onChange={(e) => setNewGoldenFinger(e.target.value)}
                />
              </div>
              <div className="field">
                <label>📖 小说题材 / 世界观</label>
                <input
                  className="input"
                  placeholder="例如：都市高武 / 中式民俗规则怪谈 / 宗门修仙"
                  value={newGenre}
                  onChange={(e) => setNewGenre(e.target.value)}
                />
              </div>
              <div className="field">
                <label>标签（逗号分隔）</label>
                <input
                  className="input"
                  placeholder="反套路,高智商,悬疑"
                  value={newTags}
                  onChange={(e) => setNewTags(e.target.value)}
                />
              </div>
              <div className="field">
                <label>卖点 / 黄金三章钩子</label>
                <textarea
                  className="textarea"
                  rows={2}
                  value={newHook}
                  onChange={(e) => setNewHook(e.target.value)}
                />
              </div>
              <div className="field">
                <label>样板开书灵感</label>
                <textarea
                  className="textarea"
                  rows={2}
                  value={newIdea}
                  onChange={(e) => setNewIdea(e.target.value)}
                />
              </div>
            </div>
            <div className="modal-foot">
              <button type="button" className="btn btn-ghost" onClick={() => setShowAdd(false)}>
                取消
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void handleCreateNote()}
              >
                存入选题池
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  );
}
