import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Book,
  BookOverview,
  BookUsageSummary,
  CallMetrics,
  Chapter,
  HealthResponse,
  LLMProfile,
  LLMSettings,
  MemoryProposal,
  SearchSettings,
  api,
  formatTokens,
} from './api';
import { CopilotPane } from './components/CopilotPane';
import { EditorActionsHandle, EditorPane } from './components/EditorPane';
import { LeftSidebar } from './components/LeftSidebar';
import { LibraryView } from './components/LibraryView';
import { ModelQuickMenu } from './components/ModelQuickMenu';
import { SearchReplaceModal } from './components/SearchReplaceModal';
import { SettingsModal, SettingsTab } from './components/SettingsModal';
import { UsagePopover } from './components/UsagePopover';
import { WritingStatsModal } from './components/WritingStatsModal';

export function App() {
  const [theme, setTheme] = useState<'light' | 'dark'>(() => {
    try {
      return localStorage.getItem('novelos_theme') === 'dark' ? 'dark' : 'light';
    } catch {
      return 'light';
    }
  });
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [settings, setSettings] = useState<LLMSettings | null>(null);
  const [profiles, setProfiles] = useState<LLMProfile[]>([]);
  const [searchSettings, setSearchSettings] = useState<SearchSettings | null>(null);
  const [globalUsage, setGlobalUsage] = useState<BookUsageSummary | null>(null);
  const [globalUsageLoading, setGlobalUsageLoading] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [settingsTab, setSettingsTab] = useState<SettingsTab>('llm');

  const [books, setBooks] = useState<Book[]>([]);
  const [loadingBooks, setLoadingBooks] = useState(true);

  const [overview, setOverview] = useState<BookOverview | null>(null);
  const [activeChapter, setActiveChapter] = useState<Chapter | null>(null);
  const [copilotTab, setCopilotTab] = useState<'write' | 'critique' | 'memory'>('write');
  const [proposals, setProposals] = useState<MemoryProposal[]>([]);
  const [usage, setUsage] = useState<BookUsageSummary | null>(null);
  const [usageLoading, setUsageLoading] = useState(false);
  const [showUsage, setShowUsage] = useState(false);
  const [showExport, setShowExport] = useState(false);
  const [showSearchReplace, setShowSearchReplace] = useState(false);
  const [showStatsModal, setShowStatsModal] = useState(false);
  const [focusMode, setFocusMode] = useState(false);
  const [mobileDrawer, setMobileDrawer] = useState<'none' | 'left' | 'right'>('none');

  // Draft streaming state (owned here so EditorPane & CopilotPane stay in sync)
  const [draftStreaming, setDraftStreaming] = useState(false);
  const [draftStreamMode, setDraftStreamMode] = useState<'full' | 'continue' | 'revise'>('full');
  const [draftStreamText, setDraftStreamText] = useState('');
  const [draftPhase, setDraftPhase] = useState<'thinking' | 'writing'>('thinking');
  const [draftElapsedMs, setDraftElapsedMs] = useState(0);
  const [draftTtftMs, setDraftTtftMs] = useState<number | null>(null);
  const [draftThinkChars, setDraftThinkChars] = useState(0);
  const [draftThinkPreview, setDraftThinkPreview] = useState('');
  const [draftMetrics, setDraftMetrics] = useState<CallMetrics | null>(null);
  const [reviseDiff, setReviseDiff] = useState<{
    chapterId: string;
    before: string;
    after: string;
  } | null>(null);
  const draftAbortRef = useRef<AbortController | null>(null);

  const editorDirtyRef = useRef(false);
  const editorFlushRef = useRef<(() => Promise<void>) | null>(null);
  const editorActionsRef = useRef<EditorActionsHandle | null>(null);
  const [pendingLocateQuote, setPendingLocateQuote] = useState<string | null>(null);
  const [toast, setToast] = useState<{ msg: string; isError?: boolean } | null>(null);
  const toastTimerRef = useRef<number | null>(null);

  const notify = useCallback((msg: string, isError = false) => {
    setToast({ msg, isError });
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToast(null), 3200);
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      localStorage.setItem('novelos_theme', theme);
    } catch {
      // Ignore storage errors.
    }
  }, [theme]);

  const loadBooks = useCallback(async () => {
    try {
      const list = await api.listBooks();
      setBooks(list);
    } catch (err) {
      notify(err instanceof Error ? err.message : '加载书架失败', true);
    } finally {
      setLoadingBooks(false);
    }
  }, [notify]);

  const loadGlobalUsage = useCallback(async () => {
    setGlobalUsageLoading(true);
    try {
      const summary = await api.getGlobalUsage();
      setGlobalUsage(summary);
    } catch {
      // Non-fatal on initial mount.
    } finally {
      setGlobalUsageLoading(false);
    }
  }, []);

  const loadSettings = useCallback(async () => {
    try {
      const [h, s, profs, srch] = await Promise.all([
        api.health().catch(() => null),
        api.getSettings(),
        api.listProfiles().catch(() => [] as LLMProfile[]),
        api.getSearchSettings().catch(() => null),
      ]);
      if (h) setHealth(h);
      setSettings(s);
      setProfiles(profs);
      setSearchSettings(srch);
    } catch {
      // Non-fatal on initial mount.
    }
  }, []);

  const openSettingsModal = useCallback((tab: SettingsTab = 'llm') => {
    setSettingsTab(tab);
    setShowSettings(true);
  }, []);

  const handleProfilesChanged = useCallback(async (nextProfiles: LLMProfile[]) => {
    setProfiles(nextProfiles);
    try {
      const [s, srch] = await Promise.all([
        api.getSettings(),
        api.getSearchSettings().catch(() => null),
      ]);
      setSettings(s);
      if (srch) setSearchSettings(srch);
    } catch {
      // Ignore secondary refresh error.
    }
  }, []);

  const handleProfileSwitched = useCallback(
    async (_active: LLMProfile) => {
      try {
        const list = await api.listProfiles();
        await handleProfilesChanged(list);
      } catch {
        // Fallback to reloading settings.
        await loadSettings();
      }
    },
    [handleProfilesChanged, loadSettings],
  );

  useEffect(() => {
    void loadBooks();
    void loadSettings();
    void loadGlobalUsage();
  }, [loadBooks, loadSettings, loadGlobalUsage]);

  const loadUsage = useCallback(async (bookId: string) => {
    setUsageLoading(true);
    try {
      const summary = await api.getBookUsage(bookId);
      setUsage(summary);
    } catch {
      // Ignore transient errors.
    } finally {
      setUsageLoading(false);
    }
  }, []);

  const loadProposals = useCallback(async (chapterId: string) => {
    try {
      const list = await api.listProposals(chapterId);
      setProposals(list);
    } catch {
      setProposals([]);
    }
  }, []);

  const selectChapter = useCallback(
    async (chapterId: string) => {
      if (draftStreaming) {
        notify('正在流式起草中，请先停止生成再切换章节', true);
        return;
      }
      try {
        if (editorFlushRef.current) {
          await editorFlushRef.current();
        }
        const ch = await api.getChapter(chapterId);
        setActiveChapter(ch);
        setMobileDrawer('none');
        setDraftMetrics(null);
        setReviseDiff((prev) => (prev && prev.chapterId !== ch.id ? null : prev));
        try {
          localStorage.setItem(`novelos_last_chapter_${ch.book_id}`, ch.id);
        } catch {
          // Ignore storage errors.
        }
        await loadProposals(chapterId);
      } catch (err) {
        notify(err instanceof Error ? err.message : '读取章节失败', true);
      }
    },
    [draftStreaming, loadProposals, notify],
  );

  const openBook = useCallback(
    async (bookId: string) => {
      try {
        const data = await api.getBook(bookId);
        setOverview(data);
        setShowUsage(false);
        setShowExport(false);
        void loadUsage(bookId);
        if (data.chapters.length > 0) {
          let targetId = data.chapters[0].id;
          try {
            const savedId = localStorage.getItem(`novelos_last_chapter_${bookId}`);
            if (savedId && data.chapters.some((c) => c.id === savedId)) {
              targetId = savedId;
            }
          } catch {
            // Ignore storage errors.
          }
          await selectChapter(targetId);
        } else {
          setActiveChapter(null);
          setProposals([]);
        }
      } catch (err) {
        notify(err instanceof Error ? err.message : '打开书籍失败', true);
      }
    },
    [loadUsage, selectChapter, notify],
  );

  const refreshActiveBook = useCallback(
    async (alsoReloadChapter = false) => {
      if (!overview) return;
      try {
        const data = await api.getBook(overview.book.id);
        setOverview(data);
        void loadUsage(overview.book.id);
        if (activeChapter) {
          const stillExists = data.chapters.some((c) => c.id === activeChapter.id);
          if (!stillExists) {
            if (data.chapters.length > 0) {
              await selectChapter(data.chapters[0].id);
            } else {
              setActiveChapter(null);
              setProposals([]);
            }
          } else if (alsoReloadChapter && !editorDirtyRef.current && !draftStreaming) {
            const fresh = await api.getChapter(activeChapter.id);
            setActiveChapter(fresh);
            await loadProposals(activeChapter.id);
          }
        } else if (data.chapters.length > 0) {
          await selectChapter(data.chapters[0].id);
        }
      } catch {
        // Keep current view intact on quiet refresh error.
      }
    },
    [overview, activeChapter, draftStreaming, loadUsage, loadProposals, selectChapter],
  );

  // Quietly sync external Agent edits whenever user returns to the browser window.
  useEffect(() => {
    if (!overview) return;
    const onFocus = () => {
      if (!editorDirtyRef.current && !draftStreaming) {
        void refreshActiveBook(true);
      }
    };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [overview, draftStreaming, refreshActiveBook]);

  // Ctrl+Shift+F / Cmd+Shift+F shortcut for full-book Search & Replace.
  useEffect(() => {
    if (!overview) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'f') {
        e.preventDefault();
        setShowSearchReplace((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [overview]);

  const handleStartDraft = async (opts: {
    mode: 'full' | 'continue' | 'revise';
    instruction: string;
    targetWords: number;
  }) => {
    if (!activeChapter || !overview) return;
    const preReviseText = opts.mode === 'revise' ? activeChapter.content || '' : '';
    const controller = new AbortController();
    draftAbortRef.current = controller;
    setDraftStreaming(true);
    setDraftStreamMode(opts.mode);
    setDraftStreamText('');
    setDraftPhase('thinking');
    setDraftElapsedMs(0);
    setDraftTtftMs(null);
    setDraftThinkChars(0);
    setDraftThinkPreview('');
    setDraftMetrics(null);

    const t0 = Date.now();
    let gotFirstDelta = false;
    const ticker = window.setInterval(() => setDraftElapsedMs(Date.now() - t0), 150);

    try {
      await api.streamDraft(
        activeChapter.id,
        {
          mode: opts.mode,
          instruction: opts.instruction,
          target_words: opts.targetWords,
        },
        (ev) => {
          if (ev.type === 'thinking') {
            setDraftThinkChars((c) => c + ev.text.length);
            setDraftThinkPreview((prev) => (prev + ev.text).slice(-1400));
          } else if (ev.type === 'delta') {
            if (!gotFirstDelta) {
              gotFirstDelta = true;
              setDraftTtftMs(Date.now() - t0);
              setDraftPhase('writing');
            }
            setDraftStreamText((prev) => prev + ev.text);
          } else if (ev.type === 'done') {
            if (ev.chapter) setActiveChapter(ev.chapter);
            if (ev.metrics) setDraftMetrics(ev.metrics);
            if (opts.mode === 'revise' && ev.chapter) {
              setReviseDiff({
                chapterId: ev.chapter.id,
                before: preReviseText,
                after: ev.chapter.content || '',
              });
            }
            const msg =
              opts.mode === 'continue'
                ? '续写已完成并保存'
                : opts.mode === 'revise'
                  ? '定向精修已完成并保留原稿快照'
                  : '本章草稿已生成并保存';
            notify(msg);
          } else if (ev.type === 'error') {
            throw new Error(ev.error);
          }
        },
        controller.signal,
      );
      await refreshActiveBook(false);
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        notify('已停止生成');
      } else {
        notify(err instanceof Error ? err.message : '起草失败', true);
      }
    } finally {
      window.clearInterval(ticker);
      setDraftStreaming(false);
      draftAbortRef.current = null;
    }
  };

  const handleStopDraft = () => {
    draftAbortRef.current?.abort();
  };

  if (!overview) {
    return (
      <>
        <LibraryView
          books={books}
          loading={loadingBooks}
          settings={settings}
          profiles={profiles}
          searchSettings={searchSettings}
          globalUsage={globalUsage}
          globalUsageLoading={globalUsageLoading}
          theme={theme}
          onToggleTheme={() => setTheme((t) => (t === 'light' ? 'dark' : 'light'))}
          onOpenSettings={openSettingsModal}
          onProfileSwitched={handleProfileSwitched}
          onProfilesUpdated={setProfiles}
          onRefreshGlobalUsage={() => void loadGlobalUsage()}
          onGlobalUsageChanged={() => void loadGlobalUsage()}
          onOpenBook={(id) => void openBook(id)}
          onBooksChanged={loadBooks}
          onNotify={notify}
        />
        {showSettings && (
          <SettingsModal
            initialTab={settingsTab}
            health={health}
            profiles={profiles}
            searchSettings={searchSettings}
            onClose={() => setShowSettings(false)}
            onProfilesChanged={(list) => void handleProfilesChanged(list)}
            onSearchChanged={setSearchSettings}
            onNotify={notify}
          />
        )}
        {toast && <div className={`toast${toast.isError ? ' error' : ''}`}>{toast.msg}</div>}
      </>
    );
  }

  const activeIdx = activeChapter
    ? overview.chapters.findIndex((c) => c.id === activeChapter.id)
    : -1;
  const hasPrevChapter = activeIdx > 0;
  const hasNextChapter = activeIdx >= 0 && activeIdx < overview.chapters.length - 1;

  return (
    <div className="workbench-shell">
      <header className="topbar">
        <div className="topbar-left">
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() => {
              if (draftStreaming) {
                notify('正在流式起草中，请先停止生成再返回书架', true);
                return;
              }
              void (async () => {
                if (editorFlushRef.current) await editorFlushRef.current();
                setOverview(null);
                setActiveChapter(null);
                void loadBooks();
                void loadGlobalUsage();
              })();
            }}
          >
            ← 书架
          </button>
          <button
            type="button"
            className="btn btn-sm btn-ghost mobile-only-btn"
            aria-label="切换目录侧栏"
            onClick={() => setMobileDrawer((d) => (d === 'left' ? 'none' : 'left'))}
          >
            ☰ 目录
          </button>
          <span className="topbar-title">《{overview.book.title}》</span>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              void refreshActiveBook(true);
              notify('已从数据库同步最新改动');
            }}
            title="同步外部 Agent 通过 MCP/CLI 写入的改动"
          >
            刷新同步
          </button>
        </div>

        <div className="topbar-right">
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            data-testid="open-search-replace-btn"
            onClick={() => setShowSearchReplace(true)}
            title="全书检索与批量替换 (Ctrl+Shift+F)"
          >
            🔍 全书替换
          </button>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            data-testid="open-stats-btn"
            onClick={() => setShowStatsModal(true)}
            title="日更码字统计与数据库备份"
          >
            📊 统计/备份
          </button>
          <button
            type="button"
            className="btn btn-sm btn-ghost mobile-only-btn"
            aria-label="切换助手侧栏"
            onClick={() => setMobileDrawer((d) => (d === 'right' ? 'none' : 'right'))}
          >
            ✨ 助手
          </button>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() => {
              setFocusMode((v) => !v);
              setMobileDrawer('none');
            }}
          >
            {focusMode ? '退出专注' : '专注'}
          </button>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() => setTheme((t) => (t === 'light' ? 'dark' : 'light'))}
          >
            {theme === 'light' ? '深色' : '纸面'}
          </button>

          <div className="popover-anchor">
            <button
              type="button"
              className="usage-badge"
              data-testid="usage-badge"
              onClick={() => {
                setShowExport(false);
                const next = !showUsage;
                setShowUsage(next);
                if (next) void loadUsage(overview.book.id);
              }}
            >
              ⚡ {formatTokens(usage?.total_tokens ?? 0)} tok
              {usage && usage.avg_tokens_per_sec > 0
                ? ` · ${usage.avg_tokens_per_sec.toFixed(1)} tok/s`
                : ''}
            </button>
            {showUsage && (
              <UsagePopover
                usage={usage}
                loading={usageLoading}
                onRefresh={() => void loadUsage(overview.book.id)}
                onClose={() => setShowUsage(false)}
              />
            )}
          </div>

          <ModelQuickMenu
            profiles={profiles}
            searchSettings={searchSettings}
            fallbackModel={settings?.model}
            fallbackHasKey={settings?.has_api_key}
            onSwitched={handleProfileSwitched}
            onProfilesUpdated={setProfiles}
            onOpenSettings={openSettingsModal}
            onNotify={notify}
          />

          <div className="popover-anchor">
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                setShowUsage(false);
                setShowExport((v) => !v);
              }}
            >
              导出
            </button>
            {showExport && (
              <div className="popover-card" style={{ padding: 6 }}>
                <div className="menu-list">
                  <a
                    className="menu-item"
                    href={api.exportUrl(overview.book.id, 'md')}
                    download
                    style={{ textDecoration: 'none' }}
                    onClick={() => setShowExport(false)}
                  >
                    导出 Markdown (.md)
                  </a>
                  <a
                    className="menu-item"
                    href={api.exportUrl(overview.book.id, 'txt')}
                    download
                    style={{ textDecoration: 'none' }}
                    onClick={() => setShowExport(false)}
                  >
                    导出纯文本 (.txt)
                  </a>
                  <a
                    className="menu-item"
                    href={api.exportUrl(overview.book.id, 'json')}
                    download
                    style={{ textDecoration: 'none' }}
                    onClick={() => setShowExport(false)}
                  >
                    导出 JSON (.json)
                  </a>
                  <a
                    className="menu-item"
                    href={api.exportUrl(overview.book.id, 'docx')}
                    download
                    style={{ textDecoration: 'none' }}
                    onClick={() => setShowExport(false)}
                  >
                    导出 Word (.docx)
                  </a>
                </div>
              </div>
            )}
          </div>
        </div>
      </header>

      <div
        className={`workbench-grid${focusMode ? ' focus-mode' : ''}${
          mobileDrawer !== 'none' ? ` mobile-drawer-${mobileDrawer}` : ''
        }`}
      >
        {mobileDrawer !== 'none' && (
          <div
            className="mobile-drawer-backdrop"
            onClick={() => setMobileDrawer('none')}
          />
        )}
        {!focusMode && (
          <LeftSidebar
            book={overview.book}
            volumes={overview.volumes ?? []}
            chapters={overview.chapters}
            characters={overview.characters}
            lore={overview.lore}
            threads={overview.threads}
            activeChapterId={activeChapter?.id ?? null}
            draftStreaming={draftStreaming}
            onSelectChapter={(id) => void selectChapter(id)}
            onSelectSearchHit={(chapterId, q) => {
              if (draftStreaming) {
                notify('正在流式起草中，请先停止生成再跳转章节', true);
                return;
              }
              setPendingLocateQuote(q);
              void selectChapter(chapterId);
            }}
            onBookRefresh={() => refreshActiveBook(false)}
            onUsageRefresh={() => loadUsage(overview.book.id)}
            onNotify={notify}
          />
        )}

        <EditorPane
          chapter={activeChapter}
          volumes={overview.volumes ?? []}
          targetWords={overview.book.target_chapter_words}
          draftStreaming={draftStreaming}
          draftStreamMode={draftStreamMode}
          draftStreamText={draftStreamText}
          reviseDiff={reviseDiff}
          onDismissReviseDiff={() => setReviseDiff(null)}
          hasPrevChapter={hasPrevChapter}
          hasNextChapter={hasNextChapter}
          onNavigateChapter={(dir) => {
            const nextIdx = dir === 'prev' ? activeIdx - 1 : activeIdx + 1;
            const target = overview.chapters[nextIdx];
            if (target) void selectChapter(target.id);
          }}
          onCreateNextChapter={() => {
            if (!overview || draftStreaming) return;
            void (async () => {
              try {
                if (editorFlushRef.current) await editorFlushRef.current();
                const ch = await api.createChapter(overview.book.id, { title: '新章节' });
                await refreshActiveBook(false);
                await selectChapter(ch.id);
                notify(`已新建第 ${ch.chapter_no} 章`);
              } catch (err) {
                notify(err instanceof Error ? err.message : '新建章节失败', true);
              }
            })();
          }}
          onOpenMemoryTab={() => setCopilotTab('memory')}
          pendingLocateQuote={pendingLocateQuote}
          onPendingLocateHandled={() => setPendingLocateQuote(null)}
          flushRef={editorFlushRef}
          editorActionsRef={editorActionsRef}
          onChapterUpdated={(ch) => {
            setActiveChapter(ch);
            setOverview((prev) =>
              prev
                ? {
                    ...prev,
                    chapters: prev.chapters.map((c) =>
                      c.id === ch.id
                        ? {
                            ...c,
                            volume_id: ch.volume_id,
                            title: ch.title,
                            outline: ch.outline,
                            timeline_marker: ch.timeline_marker,
                            word_count: ch.word_count,
                            status: ch.status,
                            updated_at: ch.updated_at,
                          }
                        : c,
                    ),
                  }
                : prev,
            );
          }}
          onBookRefresh={() => refreshActiveBook(false)}
          onUsageRefresh={async () => {
            await loadUsage(overview.book.id);
            void loadGlobalUsage();
          }}
          onNotify={notify}
          onDirtyChange={(dirty) => {
            editorDirtyRef.current = dirty;
          }}
        />

        {!focusMode && (
          <CopilotPane
            chapter={activeChapter}
            defaultTargetWords={overview.book.target_chapter_words}
            activeTab={copilotTab}
            onTabChange={setCopilotTab}
            onLocateQuote={(q) => {
              editorActionsRef.current?.locateQuote(q);
            }}
            onReplaceQuote={async (q, rep) =>
              Boolean(await editorActionsRef.current?.replaceQuote(q, rep))
            }
            draftStreaming={draftStreaming}
            draftPhase={draftPhase}
            draftElapsedMs={draftElapsedMs}
            draftTtftMs={draftTtftMs}
            draftThinkChars={draftThinkChars}
            draftThinkPreview={draftThinkPreview}
            draftOutputChars={draftStreamText.length}
            draftMetrics={draftMetrics}
            onStartDraft={(opts) => void handleStartDraft(opts)}
            onStopDraft={handleStopDraft}
            proposals={proposals}
            onProposalsRefresh={() =>
              activeChapter ? loadProposals(activeChapter.id) : Promise.resolve()
            }
            onBookRefresh={() => refreshActiveBook(false)}
            onUsageRefresh={async () => {
              await loadUsage(overview.book.id);
              void loadGlobalUsage();
            }}
            onNotify={notify}
          />
        )}
      </div>

      {showSearchReplace && (
        <SearchReplaceModal
          bookId={overview.book.id}
          bookTitle={overview.book.title}
          onClose={() => setShowSearchReplace(false)}
          onLocateInChapter={(chapterId, q) => {
            setPendingLocateQuote(q);
            void selectChapter(chapterId);
          }}
          onReplaced={async () => {
            await refreshActiveBook(true);
          }}
          onNotify={notify}
        />
      )}

      {showStatsModal && (
        <WritingStatsModal
          book={overview.book}
          onClose={() => setShowStatsModal(false)}
          onBookGoalUpdated={async () => {
            await refreshActiveBook(false);
          }}
          onJumpToChapter={(chapterId) => void selectChapter(chapterId)}
          onNotify={notify}
        />
      )}

      {showSettings && (
        <SettingsModal
          initialTab={settingsTab}
          health={health}
          profiles={profiles}
          searchSettings={searchSettings}
          onClose={() => setShowSettings(false)}
          onProfilesChanged={(list) => void handleProfilesChanged(list)}
          onSearchChanged={setSearchSettings}
          onNotify={notify}
        />
      )}

      {toast && <div className={`toast${toast.isError ? ' error' : ''}`}>{toast.msg}</div>}
    </div>
  );
}

export default App;
