import { useEffect, useState } from 'react';
import {
  Book,
  Character,
  LORE_CATEGORY_LABEL,
  LoreEntry,
  PlotThread,
  api,
} from '../api';

const THREAD_CYCLE: Record<string, string> = {
  open: 'escalated',
  escalated: 'resolved',
  resolved: 'open',
  dropped: 'open',
};

const THREAD_STATUS_LABEL: Record<string, string> = {
  open: '未收',
  escalated: '升级',
  resolved: '已收',
  dropped: '放弃',
};

interface SidebarBibleTabsProps {
  tab: 'bible' | 'chars' | 'lore';
  book: Book;
  characters: Character[];
  lore: LoreEntry[];
  threads: PlotThread[];
  hasProseChapters: boolean;
  bootstrapping: boolean;
  onBootstrapMemory: () => void;
  onBookRefresh: () => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

export function SidebarBibleTabs({
  tab,
  book,
  characters,
  lore,
  threads,
  hasProseChapters,
  bootstrapping,
  onBootstrapMemory,
  onBookRefresh,
  onNotify,
}: SidebarBibleTabsProps) {
  const [bible, setBible] = useState(book);
  const [savingBible, setSavingBible] = useState(false);
  const [editingChar, setEditingChar] = useState<Partial<Character> | null>(null);
  const [editingThread, setEditingThread] = useState<Partial<PlotThread> | null>(null);
  const [editingLore, setEditingLore] = useState<Partial<LoreEntry> | null>(null);

  useEffect(() => setBible(book), [book]);

  const handleSaveBible = async () => {
    setSavingBible(true);
    try {
      await api.updateBook(book.id, {
        title: bible.title,
        genre: bible.genre,
        pov: bible.pov,
        target_chapter_words: Number(bible.target_chapter_words),
        premise: bible.premise,
        writing_rules: bible.writing_rules,
        style_sample: bible.style_sample,
      });
      await onBookRefresh();
      onNotify('书本圣经已保存');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败', true);
    } finally {
      setSavingBible(false);
    }
  };

  const handleSaveChar = async () => {
    if (!editingChar || !editingChar.name?.trim()) {
      onNotify('角色姓名不能为空', true);
      return;
    }
    try {
      if (editingChar.id) {
        await api.updateCharacter(editingChar.id, editingChar);
      } else {
        await api.createCharacter(book.id, editingChar);
      }
      setEditingChar(null);
      await onBookRefresh();
      onNotify('角色已保存');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存角色失败', true);
    }
  };

  const handleSaveThread = async () => {
    if (!editingThread || !editingThread.title?.trim()) {
      onNotify('线索标题不能为空', true);
      return;
    }
    try {
      if (editingThread.id) {
        await api.updateThread(editingThread.id, editingThread);
      } else {
        await api.createThread(book.id, editingThread);
      }
      setEditingThread(null);
      await onBookRefresh();
      onNotify('伏笔/主线已保存');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败', true);
    }
  };

  const handleSaveLore = async () => {
    if (!editingLore || !editingLore.title?.trim()) {
      onNotify('设定标题不能为空', true);
      return;
    }
    try {
      if (editingLore.id) {
        await api.updateLore(editingLore.id, editingLore);
      } else {
        await api.createLore(book.id, editingLore);
      }
      setEditingLore(null);
      await onBookRefresh();
      onNotify('设定已保存');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败', true);
    }
  };

  if (tab === 'bible') {
    return (
      <>
        {hasProseChapters && (
          <button
            type="button"
            className="btn btn-sm"
            data-testid="bible-bootstrap-btn"
            disabled={bootstrapping}
            onClick={onBootstrapMemory}
          >
            {bootstrapping ? '逆向建档中…' : '🤖 从正文逆向建档'}
          </button>
        )}
        <div className="field">
          <label>书名</label>
          <input
            className="input"
            value={bible.title}
            onChange={(e) => setBible({ ...bible, title: e.target.value })}
          />
        </div>
        <div className="form-grid-2">
          <div className="field">
            <label>题材</label>
            <input
              className="input"
              value={bible.genre}
              onChange={(e) => setBible({ ...bible, genre: e.target.value })}
            />
          </div>
          <div className="field">
            <label>视角</label>
            <input
              className="input"
              value={bible.pov}
              onChange={(e) => setBible({ ...bible, pov: e.target.value })}
            />
          </div>
        </div>
        <div className="field">
          <label>单章目标字数</label>
          <input
            type="number"
            className="input mono"
            value={bible.target_chapter_words}
            onChange={(e) =>
              setBible({ ...bible, target_chapter_words: Number(e.target.value) })
            }
          />
        </div>
        <div className="field">
          <label>核心卖点与主线冲突</label>
          <textarea
            className="textarea"
            rows={3}
            value={bible.premise}
            onChange={(e) => setBible({ ...bible, premise: e.target.value })}
          />
        </div>
        <div className="field">
          <label>写作铁律（每行一条，硬注入每章简报）</label>
          <textarea
            className="textarea"
            rows={4}
            value={bible.writing_rules}
            onChange={(e) => setBible({ ...bible, writing_rules: e.target.value })}
          />
        </div>
        <div className="field">
          <label>文风样文（原样喂给模型对齐语感）</label>
          <textarea
            className="textarea"
            rows={5}
            value={bible.style_sample}
            onChange={(e) => setBible({ ...bible, style_sample: e.target.value })}
          />
        </div>
        <button
          type="button"
          className="btn btn-primary"
          onClick={handleSaveBible}
          disabled={savingBible}
        >
          {savingBible ? '保存中…' : '保存书本圣经'}
        </button>
      </>
    );
  }

  if (tab === 'chars') {
    return (
      <>
        <button
          type="button"
          className="btn btn-sm btn-primary"
          onClick={() =>
            setEditingChar({
              name: '',
              role: '配角',
              profile: '',
              voice: '',
              secrets: '',
              relationships: '',
              current_state: '',
              always_include: 0,
            })
          }
        >
          + 新建角色
        </button>

        {editingChar && (
          <div className="item-card">
            <div className="form-grid-2">
              <input
                className="input"
                placeholder="姓名"
                value={editingChar.name || ''}
                onChange={(e) => setEditingChar({ ...editingChar, name: e.target.value })}
              />
              <input
                className="input"
                placeholder="定位(主角/反派)"
                value={editingChar.role || ''}
                onChange={(e) => setEditingChar({ ...editingChar, role: e.target.value })}
              />
            </div>
            <textarea
              className="textarea"
              rows={2}
              placeholder="人设与动机"
              value={editingChar.profile || ''}
              onChange={(e) => setEditingChar({ ...editingChar, profile: e.target.value })}
            />
            <input
              className="input"
              placeholder="说话语气 + 例句"
              value={editingChar.voice || ''}
              onChange={(e) => setEditingChar({ ...editingChar, voice: e.target.value })}
            />
            <input
              className="input"
              placeholder="秘密与弱点"
              value={editingChar.secrets || ''}
              onChange={(e) => setEditingChar({ ...editingChar, secrets: e.target.value })}
            />
            <textarea
              className="textarea"
              rows={2}
              placeholder="当前状态（随章节推进更新）"
              value={editingChar.current_state || ''}
              onChange={(e) =>
                setEditingChar({ ...editingChar, current_state: e.target.value })
              }
            />
            <label style={{ fontSize: 12, display: 'flex', gap: 6, alignItems: 'center' }}>
              <input
                type="checkbox"
                checked={Boolean(editingChar.always_include)}
                onChange={(e) =>
                  setEditingChar({ ...editingChar, always_include: e.target.checked ? 1 : 0 })
                }
              />
              每章常驻简报
            </label>
            <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
              <button
                type="button"
                className="btn btn-xs btn-ghost"
                onClick={() => setEditingChar(null)}
              >
                取消
              </button>
              <button type="button" className="btn btn-xs btn-primary" onClick={handleSaveChar}>
                保存
              </button>
            </div>
          </div>
        )}

        {characters.map((ch) => (
          <div key={ch.id} className="item-card">
            <div className="item-card-head">
              <div>
                <strong style={{ fontSize: 13 }}>{ch.name}</strong>{' '}
                <span className="pill">{ch.role}</span>
                {ch.always_include ? (
                  <span className="pill pill-accent" style={{ marginLeft: 4 }}>常驻</span>
                ) : null}
              </div>
              <div style={{ display: 'flex', gap: 4 }}>
                <button
                  type="button"
                  className="btn btn-xs"
                  onClick={() => setEditingChar(ch)}
                >
                  编
                </button>
                <button
                  type="button"
                  className="btn btn-xs btn-danger"
                  onClick={async () => {
                    if (!window.confirm(`删除角色「${ch.name}」？`)) return;
                    await api.deleteCharacter(ch.id);
                    await onBookRefresh();
                  }}
                >
                  ✕
                </button>
              </div>
            </div>
            {ch.voice && <div className="muted" style={{ fontSize: 12 }}>语气：{ch.voice}</div>}
            {ch.current_state && <div style={{ fontSize: 12 }}>现状：{ch.current_state}</div>}
          </div>
        ))}
      </>
    );
  }

  return (
    <>
      <div className="section-head">
        <span>伏笔与主线 ({threads.length})</span>
        <button
          type="button"
          className="btn btn-xs btn-primary"
          onClick={() =>
            setEditingThread({
              title: '',
              kind: 'foreshadow',
              status: 'open',
              description: '',
              payoff_plan: '',
            })
          }
        >
          + 线索
        </button>
      </div>

      {editingThread && (
        <div className="item-card">
          <input
            className="input"
            placeholder="标题"
            value={editingThread.title || ''}
            onChange={(e) => setEditingThread({ ...editingThread, title: e.target.value })}
          />
          <div className="form-grid-2">
            <select
              className="select"
              value={editingThread.kind || 'foreshadow'}
              onChange={(e) => setEditingThread({ ...editingThread, kind: e.target.value })}
            >
              <option value="foreshadow">伏笔</option>
              <option value="main_plot">主线</option>
              <option value="subplot">支线</option>
              <option value="debt">债务/承诺</option>
            </select>
            <select
              className="select"
              value={editingThread.status || 'open'}
              onChange={(e) => setEditingThread({ ...editingThread, status: e.target.value })}
            >
              <option value="open">未收</option>
              <option value="escalated">升级</option>
              <option value="resolved">已收</option>
              <option value="dropped">放弃</option>
            </select>
          </div>
          <textarea
            className="textarea"
            rows={2}
            placeholder="描述"
            value={editingThread.description || ''}
            onChange={(e) =>
              setEditingThread({ ...editingThread, description: e.target.value })
            }
          />
          <input
            className="input"
            placeholder="回收计划（可选）"
            value={editingThread.payoff_plan || ''}
            onChange={(e) =>
              setEditingThread({ ...editingThread, payoff_plan: e.target.value })
            }
          />
          <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
            <button
              type="button"
              className="btn btn-xs btn-ghost"
              onClick={() => setEditingThread(null)}
            >
              取消
            </button>
            <button type="button" className="btn btn-xs btn-primary" onClick={handleSaveThread}>
              保存
            </button>
          </div>
        </div>
      )}

      {threads.map((t) => (
        <div key={t.id} className="item-card">
          <div className="item-card-head">
            <strong style={{ fontSize: 12 }}>{t.title}</strong>
            <div style={{ display: 'flex', gap: 4 }}>
              <button
                type="button"
                className={`pill ${
                  t.status === 'resolved'
                    ? 'pill-ok'
                    : t.status === 'escalated'
                      ? 'pill-accent'
                      : ''
                }`}
                style={{ cursor: 'pointer' }}
                onClick={async () => {
                  await api.updateThread(t.id, { status: THREAD_CYCLE[t.status] || 'open' });
                  await onBookRefresh();
                }}
                title="点击切换状态"
              >
                {THREAD_STATUS_LABEL[t.status] || t.status}
              </button>
              <button
                type="button"
                className="btn btn-xs"
                onClick={() => setEditingThread(t)}
              >
                编
              </button>
              <button
                type="button"
                className="btn btn-xs btn-danger"
                onClick={async () => {
                  if (!window.confirm(`删除线索「${t.title}」？`)) return;
                  try {
                    await api.deleteThread(t.id);
                    await onBookRefresh();
                    onNotify('线索已删除');
                  } catch (err) {
                    onNotify(err instanceof Error ? err.message : '删除失败', true);
                  }
                }}
                title="删除线索"
              >
                ✕
              </button>
            </div>
          </div>
          {t.description && <div className="muted" style={{ fontSize: 11 }}>{t.description}</div>}
        </div>
      ))}

      <div className="section-head" style={{ marginTop: 10 }}>
        <span>世界观设定 ({lore.length})</span>
        <button
          type="button"
          className="btn btn-xs btn-primary"
          onClick={() =>
            setEditingLore({
              category: 'world_rule',
              title: '',
              content: '',
              keywords: '',
              always_include: 0,
            })
          }
        >
          + 设定
        </button>
      </div>

      {editingLore && (
        <div className="item-card">
          <input
            className="input"
            placeholder="标题"
            value={editingLore.title || ''}
            onChange={(e) => setEditingLore({ ...editingLore, title: e.target.value })}
          />
          <select
            className="select"
            value={editingLore.category || 'world_rule'}
            onChange={(e) => setEditingLore({ ...editingLore, category: e.target.value })}
          >
            <option value="world_rule">规则</option>
            <option value="location">地点</option>
            <option value="faction">势力</option>
            <option value="item">器物</option>
            <option value="timeline">时间线</option>
          </select>
          <textarea
            className="textarea"
            rows={2}
            placeholder="具体设定内容"
            value={editingLore.content || ''}
            onChange={(e) => setEditingLore({ ...editingLore, content: e.target.value })}
          />
          <input
            className="input"
            placeholder="触发关键词（逗号分隔）"
            value={editingLore.keywords || ''}
            onChange={(e) => setEditingLore({ ...editingLore, keywords: e.target.value })}
          />
          <label style={{ fontSize: 12, display: 'flex', gap: 6, alignItems: 'center' }}>
            <input
              type="checkbox"
              checked={Boolean(editingLore.always_include)}
              onChange={(e) =>
                setEditingLore({ ...editingLore, always_include: e.target.checked ? 1 : 0 })
              }
            />
            每章常驻简报
          </label>
          <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
            <button
              type="button"
              className="btn btn-xs btn-ghost"
              onClick={() => setEditingLore(null)}
            >
              取消
            </button>
            <button type="button" className="btn btn-xs btn-primary" onClick={handleSaveLore}>
              保存
            </button>
          </div>
        </div>
      )}

      {lore.map((item) => (
        <div key={item.id} className="item-card">
          <div className="item-card-head">
            <strong style={{ fontSize: 12 }}>
              <span className="pill" style={{ marginRight: 4 }}>
                {LORE_CATEGORY_LABEL[item.category] || item.category}
              </span>
              {item.title}
            </strong>
            <div style={{ display: 'flex', gap: 4 }}>
              <button
                type="button"
                className="btn btn-xs"
                onClick={() => setEditingLore(item)}
              >
                编
              </button>
              <button
                type="button"
                className="btn btn-xs btn-danger"
                onClick={async () => {
                  if (!window.confirm(`删除设定「${item.title}」？`)) return;
                  await api.deleteLore(item.id);
                  await onBookRefresh();
                }}
              >
                ✕
              </button>
            </div>
          </div>
          {item.content && <div className="muted" style={{ fontSize: 11 }}>{item.content}</div>}
        </div>
      ))}
    </>
  );
}
