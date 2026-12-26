import { useEffect, useRef, useState } from 'react';
import { LLMProfile, SEARCH_PROVIDER_LABEL, SearchSettings, api } from '../api';

interface ModelQuickMenuProps {
  profiles: LLMProfile[];
  searchSettings?: SearchSettings | null;
  fallbackModel?: string;
  fallbackHasKey?: boolean;
  onSwitched: (active: LLMProfile) => Promise<void> | void;
  onProfilesUpdated: (profiles: LLMProfile[]) => void;
  onOpenSettings: (tab?: 'llm' | 'search' | 'agent') => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

const EFFORT_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'low', label: 'low' },
  { value: 'medium', label: 'medium' },
  { value: 'high', label: 'high' },
  { value: '', label: '默认' },
];

export function ModelQuickMenu({
  profiles,
  searchSettings,
  fallbackModel = 'MiniMax-M4',
  fallbackHasKey = false,
  onSwitched,
  onProfilesUpdated,
  onOpenSettings,
  onNotify,
}: ModelQuickMenuProps) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [fetchingModels, setFetchingModels] = useState(false);
  const closeTimerRef = useRef<number | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  const active = profiles.find((p) => p.is_active) || profiles[0] || null;
  const displayVendor = active?.name || 'MiniMax';
  const displayModel = active?.model || fallbackModel;
  const displayEffort = active?.reasoning_effort || '';
  const hasKey = active ? active.has_api_key : fallbackHasKey;
  const showVendorPrefix = profiles.length > 1 && Boolean(active?.name);
  const searchLabel = searchSettings?.provider
    ? SEARCH_PROVIDER_LABEL[searchSettings.provider] || searchSettings.provider
    : 'MiniMax WebSearch';

  const cancelClose = () => {
    if (closeTimerRef.current) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  };

  const scheduleClose = () => {
    cancelClose();
    closeTimerRef.current = window.setTimeout(() => setOpen(false), 180);
  };

  useEffect(() => {
    return () => cancelClose();
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    const onMouseDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    document.addEventListener('mousedown', onMouseDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('mousedown', onMouseDown);
    };
  }, [open]);

  const handleActivate = async (
    profileId: string,
    opts?: { model?: string; reasoning_effort?: string },
  ) => {
    setBusy(true);
    try {
      const updated = await api.activateProfile(profileId, opts);
      await onSwitched(updated);
      const effortText = updated.reasoning_effort ? ` (${updated.reasoning_effort})` : '';
      onNotify(`已切换至 ${updated.name} · ${updated.model}${effortText}`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '切换失败', true);
    } finally {
      setBusy(false);
    }
  };

  const handleFetchModels = async () => {
    if (!active) return;
    setFetchingModels(true);
    try {
      const res = await api.testProfile(active.id);
      if (res.ok) {
        const list = await api.listProfiles();
        onProfilesUpdated(list);
        onNotify(`已拉取 ${res.available_models.length} 个可用模型`);
      } else {
        onNotify(res.detail || '拉取模型列表失败', true);
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '拉取失败', true);
    } finally {
      setFetchingModels(false);
    }
  };

  const modelChoices = active
    ? Array.from(new Set([active.model, ...(active.models || [])].filter(Boolean)))
    : [displayModel];

  return (
    <div
      ref={wrapRef}
      className="model-menu-wrap"
      onMouseEnter={() => {
        cancelClose();
        setOpen(true);
      }}
      onMouseLeave={scheduleClose}
      data-testid="model-quick-menu"
    >
      <button
        type="button"
        className="model-pill"
        onClick={() => onOpenSettings('llm')}
        data-testid="model-pill-button"
        title="悬停快速切换厂商/模型/思考强度，点击打开完整设置"
      >
        <span className={`status-dot ${hasKey ? 'ok' : 'warn'}`} />
        <span className="mono">
          {showVendorPrefix ? `${displayVendor} / ` : ''}
          {displayModel}
          {displayEffort ? ` · ${displayEffort}` : ''}
        </span>
        <span className="muted" style={{ fontSize: 10 }}>▾</span>
      </button>

      {open && (
        <div
          className="model-dropdown"
          data-testid="model-quick-dropdown"
          onMouseEnter={cancelClose}
          onMouseLeave={scheduleClose}
        >
          <div className="quick-section">
            <div className="quick-label">已配置厂商</div>
            <div className="chip-group">
              {profiles.length === 0 ? (
                <span className="muted" style={{ fontSize: 12 }}>{displayVendor}</span>
              ) : (
                profiles.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    disabled={busy}
                    className={`chip${p.id === active?.id ? ' active' : ''}`}
                    onClick={() => void handleActivate(p.id)}
                  >
                    <span
                      className={`status-dot ${p.has_api_key ? 'ok' : 'warn'}`}
                      style={{ marginRight: 4, display: 'inline-block', verticalAlign: 'middle' }}
                    />
                    {p.name}
                  </button>
                ))
              )}
            </div>
          </div>

          {active && (
            <>
              <div className="quick-section">
                <div className="item-card-head" style={{ marginBottom: 4 }}>
                  <span className="quick-label" style={{ margin: 0 }}>
                    {active.name} 模型列表
                  </span>
                  <button
                    type="button"
                    className="btn btn-xs btn-ghost"
                    onClick={() => void handleFetchModels()}
                    disabled={fetchingModels || busy}
                  >
                    {fetchingModels ? '拉取中…' : '↻ 拉取'}
                  </button>
                </div>
                <div className="quick-model-list">
                  {modelChoices.map((m) => (
                    <button
                      key={m}
                      type="button"
                      disabled={busy}
                      className={`quick-model-item${m === active.model ? ' active' : ''}`}
                      onClick={() => void handleActivate(active.id, { model: m })}
                    >
                      <span className="mono">{m}</span>
                      {m === active.model && <span style={{ fontSize: 11 }}>当前</span>}
                    </button>
                  ))}
                </div>
              </div>

              <div className="quick-section">
                <div className="quick-label">思考强度 (reasoning_effort)</div>
                <div className="segmented">
                  {EFFORT_OPTIONS.map((opt) => (
                    <button
                      key={opt.value || 'default'}
                      type="button"
                      disabled={busy}
                      className={`seg-btn${(active.reasoning_effort || '') === opt.value ? ' active' : ''}`}
                      onClick={() =>
                        void handleActivate(active.id, { reasoning_effort: opt.value })
                      }
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>
            </>
          )}

          <div className="quick-foot" style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
            {searchSettings !== undefined && (
              <button
                type="button"
                className="quick-model-item"
                style={{ fontSize: 11, padding: '4px 8px' }}
                onClick={() => {
                  setOpen(false);
                  onOpenSettings('search');
                }}
              >
                <span>
                  🔍 当前搜索：{searchLabel}
                </span>
                <span
                  className={`status-dot ${
                    searchSettings?.enabled && searchSettings?.has_api_key ? 'ok' : 'warn'
                  }`}
                />
              </button>
            )}
            <button
              type="button"
              className="btn btn-xs"
              style={{ width: '100%' }}
              onClick={() => {
                setOpen(false);
                onOpenSettings('llm');
              }}
            >
              ⚙ 管理厂商、模型与联网搜索…
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
