import { useEffect, useRef, useState } from 'react';
import {
  Book,
  BookUsageSummary,
  BrainstormPrefill,
  CallMetrics,
  LLMProfile,
  LLMSettings,
  SearchSettings,
  api,
  formatShortTime,
  formatTokens,
} from '../api';
import { ImportBookModal } from './ImportBookModal';
import { MetricsBar } from './MetricsBar';
import { ModelQuickMenu } from './ModelQuickMenu';
import { SettingsTab } from './SettingsModal';
import { TopicStudioView } from './TopicStudioView';
import { UsagePopover } from './UsagePopover';
import { WritingStatsModal } from './WritingStatsModal';

interface LibraryViewProps {
  books: Book[];
  loading: boolean;
  settings: LLMSettings | null;
  profiles: LLMProfile[];
  searchSettings: SearchSettings | null;
  globalUsage: BookUsageSummary | null;
  globalUsageLoading: boolean;
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
  onOpenSettings: (tab?: SettingsTab) => void;
  onProfileSwitched: (active: LLMProfile) => Promise<void>;
  onProfilesUpdated: (profiles: LLMProfile[]) => void;
  onRefreshGlobalUsage: () => void;
  onGlobalUsageChanged: () => void;
  onOpenBook: (bookId: string) => void;
  onBooksChanged: () => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

export function LibraryView({
  books,
  loading,
  settings,
  profiles,
  searchSettings,
  globalUsage,
  globalUsageLoading,
  theme,
  onToggleTheme,
  onOpenSettings,
  onProfileSwitched,
  onProfilesUpdated,
  onRefreshGlobalUsage,
  onGlobalUsageChanged,
  onOpenBook,
  onBooksChanged,
  onNotify,
}: LibraryViewProps) {
  const [homeTab, setHomeTab] = useState<'library' | 'studio'>('library');
  const [showAiModal, setShowAiModal] = useState(false);
  const [showManualModal, setShowManualModal] = useState(false);
  const [showImportModal, setShowImportModal] = useState(false);
  const [showStatsModal, setShowStatsModal] = useState(false);
  const [showUsage, setShowUsage] = useState(false);

  const [idea, setIdea] = useState('');
  const [aiGenre, setAiGenre] = useState('');
  const [styleHint, setStyleHint] = useState('');
  const [chapterCount, setChapterCount] = useState(3);
  const [generating, setGenerating] = useState(false);
  const [elapsedMs, setElapsedMs] = useState(0);
  const [stageText, setStageText] = useState('');
  const [genPhase, setGenPhase] = useState<'thinking' | 'writing' | 'working'>('working');
  const [thinkChars, setThinkChars] = useState(0);
  const [thinkPreview, setThinkPreview] = useState('');
  const [outputChars, setOutputChars] = useState(0);
  const [lastMetrics, setLastMetrics] = useState<CallMetrics | null>(null);
  const brainstormAbortRef = useRef<AbortController | null>(null);

  const [title, setTitle] = useState('');
  const [genre, setGenre] = useState('');
  const [premise, setPremise] = useState('');
  const [pov, setPov] = useState('第三人称限知');
  const [targetWords, setTargetWords] = useState(2800);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (!generating) return;
    const t0 = Date.now();
    setElapsedMs(0);
    const id = window.setInterval(() => setElapsedMs(Date.now() - t0), 200);
    return () => window.clearInterval(id);
  }, [generating]);

  const handleLaunchBrainstorm = (prefill: BrainstormPrefill) => {
    setIdea(prefill.idea || '');
    setAiGenre(prefill.genre || '');
    setStyleHint(prefill.styleHint || '');
    setLastMetrics(null);
    setShowAiModal(true);
  };

  const handleBrainstorm = async () => {
    if (!idea.trim()) {
      onNotify('请先写一句开书灵感', true);
      return;
    }
    const controller = new AbortController();
    brainstormAbortRef.current = controller;
    setGenerating(true);
    setStageText('正在构思书本企划与初始细纲…');
    setGenPhase('working');
    setThinkChars(0);
    setThinkPreview('');
    setOutputChars(0);
    setLastMetrics(null);
    try {
      const res = await api.brainstormBook(
        {
          idea: idea.trim(),
          genre: aiGenre.trim(),
          style_hint: styleHint.trim(),
          chapter_count: chapterCount,
        },
        {
          signal: controller.signal,
          onEvent: (ev) => {
            if (ev.type === 'stage') {
              setStageText(ev.message);
              setGenPhase('working');
            } else if (ev.type === 'thinking') {
              setGenPhase('thinking');
              setThinkChars((c) => c + ev.text.length);
              setThinkPreview((p) => (p + ev.text).slice(-1400));
            } else if (ev.type === 'delta') {
              setGenPhase('working');
              setStageText('正在生成结构化书本与细纲…');
              setOutputChars((c) => c + ev.text.length);
            }
          },
        },
      );
      if (res.metrics) setLastMetrics(res.metrics);
      onGlobalUsageChanged();
      await onBooksChanged();
      setShowAiModal(false);
      setIdea('');
      onNotify(`已创建《${res.book.title}》`);
      onOpenBook(res.book.id);
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        onNotify('已取消 AI 开新书');
      } else {
        onNotify(err instanceof Error ? err.message : 'AI 开书失败', true);
      }
    } finally {
      setGenerating(false);
      brainstormAbortRef.current = null;
    }
  };

  const handleCreateManual = async () => {
    if (!title.trim()) {
      onNotify('请输入书名', true);
      return;
    }
    setCreating(true);
    try {
      const book = await api.createBook({
        title: title.trim(),
        genre: genre.trim(),
        premise: premise.trim(),
        pov: pov.trim() || '第三人称限知',
        target_chapter_words: targetWords,
      });
      await onBooksChanged();
      setShowManualModal(false);
      setTitle('');
      setGenre('');
      setPremise('');
      onOpenBook(book.id);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '创建失败', true);
    } finally {
      setCreating(false);
    }
  };

  const handleDelete = async (e: React.MouseEvent, book: Book) => {
    e.stopPropagation();
    if (!window.confirm(`确定删除《${book.title}》及其全部章节与设定吗？此操作不可撤销。`)) {
      return;
    }
    try {
      await api.deleteBook(book.id);
      await onBooksChanged();
      onNotify(`已删除《${book.title}》`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '删除失败', true);
    }
  };

  return (
    <div className="library-shell">
      <header className="topbar">
        <div className="topbar-left">
          <div className="brand">
            <span className="brand-mark">墨</span>
            <span>NovelOS</span>
          </div>
          <nav className="nav-tabs" aria-label="主导航">
            <button
              type="button"
              className={`nav-tab${homeTab === 'library' ? ' active' : ''}`}
              onClick={() => setHomeTab('library')}
            >
              我的书架
            </button>
            <button
              type="button"
              className={`nav-tab${homeTab === 'studio' ? ' active' : ''}`}
              onClick={() => setHomeTab('studio')}
            >
              🔥 选题工作台
            </button>
          </nav>
        </div>
        <div className="topbar-right">
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            data-testid="library-stats-btn"
            onClick={() => setShowStatsModal(true)}
            title="全站日更码字统计与数据库备份"
          >
            📊 统计/备份
          </button>
          <button type="button" className="btn btn-sm btn-ghost" onClick={onToggleTheme}>
            {theme === 'light' ? '深色' : '纸面'}
          </button>
          <div className="popover-anchor">
            <button
              type="button"
              className="usage-badge"
              data-testid="global-usage-badge"
              onClick={() => {
                const next = !showUsage;
                setShowUsage(next);
                if (next) onRefreshGlobalUsage();
              }}
              title="查看全站模型用量与速度统计"
            >
              ⚡ {formatTokens(globalUsage?.total_tokens ?? 0)} tok
              {globalUsage && globalUsage.avg_tokens_per_sec > 0
                ? ` · ${globalUsage.avg_tokens_per_sec.toFixed(1)} tok/s`
                : ''}
            </button>
            {showUsage && (
              <UsagePopover
                title="全站模型用量与速度"
                usage={globalUsage}
                loading={globalUsageLoading}
                onRefresh={onRefreshGlobalUsage}
                onClose={() => setShowUsage(false)}
              />
            )}
          </div>
          <ModelQuickMenu
            profiles={profiles}
            searchSettings={searchSettings}
            fallbackModel={settings?.model}
            fallbackHasKey={settings?.has_api_key}
            onSwitched={onProfileSwitched}
            onProfilesUpdated={onProfilesUpdated}
            onOpenSettings={onOpenSettings}
            onNotify={onNotify}
          />
        </div>
      </header>

      {homeTab === 'studio' ? (
        <TopicStudioView
          settings={settings}
          searchSettings={searchSettings}
          onOpenSearchSettings={() => onOpenSettings('search')}
          onLaunchBrainstorm={handleLaunchBrainstorm}
          onUsageChanged={onGlobalUsageChanged}
          onNotify={onNotify}
        />
      ) : (
        <main className="library-container">
          <div className="library-hero">
            <div>
              <h1>我的书架</h1>
              <p>
                网页沉浸写作（内置 {settings?.model || 'MiniMax-M4'}）· 外部 Agent 可直接通过 MCP / CLI 零内置 LLM 共写
              </p>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button type="button" className="btn" onClick={() => setHomeTab('studio')}>
                🔥 选题工作台
              </button>
              <button type="button" className="btn" onClick={() => setShowImportModal(true)}>
                📥 导入旧稿
              </button>
              <button type="button" className="btn" onClick={() => setShowManualModal(true)}>
                + 空白建书
              </button>
              <button type="button" className="btn btn-primary" onClick={() => setShowAiModal(true)}>
                ✦ 一句话 AI 开新书
              </button>
            </div>
          </div>

          {loading ? (
            <div className="empty-state">加载书架中…</div>
          ) : books.length === 0 ? (
            <div className="empty-state">
              <p style={{ fontSize: 15, margin: '0 0 12px', color: 'var(--ink)' }}>
                还没有作品。先去「选题工作台」看看近期爆款题材碰撞脑洞，或直接让 AI 帮你开新书。
              </p>
              <div style={{ display: 'flex', justifyContent: 'center', gap: 10, flexWrap: 'wrap' }}>
                <button type="button" className="btn" onClick={() => setHomeTab('studio')}>
                  🔥 逛选题工作台
                </button>
                <button type="button" className="btn" onClick={() => setShowImportModal(true)}>
                  📥 导入旧稿
                </button>
                <button type="button" className="btn" onClick={() => setShowManualModal(true)}>
                  空白建书
                </button>
                <button type="button" className="btn btn-primary" onClick={() => setShowAiModal(true)}>
                  一句话 AI 开新书
                </button>
              </div>
            </div>
          ) : (
            <div className="book-grid">
              {books.map((book) => (
                <article
                  key={book.id}
                  className="book-card"
                  onClick={() => onOpenBook(book.id)}
                  data-testid={`book-card-${book.id}`}
                >
                  <div className="book-card-head">
                    <h2 className="book-card-title">{book.title}</h2>
                    {book.genre && <span className="pill pill-accent">{book.genre}</span>}
                  </div>
                  <p className="book-card-premise">
                    {book.premise || '暂无简介，进入工作台编辑「书本圣经」。'}
                  </p>
                  <div className="book-card-foot">
                    <span>
                      {book.chapter_count ?? 0} 章 · {formatTokens(book.total_words ?? 0)} 字
                    </span>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <span>{formatShortTime(book.updated_at)}</span>
                      <button
                        type="button"
                        className="btn btn-xs btn-danger"
                        onClick={(e) => handleDelete(e, book)}
                        title="删除这本书"
                      >
                        删除
                      </button>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          )}
        </main>
      )}

      {showAiModal && (
        <div className="modal-backdrop" onClick={() => !generating && setShowAiModal(false)}>
          <div className="modal-card" data-testid="ai-book-modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <h2>✦ 一句话 AI 开新书</h2>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => setShowAiModal(false)}
                disabled={generating}
              >
                ✕
              </button>
            </div>
            <div className="modal-body">
              <div className="field">
                <label htmlFor="ai-idea">核心灵感（一句话或一段话）</label>
                <textarea
                  id="ai-idea"
                  className="textarea"
                  rows={3}
                  placeholder="例如：民国江城旧钟铺，子时能拨回死者三小时记忆，女法医带来的怀表刻着掌柜遗忘的妹妹名字。"
                  value={idea}
                  onChange={(e) => setIdea(e.target.value)}
                  disabled={generating}
                />
              </div>
              <div className="form-grid-2">
                <div className="field">
                  <label htmlFor="ai-genre">题材偏好（可选）</label>
                  <input
                    id="ai-genre"
                    className="input"
                    placeholder="如：悬疑奇诡 / 仙侠权谋"
                    value={aiGenre}
                    onChange={(e) => setAiGenre(e.target.value)}
                    disabled={generating}
                  />
                </div>
                <div className="field">
                  <label htmlFor="ai-chapters">初始细纲章数</label>
                  <input
                    id="ai-chapters"
                    type="number"
                    min={1}
                    max={8}
                    className="input mono"
                    value={chapterCount}
                    onChange={(e) => setChapterCount(Number(e.target.value))}
                    disabled={generating}
                  />
                </div>
              </div>
              <div className="field">
                <label htmlFor="ai-style">文风偏好（可选）</label>
                <input
                  id="ai-style"
                  className="input"
                  placeholder="默认：画面冷冽鲜活、节奏凌厉、零 AI 味"
                  value={styleHint}
                  onChange={(e) => setStyleHint(e.target.value)}
                  disabled={generating}
                />
              </div>
              <MetricsBar
                streaming={generating}
                phase={genPhase}
                stageText={stageText}
                elapsedMs={elapsedMs}
                thinkingChars={thinkChars}
                thinkingPreview={thinkPreview}
                outputChars={outputChars}
                metrics={lastMetrics}
                onCancel={() => brainstormAbortRef.current?.abort()}
              />
            </div>
            <div className="modal-foot">
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => setShowAiModal(false)}
                disabled={generating}
              >
                取消
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleBrainstorm}
                disabled={generating}
              >
                {generating ? '构思企划中…' : '生成书本与细纲'}
              </button>
            </div>
          </div>
        </div>
      )}

      {showManualModal && (
        <div className="modal-backdrop" onClick={() => !creating && setShowManualModal(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <h2>空白建书（零模型调用）</h2>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => setShowManualModal(false)}
                disabled={creating}
              >
                ✕
              </button>
            </div>
            <div className="modal-body">
              <div className="field">
                <label htmlFor="manual-title">书名</label>
                <input
                  id="manual-title"
                  className="input"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="给作品起个抓人的名字"
                />
              </div>
              <div className="form-grid-2">
                <div className="field">
                  <label htmlFor="manual-genre">题材</label>
                  <input
                    id="manual-genre"
                    className="input"
                    value={genre}
                    onChange={(e) => setGenre(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="manual-pov">默认视角</label>
                  <input
                    id="manual-pov"
                    className="input"
                    value={pov}
                    onChange={(e) => setPov(e.target.value)}
                  />
                </div>
              </div>
              <div className="field">
                <label htmlFor="manual-premise">核心卖点与主线冲突</label>
                <textarea
                  id="manual-premise"
                  className="textarea"
                  rows={3}
                  value={premise}
                  onChange={(e) => setPremise(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="manual-words">单章目标字数</label>
                <input
                  id="manual-words"
                  type="number"
                  min={500}
                  step={100}
                  className="input mono"
                  value={targetWords}
                  onChange={(e) => setTargetWords(Number(e.target.value))}
                />
              </div>
            </div>
            <div className="modal-foot">
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => setShowManualModal(false)}
                disabled={creating}
              >
                取消
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleCreateManual}
                disabled={creating}
              >
                {creating ? '创建中…' : '创建作品'}
              </button>
            </div>
          </div>
        </div>
      )}

      {showStatsModal && (
        <WritingStatsModal
          book={null}
          onClose={() => setShowStatsModal(false)}
          onNotify={onNotify}
        />
      )}

      {showImportModal && (
        <ImportBookModal
          onClose={() => setShowImportModal(false)}
          onImported={async (bookId, importedTitle, chapterCount) => {
            setShowImportModal(false);
            await onBooksChanged();
            onNotify(`已导入《${importedTitle}》（${chapterCount} 章）`);
            onOpenBook(bookId);
          }}
          onNotify={onNotify}
        />
      )}
    </div>
  );
}
