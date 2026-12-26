import { useEffect, useState } from 'react';
import {
  ConnectionTestResult,
  HealthResponse,
  LLMProfile,
  SearchSettings,
  SearchTestResult,
  api,
} from '../api';

export type SettingsTab = 'llm' | 'search' | 'agent';

interface SettingsModalProps {
  initialTab?: SettingsTab;
  health?: HealthResponse | null;
  profiles: LLMProfile[];
  searchSettings: SearchSettings | null;
  onClose: () => void;
  onProfilesChanged: (profiles: LLMProfile[]) => void;
  onSearchChanged: (s: SearchSettings) => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

const VENDOR_PRESETS: Array<{
  label: string;
  name: string;
  provider: string;
  base_url: string;
  model: string;
  models: string[];
  reasoning_effort: string;
}> = [
  {
    label: '+ MiniMax',
    name: 'MiniMax',
    provider: 'openai_compatible',
    base_url: 'https://api.minimax.cn/v1',
    model: 'MiniMax-M4',
    models: ['MiniMax-M4', 'MiniMax-M3.1-Flash', 'MiniMax-M3', 'MiniMax-M2.7'],
    reasoning_effort: 'low',
  },
  {
    label: '+ DeepSeek',
    name: 'DeepSeek',
    provider: 'openai_compatible',
    base_url: 'https://api.deepseek.com/v1',
    model: 'deepseek-chat',
    models: ['deepseek-chat', 'deepseek-reasoner'],
    reasoning_effort: 'low',
  },
  {
    label: '+ OpenAI',
    name: 'OpenAI',
    provider: 'openai_compatible',
    base_url: 'https://api.openai.com/v1',
    model: 'gpt-4.1',
    models: ['gpt-4.1', 'gpt-4o'],
    reasoning_effort: '',
  },
  {
    label: '+ Anthropic',
    name: 'Anthropic',
    provider: 'anthropic',
    base_url: 'https://api.anthropic.com/v1',
    model: 'claude-sonnet-4-20250514',
    models: ['claude-sonnet-4-20250514'],
    reasoning_effort: '',
  },
];

function buildAgentSnippets(health?: HealthResponse | null) {
  const pyExe = (health?.python_exe || '.venv/Scripts/python.exe').replace(/\\/g, '/');
  const root = (health?.project_root || '').replace(/\\/g, '/').replace(/\/$/, '');
  const cliScript = root ? `${root}/skills/novelos/scripts/novelos_cli.py` : 'skills/novelos/scripts/novelos_cli.py';
  const cwdLine = root ? `,\n      "cwd": ${JSON.stringify(root)}` : '';
  const mcpSnippet = `{
  "mcpServers": {
    "novelos": {
      "command": ${JSON.stringify(pyExe)},
      "args": ["-m", "novelos", "mcp"]${cwdLine}
    }
  }
}`;
  const cliSnippet = `# 查看书架 / 拉取五层写作简报 / 写回正文 / 提交记忆（全程零内置 LLM）
${pyExe} ${cliScript} book list
${pyExe} ${cliScript} chapter brief 1 --book-id <book_id> --raw
${pyExe} ${cliScript} chapter write 1 --book-id <book_id> --content-file ch1.txt
${pyExe} ${cliScript} memory commit 1 --book-id <book_id> --file mem.json --propose`;
  return { mcpSnippet, cliSnippet };
}

const SEARCH_LABELS: Record<string, string> = {
  minimax: 'MiniMax WebSearch',
  deepseek: 'DeepSeek WebSearch',
  bocha: '博查 Bocha',
  tavily: 'Tavily',
  bing_rss: 'Bing 新闻 RSS（免 Key）',
};

export function SettingsModal({
  initialTab = 'llm',
  health,
  profiles,
  searchSettings,
  onClose,
  onProfilesChanged,
  onSearchChanged,
  onNotify,
}: SettingsModalProps) {
  const [tab, setTab] = useState<SettingsTab>(initialTab);
  const [selectedId, setSelectedId] = useState<string | null>(
    () => profiles.find((p) => p.is_active)?.id || profiles[0]?.id || null,
  );
  const [draft, setDraft] = useState<Partial<LLMProfile>>({});
  const [modelsText, setModelsText] = useState('');
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ConnectionTestResult | null>(null);

  // Search form state
  const [searchForm, setSearchForm] = useState<SearchSettings>(
    searchSettings ?? {
      enabled: true,
      provider: 'minimax',
      base_url: 'https://api.minimax.cn/v1/coding_plan/search',
      api_key: '',
      has_api_key: false,
      key_source: 'none',
      max_results: 6,
      timeout_s: 15,
    },
  );
  const [searchTesting, setSearchTesting] = useState(false);
  const [searchSaving, setSearchSaving] = useState(false);
  const [searchResult, setSearchResult] = useState<SearchTestResult | null>(null);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);

  useEffect(() => {
    if (searchSettings) setSearchForm(searchSettings);
  }, [searchSettings]);

  useEffect(() => {
    const found = profiles.find((p) => p.id === selectedId);
    if (found) {
      setDraft(found);
      setModelsText((found.models || []).join(', '));
    } else if (profiles.length > 0 && selectedId !== '__new__') {
      const first = profiles.find((p) => p.is_active) || profiles[0];
      setSelectedId(first.id);
      setDraft(first);
      setModelsText((first.models || []).join(', '));
    }
  }, [profiles, selectedId]);

  const selectProfile = (p: LLMProfile) => {
    setSelectedId(p.id);
    setDraft(p);
    setModelsText((p.models || []).join(', '));
    setTestResult(null);
  };

  const startPreset = (preset: (typeof VENDOR_PRESETS)[number]) => {
    setSelectedId('__new__');
    setDraft({
      name: preset.name,
      provider: preset.provider,
      base_url: preset.base_url,
      api_key: '',
      model: preset.model,
      models: preset.models,
      temperature: 0.85,
      max_tokens: 16384,
      timeout_s: 300,
      reasoning_effort: preset.reasoning_effort,
      is_active: false,
    });
    setModelsText(preset.models.join(', '));
    setTestResult(null);
  };

  const parseModelsText = () =>
    modelsText
      .replace(/，/g, ',')
      .split(/[\n,]/)
      .map((s) => s.trim())
      .filter(Boolean);

  const handleSaveProfile = async (): Promise<LLMProfile | null> => {
    setSaving(true);
    try {
      const payload: Partial<LLMProfile> = {
        name: (draft.name || '').trim(),
        provider: draft.provider || 'openai_compatible',
        base_url: (draft.base_url || '').trim(),
        api_key: draft.api_key ?? '',
        model: (draft.model || '').trim(),
        models: parseModelsText(),
        temperature: Number(draft.temperature ?? 0.85),
        max_tokens: Number(draft.max_tokens ?? 16384),
        timeout_s: Number(draft.timeout_s ?? 300),
        reasoning_effort: draft.reasoning_effort ?? 'low',
      };
      const saved =
        selectedId && selectedId !== '__new__'
          ? await api.updateProfile(selectedId, payload)
          : await api.createProfile(payload);
      const list = await api.listProfiles();
      onProfilesChanged(list);
      setSelectedId(saved.id);
      setDraft(saved);
      setModelsText((saved.models || []).join(', '));
      onNotify(`已保存厂商「${saved.name}」`);
      return saved;
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败', true);
      return null;
    } finally {
      setSaving(false);
    }
  };

  const handleTestProfile = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const saved = await handleSaveProfile();
      if (!saved) return;
      const res = await api.testProfile(saved.id);
      setTestResult(res);
      if (res.profile) {
        setDraft(res.profile);
        setModelsText((res.profile.models || []).join(', '));
      }
      const list = await api.listProfiles();
      onProfilesChanged(list);
    } catch (err) {
      setTestResult({
        ok: false,
        model: draft.model || '',
        latency_ms: 0,
        detail: err instanceof Error ? err.message : '测试失败',
        available_models: [],
      });
    } finally {
      setTesting(false);
    }
  };

  const handleActivateSelected = async () => {
    if (!selectedId || selectedId === '__new__') return;
    try {
      await api.activateProfile(selectedId);
      const list = await api.listProfiles();
      onProfilesChanged(list);
      onNotify(`已启用厂商「${draft.name}」`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '切换失败', true);
    }
  };

  const handleDeleteSelected = async () => {
    if (!selectedId || selectedId === '__new__') return;
    if (!window.confirm(`确定删除厂商「${draft.name}」？`)) return;
    try {
      await api.deleteProfile(selectedId);
      const list = await api.listProfiles();
      onProfilesChanged(list);
      setSelectedId(list[0]?.id || null);
      onNotify('已删除厂商配置');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '删除失败', true);
    }
  };

  const handleSaveSearch = async (): Promise<SearchSettings | null> => {
    setSearchSaving(true);
    try {
      const updated = await api.updateSearchSettings({
        enabled: searchForm.enabled,
        provider: searchForm.provider,
        base_url: searchForm.base_url,
        api_key: searchForm.api_key,
        max_results: Number(searchForm.max_results),
        timeout_s: Number(searchForm.timeout_s),
      });
      setSearchForm(updated);
      onSearchChanged(updated);
      onNotify('联网搜索设置已保存');
      return updated;
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败', true);
      return null;
    } finally {
      setSearchSaving(false);
    }
  };

  const handleTestSearch = async () => {
    setSearchTesting(true);
    setSearchResult(null);
    try {
      const saved = await handleSaveSearch();
      if (!saved) return;
      const res = await api.testSearchSettings();
      setSearchResult(res);
    } catch (err) {
      setSearchResult({
        ok: false,
        provider: searchForm.provider,
        key_source: searchForm.key_source,
        latency_ms: 0,
        count: 0,
        sample_titles: [],
        detail: err instanceof Error ? err.message : '测试失败',
      });
    } finally {
      setSearchTesting(false);
    }
  };

  const copyText = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      onNotify(`已复制 ${label}`);
    } catch {
      onNotify('复制失败，请手动选中复制', true);
    }
  };

  const presets = searchForm.presets || {};
  const activePreset = presets[searchForm.provider];
  const { mcpSnippet, cliSnippet } = buildAgentSnippets(health);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card wide"
        data-testid="settings-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-head">
          <h2>模型厂商、联网搜索与外部 Agent</h2>
          <button type="button" className="btn btn-sm btn-ghost" onClick={onClose}>
            ✕
          </button>
        </div>

        <div className="tabs-bar">
          <button
            type="button"
            className={`tab-btn${tab === 'llm' ? ' active' : ''}`}
            onClick={() => setTab('llm')}
          >
            模型厂商 ({profiles.length})
          </button>
          <button
            type="button"
            className={`tab-btn${tab === 'search' ? ' active' : ''}`}
            onClick={() => setTab('search')}
          >
            联网搜索 (Web Search)
          </button>
          <button
            type="button"
            className={`tab-btn${tab === 'agent' ? ' active' : ''}`}
            onClick={() => setTab('agent')}
          >
            外部 Agent 接入（零内置 LLM）
          </button>
        </div>

        <div className="modal-body">
          {tab === 'llm' ? (
            <div className="settings-split">
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div className="quick-label">已配置厂商</div>
                {profiles.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    className={`chapter-row${selectedId === p.id ? ' active' : ''}`}
                    onClick={() => selectProfile(p)}
                  >
                    <span className={`status-dot ${p.has_api_key ? 'ok' : 'warn'}`} />
                    <div className="chapter-row-main">
                      <div className="chapter-row-title">
                        {p.name} {p.is_active && <span className="pill pill-accent">启用</span>}
                      </div>
                      <div className="chapter-row-meta mono">{p.model}</div>
                    </div>
                  </button>
                ))}
                <div className="quick-label" style={{ marginTop: 8 }}>快速新增厂商</div>
                <div className="chip-group">
                  {VENDOR_PRESETS.map((vp) => (
                    <button
                      key={vp.name}
                      type="button"
                      className="btn btn-xs"
                      onClick={() => startPreset(vp)}
                    >
                      {vp.label}
                    </button>
                  ))}
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div className="form-grid-2">
                  <div className="field">
                    <label htmlFor="prof-name">厂商名称</label>
                    <input
                      id="prof-name"
                      className="input"
                      value={draft.name || ''}
                      onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="llm-provider">协议类型</label>
                    <select
                      id="llm-provider"
                      className="select"
                      value={draft.provider || 'openai_compatible'}
                      onChange={(e) => setDraft({ ...draft, provider: e.target.value })}
                    >
                      <option value="openai_compatible">OpenAI 兼容</option>
                      <option value="anthropic">Anthropic</option>
                    </select>
                  </div>
                </div>

                <div className="field">
                  <label htmlFor="llm-base-url">API Base URL</label>
                  <input
                    id="llm-base-url"
                    className="input mono"
                    value={draft.base_url || ''}
                    onChange={(e) => setDraft({ ...draft, base_url: e.target.value })}
                  />
                </div>

                <div className="form-grid-2">
                  <div className="field">
                    <label htmlFor="llm-model">当前模型名称</label>
                    <input
                      id="llm-model"
                      className="input mono"
                      value={draft.model || ''}
                      onChange={(e) => setDraft({ ...draft, model: e.target.value })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="llm-effort">思考强度 (reasoning_effort)</label>
                    <select
                      id="llm-effort"
                      className="select"
                      value={draft.reasoning_effort ?? 'low'}
                      onChange={(e) => setDraft({ ...draft, reasoning_effort: e.target.value })}
                    >
                      <option value="low">low（推荐）</option>
                      <option value="medium">medium</option>
                      <option value="high">high</option>
                      <option value="">默认</option>
                    </select>
                  </div>
                </div>

                <div className="field">
                  <label htmlFor="llm-models">
                    可选模型清单（悬停右上角快捷切换用，逗号分隔，点下方「测试并拉取模型」自动填充）
                  </label>
                  <input
                    id="llm-models"
                    className="input mono"
                    value={modelsText}
                    onChange={(e) => setModelsText(e.target.value)}
                  />
                </div>

                <div className="field">
                  <label htmlFor="llm-api-key">
                    API Key{' '}
                    {draft.has_api_key ? (
                      <span className="pill pill-ok">已配置密钥</span>
                    ) : (
                      <span className="pill pill-warn">未配置</span>
                    )}
                  </label>
                  <input
                    id="llm-api-key"
                    type="password"
                    className="input mono"
                    placeholder="MiniMax 留空会自动读 secrets.json；其他厂商请填写密钥"
                    value={draft.api_key || ''}
                    onChange={(e) => setDraft({ ...draft, api_key: e.target.value })}
                  />
                </div>

                <div className="form-grid-2">
                  <div className="field">
                    <label htmlFor="llm-temp">Temperature</label>
                    <input
                      id="llm-temp"
                      type="number"
                      step="0.05"
                      min="0.05"
                      max="1"
                      className="input mono"
                      value={draft.temperature ?? 0.85}
                      onChange={(e) => setDraft({ ...draft, temperature: Number(e.target.value) })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="llm-max-tokens">Max Tokens (≥16384)</label>
                    <input
                      id="llm-max-tokens"
                      type="number"
                      step="1024"
                      min="1024"
                      className="input mono"
                      value={draft.max_tokens ?? 16384}
                      onChange={(e) => setDraft({ ...draft, max_tokens: Number(e.target.value) })}
                    />
                  </div>
                </div>

                {testResult && (
                  <div
                    className="metrics-bar"
                    style={{
                      borderColor: testResult.ok ? 'var(--ok)' : 'var(--danger)',
                      background: testResult.ok ? 'var(--ok-soft)' : 'var(--danger-soft)',
                    }}
                  >
                    <div className="metrics-row">
                      <strong style={{ color: testResult.ok ? 'var(--ok)' : 'var(--danger)' }}>
                        {testResult.ok ? '连接成功' : '连接失败'}
                      </strong>
                      <span>{testResult.latency_ms}ms</span>
                      <span>{testResult.detail}</span>
                    </div>
                  </div>
                )}

                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 4 }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => void handleTestProfile()}
                    disabled={testing || saving}
                  >
                    {testing ? '拉取中…' : '测试并拉取模型'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={() => void handleSaveProfile()}
                    disabled={saving || testing}
                  >
                    {saving ? '保存中…' : '保存厂商'}
                  </button>
                  {selectedId && selectedId !== '__new__' && !draft.is_active && (
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => void handleActivateSelected()}
                    >
                      设为当前启用
                    </button>
                  )}
                  {selectedId && selectedId !== '__new__' && profiles.length > 1 && (
                    <button
                      type="button"
                      className="btn btn-sm btn-danger"
                      onClick={() => void handleDeleteSelected()}
                    >
                      删除
                    </button>
                  )}
                </div>
              </div>
            </div>
          ) : tab === 'search' ? (
            <>
              <p style={{ margin: 0, fontSize: 13, lineHeight: 1.6 }} className="muted">
                选题工作台的「联网刷新风向」与「碰撞时联网搜索」会调用此处配置的真实搜索工具（而非模型自身记忆），并标注来源链接。
                MiniMax 和 DeepSeek 留空密钥时会自动复用上方对应厂商的 API Key。
              </p>

              <label style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                <input
                  type="checkbox"
                  checked={searchForm.enabled}
                  onChange={(e) => setSearchForm({ ...searchForm, enabled: e.target.checked })}
                />
                启用联网搜索工具（Web Search）
              </label>

              <div className="field">
                <label htmlFor="search-provider">搜索服务商</label>
                <select
                  id="search-provider"
                  className="select"
                  value={searchForm.provider}
                  onChange={(e) => {
                    const next = e.target.value;
                    const p = presets[next];
                    setSearchForm({
                      ...searchForm,
                      provider: next,
                      base_url: p?.base_url || searchForm.base_url,
                    });
                    setSearchResult(null);
                  }}
                >
                  {Object.entries(SEARCH_LABELS).map(([k, label]) => (
                    <option key={k} value={k}>
                      {label}
                    </option>
                  ))}
                </select>
                {activePreset?.description && (
                  <span className="muted" style={{ fontSize: 12 }}>{activePreset.description}</span>
                )}
              </div>

              <div className="field">
                <label htmlFor="search-base-url">接口地址 (Base URL)</label>
                <input
                  id="search-base-url"
                  className="input mono"
                  value={searchForm.base_url}
                  onChange={(e) => setSearchForm({ ...searchForm, base_url: e.target.value })}
                />
              </div>

              {searchForm.provider !== 'bing_rss' && (
                <div className="field">
                  <label htmlFor="search-api-key">
                    API Key（可选覆盖）{' '}
                    {searchForm.key_source === 'inherited' ? (
                      <span className="pill pill-ok">已自动复用厂商密钥</span>
                    ) : searchForm.key_source === 'own' ? (
                      <span className="pill pill-ok">已使用独立密钥</span>
                    ) : (
                      <span className="pill pill-warn">未配置</span>
                    )}
                  </label>
                  <input
                    id="search-api-key"
                    type="password"
                    className="input mono"
                    placeholder="留空自动复用对应厂商密钥 / 环境变量"
                    value={searchForm.api_key}
                    onChange={(e) => setSearchForm({ ...searchForm, api_key: e.target.value })}
                  />
                </div>
              )}

              <div className="form-grid-2">
                <div className="field">
                  <label htmlFor="search-max-results">单次返回条数</label>
                  <input
                    id="search-max-results"
                    type="number"
                    min={1}
                    max={12}
                    className="input mono"
                    value={searchForm.max_results}
                    onChange={(e) =>
                      setSearchForm({ ...searchForm, max_results: Number(e.target.value) })
                    }
                  />
                </div>
                <div className="field">
                  <label htmlFor="search-timeout">超时（秒）</label>
                  <input
                    id="search-timeout"
                    type="number"
                    min={3}
                    max={60}
                    className="input mono"
                    value={searchForm.timeout_s}
                    onChange={(e) =>
                      setSearchForm({ ...searchForm, timeout_s: Number(e.target.value) })
                    }
                  />
                </div>
              </div>

              {searchResult && (
                <div
                  className="metrics-bar"
                  style={{
                    borderColor: searchResult.ok ? 'var(--ok)' : 'var(--danger)',
                    background: searchResult.ok ? 'var(--ok-soft)' : 'var(--danger-soft)',
                  }}
                >
                  <div className="metrics-row">
                    <strong style={{ color: searchResult.ok ? 'var(--ok)' : 'var(--danger)' }}>
                      {searchResult.ok ? '搜索连通' : '搜索失败'}
                    </strong>
                    <span>{searchResult.latency_ms}ms</span>
                    <span>{searchResult.detail}</span>
                  </div>
                  {searchResult.sample_titles.length > 0 && (
                    <ul style={{ margin: '4px 0 0', paddingLeft: 18, fontSize: 11 }}>
                      {searchResult.sample_titles.map((t, i) => (
                        <li key={i}>{t}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}

              <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => void handleTestSearch()}
                  disabled={searchTesting || searchSaving}
                >
                  {searchTesting ? '搜索测试中…' : '测试联网搜索'}
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  onClick={() => void handleSaveSearch()}
                  disabled={searchSaving || searchTesting}
                >
                  {searchSaving ? '保存中…' : '保存搜索设置'}
                </button>
              </div>
            </>
          ) : (
            <>
              <p style={{ margin: 0, fontSize: 13, lineHeight: 1.65 }}>
                外部 Agent（Claude Code / Antigravity / OpenClaw 等）连接 NovelOS 时，
                <strong>完全使用 Agent 自带的模型来写作与推理</strong>，无需配置本页的 API Key。
                NovelOS 仅作为纯工具层提供 SQLite 设定库、五层简报装配、章节读写补丁、FTS5 检索、记忆提议与选题投喂。
              </p>

              <div className="section-head">
                <span>1. 原生 stdio MCP Server 配置（21 个零 LLM 工具）</span>
                <button
                  type="button"
                  className="btn btn-xs"
                  onClick={() => copyText(mcpSnippet, 'MCP 配置')}
                >
                  复制 JSON
                </button>
              </div>
              <pre className="code-block">{mcpSnippet}</pre>

              <div className="section-head">
                <span>2. 零依赖 CLI / Agent Skill（skills/novelos/SKILL.md）</span>
                <button
                  type="button"
                  className="btn btn-xs"
                  onClick={() => copyText(cliSnippet, 'CLI 示例')}
                >
                  复制命令
                </button>
              </div>
              <pre className="code-block">{cliSnippet}</pre>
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
