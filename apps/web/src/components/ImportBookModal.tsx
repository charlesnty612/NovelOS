import { useState } from 'react';
import { ImportPreviewResult, api, formatTokens } from '../api';

interface ImportBookModalProps {
  onClose: () => void;
  onImported: (bookId: string, title: string, chapterCount: number) => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

export function ImportBookModal({ onClose, onImported, onNotify }: ImportBookModalProps) {
  const [text, setText] = useState('');
  const [title, setTitle] = useState('');
  const [genre, setGenre] = useState('');
  const [pov, setPov] = useState('第三人称限知');
  const [targetWords, setTargetWords] = useState(2800);
  const [preview, setPreview] = useState<ImportPreviewResult | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [importing, setImporting] = useState(false);

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const content = await file.text();
      setText(content);
      const baseTitle = file.name.replace(/\.(txt|md|markdown)$/i, '').trim();
      if (!title.trim() && baseTitle) {
        setTitle(baseTitle);
      }
      setPreview(null);
      onNotify(`已读取 ${file.name}（${formatTokens(content.length)} 字符）`);
    } catch {
      onNotify('读取文件失败', true);
    }
  };

  const handlePreview = async () => {
    if (!text.trim()) {
      onNotify('请先选择文件或粘贴稿件正文', true);
      return;
    }
    setPreviewing(true);
    try {
      const res = await api.previewImport({ text, title: title.trim() });
      setPreview(res);
      if (!title.trim() && res.title) setTitle(res.title);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '解析预览失败', true);
    } finally {
      setPreviewing(false);
    }
  };

  const handleImport = async () => {
    if (!text.trim()) {
      onNotify('请先选择文件或粘贴稿件正文', true);
      return;
    }
    setImporting(true);
    try {
      const res = await api.importBook({
        text,
        title: title.trim(),
        genre: genre.trim(),
        pov: pov.trim() || '第三人称限知',
        target_chapter_words: targetWords,
      });
      await onImported(res.book.id, res.book.title, res.imported_chapters);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '导入失败', true);
    } finally {
      setImporting(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={() => !importing && onClose()}>
      <div className="modal-card wide" data-testid="import-book-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h2>📥 导入旧稿（TXT / Markdown）</h2>
          <button type="button" className="btn btn-sm btn-ghost" onClick={onClose} disabled={importing}>
            ✕
          </button>
        </div>

        <div className="modal-body">
          <div className="form-grid-2">
            <div className="field">
              <label htmlFor="import-title">书名（留空自动识别）</label>
              <input
                id="import-title"
                className="input"
                placeholder="例如：旧城听雨录"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                disabled={importing}
              />
            </div>
            <div className="field">
              <label htmlFor="import-genre">题材（可选）</label>
              <input
                id="import-genre"
                className="input"
                placeholder="例如：都市悬疑 / 古典仙侠"
                value={genre}
                onChange={(e) => setGenre(e.target.value)}
                disabled={importing}
              />
            </div>
          </div>

          <div className="form-grid-2">
            <div className="field">
              <label htmlFor="import-pov">默认视角</label>
              <input
                id="import-pov"
                className="input"
                value={pov}
                onChange={(e) => setPov(e.target.value)}
                disabled={importing}
              />
            </div>
            <div className="field">
              <label htmlFor="import-target">单章目标字数</label>
              <input
                id="import-target"
                type="number"
                min={300}
                step={100}
                className="input mono"
                value={targetWords}
                onChange={(e) => setTargetWords(Number(e.target.value))}
                disabled={importing}
              />
            </div>
          </div>

          <div className="field">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <label htmlFor="import-text">稿件内容（自动识别「第N卷」「第N章」「## 标题」）</label>
              <label className="btn btn-xs" style={{ cursor: 'pointer' }}>
                选择 .txt / .md 文件
                <input
                  type="file"
                  accept=".txt,.md,.markdown,text/plain,text/markdown"
                  style={{ display: 'none' }}
                  onChange={(e) => void handleFileChange(e)}
                />
              </label>
            </div>
            <textarea
              id="import-text"
              className="textarea"
              rows={8}
              placeholder={'例如：\n第一卷 风起江城\n第一章 敲门声\n夜雨打在窗棂上……'}
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                setPreview(null);
              }}
              disabled={importing}
            />
          </div>

          {preview && (
            <div className="item-card" data-testid="import-preview-card">
              <div className="item-card-head">
                <strong style={{ fontSize: 12 }}>
                  拆章预览：《{preview.title}》 · {preview.chapter_count} 章 · {formatTokens(preview.total_words)} 字
                </strong>
                {preview.volumes.length > 0 && (
                  <span className="pill pill-accent">{preview.volumes.length} 个分卷</span>
                )}
              </div>
              {preview.warnings.length > 0 && (
                <div style={{ fontSize: 12, color: 'var(--warn)' }}>
                  {preview.warnings.join('；')}
                </div>
              )}
              <div className="import-preview-list">
                {preview.chapters.slice(0, 12).map((ch) => (
                  <div key={ch.chapter_no} className="import-preview-row">
                    <div>
                      <strong>第{ch.chapter_no}章 {ch.title}</strong>
                      <div className="muted" style={{ fontSize: 11 }}>{ch.excerpt}</div>
                    </div>
                    <span className="pill mono">{formatTokens(ch.word_count)} 字</span>
                  </div>
                ))}
                {preview.chapters.length > 12 && (
                  <div className="muted" style={{ fontSize: 11, textAlign: 'center', paddingTop: 4 }}>
                    …… 另有 {preview.chapters.length - 12} 章未展开
                  </div>
                )}
              </div>
            </div>
          )}
        </div>

        <div className="modal-foot">
          <span className="muted" style={{ fontSize: 11, marginRight: 'auto' }}>
            💡 导入后可在左侧目录一键「🤖 AI 逆向建档」，自动生成人物、设定与伏笔。
          </span>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={importing}>
            取消
          </button>
          <button type="button" className="btn" onClick={() => void handlePreview()} disabled={previewing || importing}>
            {previewing ? '解析中…' : '预览拆章'}
          </button>
          <button type="button" className="btn btn-primary" onClick={() => void handleImport()} disabled={importing}>
            {importing ? '导入中…' : '确认导入'}
          </button>
        </div>
      </div>
    </div>
  );
}
