import { useState } from 'react';
import { FindInBookResult, ReplaceInBookResult, api } from '../api';

interface SearchReplaceModalProps {
  bookId: string;
  bookTitle: string;
  onClose: () => void;
  onLocateInChapter: (chapterId: string, query: string) => void;
  onReplaced: () => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

export function SearchReplaceModal({
  bookId,
  bookTitle,
  onClose,
  onLocateInChapter,
  onReplaced,
  onNotify,
}: SearchReplaceModalProps) {
  const [findText, setFindText] = useState('');
  const [replaceText, setReplaceText] = useState('');
  const [caseSensitive, setCaseSensitive] = useState(true);
  const [useRegex, setUseRegex] = useState(false);
  const [includeTitles, setIncludeTitles] = useState(false);

  const [finding, setFinding] = useState(false);
  const [replacing, setReplacing] = useState(false);
  const [result, setResult] = useState<FindInBookResult | null>(null);
  const [dryRunResult, setDryRunResult] = useState<ReplaceInBookResult | null>(null);
  const [selectedIds, setSelectedIds] = useState<Record<string, boolean>>({});

  const handleFind = async () => {
    const q = findText;
    if (!q) {
      onNotify('请输入要查找的词或正则', true);
      return;
    }
    setFinding(true);
    setDryRunResult(null);
    try {
      const res = await api.findInBook(bookId, {
        q,
        case_sensitive: caseSensitive,
        use_regex: useRegex,
        include_titles: includeTitles,
      });
      setResult(res);
      setSelectedIds(Object.fromEntries(res.chapters.map((c) => [c.chapter_id, true])));
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '全书查找失败', true);
    } finally {
      setFinding(false);
    }
  };

  const chosenChapterIds = result
    ? result.chapters.filter((c) => selectedIds[c.chapter_id] ?? true).map((c) => c.chapter_id)
    : undefined;

  const handleDryRun = async () => {
    if (!findText) {
      onNotify('请输入要查找的内容', true);
      return;
    }
    setReplacing(true);
    try {
      const res = await api.replaceInBook(bookId, {
        find_text: findText,
        replace_text: replaceText,
        case_sensitive: caseSensitive,
        use_regex: useRegex,
        include_titles: includeTitles,
        chapter_ids: chosenChapterIds,
        dry_run: true,
      });
      setDryRunResult(res);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '预演替换失败', true);
    } finally {
      setReplacing(false);
    }
  };

  const handleExecuteReplace = async () => {
    if (!findText) {
      onNotify('请输入要查找的内容', true);
      return;
    }
    setReplacing(true);
    try {
      const res = await api.replaceInBook(bookId, {
        find_text: findText,
        replace_text: replaceText,
        case_sensitive: caseSensitive,
        use_regex: useRegex,
        include_titles: includeTitles,
        chapter_ids: chosenChapterIds,
        dry_run: false,
      });
      if (res.total_replacements === 0) {
        onNotify('没有匹配到可替换内容');
      } else {
        const bakHint = res.backup_filename ? `，已自动备份（${res.backup_filename}）` : '';
        onNotify(
          `已在 ${res.updated_chapters} 章中替换 ${res.total_replacements} 处（每章均保留版本快照${bakHint}）`,
        );
      }
      await onReplaced();
      setDryRunResult(null);
      await handleFind();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '批量替换失败', true);
    } finally {
      setReplacing(false);
    }
  };

  const allChecked = Boolean(
    result && result.chapters.length > 0 && result.chapters.every((c) => selectedIds[c.chapter_id] ?? true),
  );

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card wide"
        data-testid="search-replace-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-head">
          <div>
            <h2>🔍 全书检索与批量替换</h2>
            <div className="muted" style={{ fontSize: 12 }}>
              《{bookTitle}》 · 快捷键 Ctrl+Shift+F · 替换前自动保留每章版本快照与数据库备份
            </div>
          </div>
          <button type="button" className="btn btn-sm btn-ghost" onClick={onClose}>
            ✕
          </button>
        </div>

        <div className="modal-body">
          <div className="form-grid-2">
            <div className="field">
              <label htmlFor="sr-find-input">查找内容</label>
              <input
                id="sr-find-input"
                data-testid="sr-find-input"
                className="input"
                placeholder="输入人名、地名、伏笔词或正则表达式…"
                value={findText}
                onChange={(e) => setFindText(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && void handleFind()}
                autoFocus
              />
            </div>
            <div className="field">
              <label htmlFor="sr-replace-input">替换为（留空即删除）</label>
              <input
                id="sr-replace-input"
                data-testid="sr-replace-input"
                className="input"
                placeholder="例如：新角色名或统一术语…"
                value={replaceText}
                onChange={(e) => setReplaceText(e.target.value)}
              />
            </div>
          </div>

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', fontSize: 12 }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={caseSensitive}
                  onChange={(e) => setCaseSensitive(e.target.checked)}
                />
                区分大小写
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={useRegex}
                  onChange={(e) => setUseRegex(e.target.checked)}
                />
                正则
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={includeTitles}
                  onChange={(e) => setIncludeTitles(e.target.checked)}
                />
                含章名
              </label>
            </div>
            <div style={{ display: 'flex', gap: 6 }}>
              <button
                type="button"
                className="btn btn-sm"
                data-testid="sr-find-btn"
                onClick={() => void handleFind()}
                disabled={finding || replacing}
              >
                {finding ? '查找中…' : '查找'}
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void handleDryRun()}
                disabled={finding || replacing || !findText}
              >
                预演替换
              </button>
              <button
                type="button"
                className="btn btn-sm btn-primary"
                data-testid="sr-replace-btn"
                onClick={() => void handleExecuteReplace()}
                disabled={finding || replacing || !findText}
              >
                {replacing ? '处理中…' : '执行替换'}
              </button>
            </div>
          </div>

          {dryRunResult && (
            <div className="draft-info-banner" data-testid="sr-dry-run-banner">
              预演结果：将在 <strong>{dryRunResult.updated_chapters}</strong> 章中共替换{' '}
              <strong>{dryRunResult.total_replacements}</strong> 处（未写入数据库）。
            </div>
          )}

          {result && (
            <div className="item-card" data-testid="sr-results-card">
              <div className="item-card-head">
                <strong style={{ fontSize: 12 }}>
                  共命中 {result.total_matches} 处 · {result.matched_chapters} 章
                </strong>
                {result.chapters.length > 0 && (
                  <label style={{ fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
                    <input
                      type="checkbox"
                      checked={allChecked}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        setSelectedIds(
                          Object.fromEntries(result.chapters.map((c) => [c.chapter_id, checked])),
                        );
                      }}
                    />
                    全选章节
                  </label>
                )}
              </div>

              {result.chapters.length === 0 ? (
                <div className="muted" style={{ fontSize: 12, padding: '12px 0', textAlign: 'center' }}>
                  全书未找到匹配「{result.query}」的文本。
                </div>
              ) : (
                <div className="sr-match-list">
                  {result.chapters.map((ch) => (
                    <div key={ch.chapter_id} className="sr-chapter-group">
                      <div className="sr-chapter-head">
                        <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                          <input
                            type="checkbox"
                            checked={selectedIds[ch.chapter_id] ?? true}
                            onChange={(e) =>
                              setSelectedIds((prev) => ({ ...prev, [ch.chapter_id]: e.target.checked }))
                            }
                          />
                          <strong>
                            第{ch.chapter_no}章《{ch.title || '未命名'}》
                          </strong>
                          <span className="pill mono">{ch.match_count} 处</span>
                        </label>
                        <button
                          type="button"
                          className="btn btn-xs"
                          onClick={() => {
                            onLocateInChapter(ch.chapter_id, ch.matches[0]?.match || result.query);
                            onClose();
                          }}
                        >
                          跳转
                        </button>
                      </div>
                      <div className="sr-snippet-list">
                        {ch.matches.slice(0, 5).map((m, idx) => (
                          <div key={idx} className="sr-snippet-row">
                            {m.field === 'title' && <span className="pill">章名</span>}
                            <span className="muted">{m.before}</span>
                            <mark className="sr-match-mark">{m.match}</mark>
                            <span className="muted">{m.after}</span>
                          </div>
                        ))}
                        {ch.match_count > 5 && (
                          <div className="muted" style={{ fontSize: 11 }}>
                            …… 另有 {ch.match_count - 5} 处匹配
                          </div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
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
