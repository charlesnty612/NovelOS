import { useCallback, useEffect, useState } from 'react';
import {
  BackupEntry,
  Book,
  BookCraftAudit,
  WritingStats,
  api,
  formatShortTime,
  formatTokens,
} from '../api';

interface WritingStatsModalProps {
  book?: Book | null;
  onClose: () => void;
  onBookGoalUpdated?: () => Promise<void>;
  onJumpToChapter?: (chapterId: string) => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

function heatLevel(words: number, goal: number): number {
  if (words <= 0) return 0;
  const ratio = words / Math.max(goal, 1);
  if (ratio >= 1.0) return 4;
  if (ratio >= 0.65) return 3;
  if (ratio >= 0.3) return 2;
  return 1;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function WritingStatsModal({
  book,
  onClose,
  onBookGoalUpdated,
  onJumpToChapter,
  onNotify,
}: WritingStatsModalProps) {
  const [activeTab, setActiveTab] = useState<'stats' | 'audit'>('stats');
  const [stats, setStats] = useState<WritingStats | null>(null);
  const [backups, setBackups] = useState<BackupEntry[]>([]);
  const [audit, setAudit] = useState<BookCraftAudit | null>(null);
  const [auditLoading, setAuditLoading] = useState(false);
  const [loading, setLoading] = useState(true);
  const [goalInput, setGoalInput] = useState(book?.daily_word_goal ?? 3000);
  const [savingGoal, setSavingGoal] = useState(false);
  const [backingUp, setBackingUp] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [st, bk] = await Promise.all([
        book ? api.getBookStats(book.id, 30) : api.getGlobalStats(30),
        api.listBackups().catch(() => ({ backups: [] as BackupEntry[] })),
      ]);
      setStats(st);
      setGoalInput(st.daily_word_goal || 3000);
      setBackups(bk.backups || []);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '加载写作统计失败', true);
    } finally {
      setLoading(false);
    }
  }, [book, onNotify]);

  const loadAudit = useCallback(async () => {
    if (!book) return;
    setAuditLoading(true);
    try {
      const res = await api.getBookCraftAudit(book.id);
      setAudit(res);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '加载全书体检失败', true);
    } finally {
      setAuditLoading(false);
    }
  }, [book, onNotify]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  useEffect(() => {
    if (activeTab === 'audit' && book && !audit && !auditLoading) {
      void loadAudit();
    }
  }, [activeTab, book, audit, auditLoading, loadAudit]);

  const handleSaveGoal = async () => {
    if (!book) return;
    const clamped = Math.max(100, Math.min(100000, Number(goalInput) || 3000));
    setSavingGoal(true);
    try {
      await api.updateBook(book.id, { daily_word_goal: clamped });
      setGoalInput(clamped);
      await loadData();
      if (onBookGoalUpdated) await onBookGoalUpdated();
      onNotify(`已更新每日目标为 ${formatTokens(clamped)} 字`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '更新目标失败', true);
    } finally {
      setSavingGoal(false);
    }
  };

  const handleCreateBackup = async () => {
    setBackingUp(true);
    try {
      const created = await api.createBackup('manual');
      const bk = await api.listBackups();
      setBackups(bk.backups || []);
      onNotify(`已备份数据库：${created.filename}`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '备份失败', true);
    } finally {
      setBackingUp(false);
    }
  };

  const pct = stats ? Math.min(stats.today_progress_pct, 100) : 0;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card wide"
        data-testid="writing-stats-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-head">
          <div>
            <h2>{book ? `《${book.title}》统计与体检` : '全站日更统计与备份'}</h2>
            <div className="muted" style={{ fontSize: 12 }}>
              近 30 天码字热力图、SQLite WAL 在线快照备份与零 LLM 全书体检审计
            </div>
          </div>
          <button type="button" className="btn btn-sm btn-ghost" onClick={onClose}>
            ✕
          </button>
        </div>

        {book && (
          <div className="tab-bar" style={{ borderBottom: '1px solid var(--border)', padding: '0 18px' }}>
            <button
              type="button"
              className={`tab-btn${activeTab === 'stats' ? ' active' : ''}`}
              onClick={() => setActiveTab('stats')}
            >
              📊 日更与备份
            </button>
            <button
              type="button"
              className={`tab-btn${activeTab === 'audit' ? ' active' : ''}`}
              data-testid="tab-book-audit"
              onClick={() => setActiveTab('audit')}
            >
              🩺 全书体检
            </button>
          </div>
        )}

        <div className="modal-body">
          {activeTab === 'audit' && book ? (
            auditLoading && !audit ? (
              <div className="empty-state" style={{ padding: '28px 0' }}>
                正在扫描全书章节质量与卷级漂移…
              </div>
            ) : !audit ? (
              <div className="empty-state" style={{ padding: '28px 0' }}>
                暂无体检数据，请点击下方重检。
              </div>
            ) : (
              <>
                <div className="item-card-head" style={{ marginBottom: 4 }}>
                  <span className="muted" style={{ fontSize: 12 }}>
                    已扫描 {audit.prose_chapter_count}/{audit.chapter_count} 章正文（共 {formatTokens(audit.total_words)} 字）
                  </span>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={auditLoading}
                    onClick={() => void loadAudit()}
                  >
                    {auditLoading ? '重检中…' : '重检'}
                  </button>
                </div>

                <div className="stats-summary-grid" style={{ gridTemplateColumns: 'repeat(4, minmax(0, 1fr))' }}>
                  <div className="stats-metric-card">
                    <span className="muted" style={{ fontSize: 11 }}>全书均分</span>
                    <strong className="mono">{audit.avg_craft_score}</strong>
                    <span className="muted" style={{ fontSize: 11 }}>最低 {audit.min_craft_score} 分</span>
                  </div>
                  <div className="stats-metric-card">
                    <span className="muted" style={{ fontSize: 11 }}>MD 残留</span>
                    <strong className="mono" style={audit.total_markdown_leaks > 0 ? { color: 'var(--danger)' } : undefined}>
                      {audit.total_markdown_leaks}
                    </strong>
                    <span className="muted" style={{ fontSize: 11 }}>涉及 {audit.markdown_leak_chapters} 章</span>
                  </div>
                  <div className="stats-metric-card">
                    <span className="muted" style={{ fontSize: 11 }}>拼接重复</span>
                    <strong className="mono" style={audit.total_duplicate_glitches > 0 ? { color: 'var(--danger)' } : undefined}>
                      {audit.total_duplicate_glitches}
                    </strong>
                    <span className="muted" style={{ fontSize: 11 }}>繁体漏字 {audit.total_traditional_glitches}</span>
                  </div>
                  <div className="stats-metric-card">
                    <span className="muted" style={{ fontSize: 11 }}>已审读</span>
                    <strong className="mono">
                      {audit.critiqued_chapter_count}/{audit.prose_chapter_count}
                    </strong>
                    <span className="muted" style={{ fontSize: 11 }}>草稿态 {audit.draft_only_count} 章</span>
                  </div>
                </div>

                {audit.drift_warnings.length > 0 && (
                  <div className="audit-warning-box" data-testid="audit-drift-warnings">
                    <strong style={{ fontSize: 12 }}>⚠ 漂移与质量告警</strong>
                    <ul className="craft-alerts" style={{ marginTop: 6 }}>
                      {audit.drift_warnings.map((w, idx) => (
                        <li key={idx}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {audit.volume_drift.length > 0 && (
                  <div className="item-card">
                    <strong style={{ fontSize: 12 }}>分卷漂移对比</strong>
                    <table className="audit-table">
                      <thead>
                        <tr>
                          <th>卷名</th>
                          <th>章数</th>
                          <th>均字数</th>
                          <th>均体检分</th>
                          <th>均叹号</th>
                          <th>MD残留章</th>
                        </tr>
                      </thead>
                      <tbody>
                        {audit.volume_drift.map((v) => (
                          <tr key={v.volume_id ?? 'ungrouped'}>
                            <td>{v.title}</td>
                            <td className="mono">{v.chapter_count}</td>
                            <td className="mono">{Math.round(v.avg_words)}</td>
                            <td className="mono">{v.avg_craft_score}</td>
                            <td className="mono">{v.avg_exclamations}</td>
                            <td className="mono">{v.markdown_leak_chapters}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {audit.cross_chapter_tics.length > 0 && (
                  <div className="item-card">
                    <strong style={{ fontSize: 12 }}>跨章高频口癖</strong>
                    <div className="craft-hits" style={{ marginTop: 6 }}>
                      {audit.cross_chapter_tics.map((t) => (
                        <span key={t.word} className="pill pill-warn">
                          {t.word} ×{t.count}（{t.per_chapter}/章）
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                <div className="item-card">
                  <strong style={{ fontSize: 12 }}>
                    待关注章节（{audit.flagged_chapters.length}）
                  </strong>
                  {audit.flagged_chapters.length === 0 ? (
                    <div style={{ fontSize: 12, color: 'var(--ok)', padding: '6px 0' }}>
                      全部章节洁净健康，未检出低分、Markdown 残留或拼接重复问题。
                    </div>
                  ) : (
                    <div className="backup-list" style={{ maxHeight: 260 }} data-testid="audit-flagged-chapters">
                      {audit.flagged_chapters.map((ch) => (
                        <div key={ch.chapter_id} className="backup-row" style={{ alignItems: 'flex-start' }}>
                          <div style={{ minWidth: 0, flex: 1 }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                              <strong style={{ fontSize: 12 }}>
                                第{ch.chapter_no}章 《{ch.title}》
                              </strong>
                              <span
                                className={`pill ${
                                  ch.craft_score >= 85
                                    ? 'pill-ok'
                                    : ch.craft_score >= 70
                                      ? 'pill-warn'
                                      : 'pill-danger'
                                }`}
                              >
                                {ch.craft_score} 分
                              </span>
                              <span className="muted mono" style={{ fontSize: 11 }}>
                                {ch.word_count} 字 · 叹号 {ch.exclamation_count}
                                {ch.markdown_count > 0 ? ` · MD ${ch.markdown_count}` : ''}
                              </span>
                            </div>
                            {ch.top_alerts.length > 0 && (
                              <div className="muted" style={{ fontSize: 11, marginTop: 3 }}>
                                {ch.top_alerts.join('；')}
                              </div>
                            )}
                          </div>
                          {onJumpToChapter && (
                            <button
                              type="button"
                              className="btn btn-xs btn-primary"
                              onClick={() => {
                                onJumpToChapter(ch.chapter_id);
                                onClose();
                              }}
                            >
                              跳去精修
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </>
            )
          ) : loading || !stats ? (
            <div className="empty-state" style={{ padding: '28px 0' }}>
              加载统计数据中…
            </div>
          ) : (
            <>
              <div className="stats-summary-grid">
                <div className="stats-metric-card">
                  <span className="muted" style={{ fontSize: 11 }}>今日新增字数</span>
                  <strong className="mono">{formatTokens(stats.today_words_added)} 字</strong>
                  <div className="word-progress-track" style={{ marginTop: 6, borderRadius: 3 }}>
                    <div
                      className={`word-progress-fill${pct >= 100 ? ' complete' : ''}`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <span className="muted" style={{ fontSize: 11 }}>
                    目标 {formatTokens(stats.daily_word_goal)} 字（{stats.today_progress_pct}%）
                  </span>
                </div>

                <div className="stats-metric-card">
                  <span className="muted" style={{ fontSize: 11 }}>连续更新</span>
                  <strong className="mono">🔥 连续 {stats.streak_days} 天</strong>
                  <span className="muted" style={{ fontSize: 11 }}>
                    近 30 天累计新增 {formatTokens(stats.period_words_added)} 字
                  </span>
                </div>

                <div className="stats-metric-card">
                  <span className="muted" style={{ fontSize: 11 }}>当前总字数</span>
                  <strong className="mono">{formatTokens(stats.total_words)} 字</strong>
                  <span className="muted" style={{ fontSize: 11 }}>
                    {stats.chapter_count} 章 · 定稿 {stats.completed_chapters} 章
                  </span>
                </div>
              </div>

              {book && (
                <div className="item-card" style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12 }}>
                    <label htmlFor="daily-goal-input">本书每日码字目标：</label>
                    <input
                      id="daily-goal-input"
                      type="number"
                      min={100}
                      max={100000}
                      step={500}
                      className="input mono"
                      style={{ width: 110 }}
                      value={goalInput}
                      onChange={(e) => setGoalInput(Number(e.target.value))}
                    />
                    <span className="muted">字/天</span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={() => void handleSaveGoal()}
                    disabled={savingGoal}
                  >
                    {savingGoal ? '保存中…' : '保存目标'}
                  </button>
                </div>
              )}

              <div className="item-card">
                <div className="item-card-head">
                  <strong style={{ fontSize: 12 }}>近 30 天码字热力图</strong>
                  <span className="muted" style={{ fontSize: 11 }}>
                    悬停格子查看当日新增、净增与保存次数
                  </span>
                </div>
                <div className="writing-heatmap" data-testid="writing-heatmap">
                  {stats.daily.map((d) => {
                    const lv = heatLevel(d.words_added, stats.daily_word_goal);
                    return (
                      <div
                        key={d.date}
                        className={`heatmap-cell level-${lv}`}
                        title={`${d.date}：新增 ${d.words_added} 字 / 净增 ${d.net_words >= 0 ? '+' : ''}${d.net_words} 字 / ${d.edits_count} 次修改`}
                      />
                    );
                  })}
                </div>
              </div>

              <div className="item-card">
                <div className="item-card-head">
                  <div>
                    <strong style={{ fontSize: 12 }}>数据库在线备份（自动保留最近 15 份）</strong>
                    <div className="muted" style={{ fontSize: 11 }}>
                      服务启动时自动每日备份一次，全书批量替换前也会自动创建快照
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    data-testid="create-backup-btn"
                    onClick={() => void handleCreateBackup()}
                    disabled={backingUp}
                  >
                    {backingUp ? '备份中…' : '💾 立即备份数据库'}
                  </button>
                </div>

                {backups.length === 0 ? (
                  <div className="muted" style={{ fontSize: 12, padding: '8px 0' }}>
                    暂无备份记录，点击右上角即可生成一致的 SQLite WAL 快照。
                  </div>
                ) : (
                  <div className="backup-list" data-testid="backup-list">
                    {backups.map((b) => (
                      <div key={b.filename} className="backup-row">
                        <div style={{ minWidth: 0 }}>
                          <div className="mono" style={{ fontSize: 12, overflow: 'hidden', textOverflow: 'ellipsis' }}>
                            {b.filename}
                          </div>
                          <div className="muted" style={{ fontSize: 11 }}>
                            {formatShortTime(b.created_at)} · {formatBytes(b.size_bytes)}
                          </div>
                        </div>
                        <span className="pill">{b.tag}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}
        </div>

        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}
