// Typed API & SSE client matching novelos/api.py

export interface LLMSettings {
  id: string;
  provider: 'openai_compatible' | 'anthropic' | string;
  base_url: string;
  model: string;
  api_key: string;
  has_api_key: boolean;
  temperature: number;
  max_tokens: number;
  timeout_s: number;
  reasoning_effort: '' | 'low' | 'medium' | 'high' | string;
  updated_at?: string;
}

export interface ConnectionTestResult {
  ok: boolean;
  model: string;
  latency_ms: number;
  detail: string;
  available_models: string[];
  profile?: LLMProfile;
}

export interface LLMProfile {
  id: string;
  name: string;
  provider: 'openai_compatible' | 'anthropic' | string;
  base_url: string;
  api_key: string;
  has_api_key: boolean;
  model: string;
  models: string[];
  temperature: number;
  max_tokens: number;
  timeout_s: number;
  reasoning_effort: '' | 'low' | 'medium' | 'high' | string;
  is_active: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface SearchProviderPreset {
  label: string;
  base_url: string;
  needs_key: boolean;
  description: string;
}

export interface SearchSettings {
  id?: string;
  enabled: boolean;
  provider: 'minimax' | 'deepseek' | 'bocha' | 'tavily' | 'bing_rss' | string;
  base_url: string;
  api_key: string;
  has_api_key: boolean;
  key_source: 'own' | 'inherited' | 'none' | string;
  max_results: number;
  timeout_s: number;
  presets?: Record<string, SearchProviderPreset>;
}

export interface SearchTestResult {
  ok: boolean;
  provider: string;
  key_source: string;
  latency_ms: number;
  count: number;
  sample_titles: string[];
  detail: string;
}

export interface WebSearchSource {
  title: string;
  url: string;
  snippet?: string;
  published_at?: string;
  provider?: string;
}

export interface HealthResponse {
  status: string;
  version: string;
  books: number;
  model: string;
  has_api_key: boolean;
  project_root?: string;
  python_exe?: string;
  db_path?: string;
}

export interface CallMetrics {
  model: string;
  duration_ms: number;
  ttft_ms: number;
  tokens_per_sec: number;
  gen_tokens_per_sec: number;
  prompt_tokens: number;
  completion_tokens: number;
  reasoning_tokens: number;
  total_tokens: number;
}

export interface UsageLogEntry {
  id: string;
  book_id: string | null;
  chapter_id: string | null;
  task: string;
  model: string;
  prompt_tokens: number;
  completion_tokens: number;
  reasoning_tokens: number;
  duration_ms: number;
  ttft_ms: number;
  tokens_per_sec: number;
  created_at: string;
}

export interface BookUsageSummary {
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  reasoning_tokens: number;
  total_duration_ms: number;
  total_tokens: number;
  avg_tokens_per_sec: number;
  recent: UsageLogEntry[];
}

export interface Book {
  id: string;
  title: string;
  genre: string;
  premise: string;
  writing_rules: string;
  style_sample: string;
  pov: string;
  target_chapter_words: number;
  daily_word_goal?: number;
  chapter_count?: number;
  total_words?: number;
  created_at: string;
  updated_at: string;
}

export interface FindMatchItem {
  field: 'content' | 'title' | string;
  start: number;
  end: number;
  match: string;
  before: string;
  after: string;
}

export interface FindChapterGroup {
  chapter_id: string;
  chapter_no: number;
  title: string;
  match_count: number;
  matches: FindMatchItem[];
}

export interface FindInBookResult {
  book_id: string;
  query: string;
  case_sensitive: boolean;
  use_regex: boolean;
  include_titles: boolean;
  total_matches: number;
  matched_chapters: number;
  chapters: FindChapterGroup[];
}

export interface ReplaceInBookResult {
  book_id: string;
  dry_run: boolean;
  total_replacements: number;
  updated_chapters: number;
  backup_filename?: string;
  chapters: Array<{
    chapter_id: string;
    chapter_no: number;
    title: string;
    replacements: number;
  }>;
}

export interface DailyWritingPoint {
  date: string;
  words_added: number;
  words_deleted: number;
  net_words: number;
  edits_count: number;
}

export interface WritingStats {
  book_id: string | null;
  days: number;
  daily_word_goal: number;
  total_words: number;
  chapter_count: number;
  completed_chapters: number;
  today_words_added: number;
  today_net_words: number;
  today_edits: number;
  today_progress_pct: number;
  period_words_added: number;
  streak_days: number;
  daily: DailyWritingPoint[];
}

export interface BackupEntry {
  filename: string;
  path: string;
  size_bytes: number;
  tag: string;
  created_at: string;
}

export interface BootstrapMemoryResult {
  book_id: string;
  scanned_chapters: number[];
  applied: {
    book_fields_updated: number;
    characters: number;
    lore: number;
    threads: number;
    chapter_summaries: number;
  };
  overview: BookOverview;
  metrics?: CallMetrics;
  duration_ms?: number;
}

export interface Character {
  id: string;
  book_id: string;
  name: string;
  role: string;
  profile: string;
  voice: string;
  secrets: string;
  relationships: string;
  current_state: string;
  always_include: number;
  created_at: string;
  updated_at: string;
}

export interface LoreEntry {
  id: string;
  book_id: string;
  category: 'world_rule' | 'location' | 'faction' | 'item' | 'timeline' | string;
  title: string;
  content: string;
  keywords: string;
  always_include: number;
  created_at: string;
  updated_at: string;
}

export interface PlotThread {
  id: string;
  book_id: string;
  title: string;
  kind: 'foreshadow' | 'main_plot' | 'subplot' | 'debt' | string;
  status: 'open' | 'escalated' | 'resolved' | 'dropped' | string;
  description: string;
  introduced_chapter: number | null;
  payoff_plan: string;
  created_at: string;
  updated_at: string;
}

export interface Volume {
  id: string;
  book_id: string;
  volume_no: number;
  title: string;
  summary: string;
  goal: string;
  chapter_count?: number;
  word_count?: number;
  created_at: string;
  updated_at: string;
}

export interface ChapterSummary {
  id: string;
  book_id: string;
  volume_id?: string | null;
  chapter_no: number;
  title: string;
  outline: string;
  summary: string;
  timeline_marker: string;
  word_count: number;
  status: 'outline' | 'draft' | 'revised' | 'done' | string;
  created_at: string;
  updated_at: string;
}

export interface Chapter extends ChapterSummary {
  content: string;
}

export interface ChapterVersion {
  id: string;
  chapter_id: string;
  content: string;
  word_count: number;
  source: string;
  note: string;
  created_at: string;
}

export interface BookOverview {
  book: Book;
  volumes?: Volume[];
  characters: Character[];
  lore: LoreEntry[];
  threads: PlotThread[];
  chapters: ChapterSummary[];
}

export interface ImportPreviewChapter {
  chapter_no: number;
  title: string;
  word_count: number;
  volume_index: number | null;
  excerpt: string;
}

export interface ImportPreviewResult {
  title: string;
  premise: string;
  volumes: Array<{ volume_no: number; title: string }>;
  chapter_count: number;
  total_words: number;
  chapters: ImportPreviewChapter[];
  warnings: string[];
}

export interface ImportBookResult {
  book: Book;
  volumes: Volume[];
  chapters: ChapterSummary[];
  imported_chapters: number;
  total_words: number;
}

export interface SearchChapterHit {
  chapter_id: string;
  chapter_no: number;
  title: string;
  snippet: string;
}

export interface SearchResult {
  chapters: SearchChapterHit[];
  characters: Character[];
  lore: LoreEntry[];
  threads: PlotThread[];
}

export interface BriefResponse {
  book_id: string;
  chapter_id: string;
  chapter_no: number;
  brief_markdown: string;
  stats: {
    char_count: number;
    trimmed: boolean;
    character_count: number;
    lore_count: number;
    thread_count: number;
    recent_summary_count: number;
    older_summary_count: number;
    volume_summary_count?: number;
    recalled_passage_count: number;
    unextracted_chapter_count?: number;
    overdue_thread_count?: number;
    temporal_state_applied?: number;
    has_previous_tail: boolean;
    previous_chapter_no: number | null;
  };
  selected_characters: string[];
  selected_lore: string[];
  active_threads: string[];
}

export interface CraftClicheHit {
  phrase: string;
  category: string;
  count: number;
  snippet: string;
}

export interface CraftPatternAlert {
  label: string;
  count: number;
  per_1k: number;
  tip: string;
}

export interface CraftOverdueThread {
  id: string;
  title: string;
  kind: string;
  status: string;
  introduced_chapter: number;
  chapters_open: number;
}

export interface CraftReport {
  status: 'ok' | 'empty' | string;
  book_id?: string;
  chapter_id?: string;
  chapter_no?: number;
  word_count: number;
  target_words: number;
  length_ratio: number;
  length_status: 'empty' | 'short' | 'ok' | 'long' | string;
  craft_score: number;
  paragraph_count: number;
  avg_paragraph_chars: number;
  dialogue_ratio: number;
  short_narrative_ratio: number;
  max_consecutive_short_narrative: number;
  exclamation_count?: number;
  exclamation_per_1k?: number;
  double_exclamation_count?: number;
  markdown_hits?: Array<{ kind: string; text: string; snippet: string }>;
  markdown_hit_count?: number;
  duplicate_phrase_hits?: Array<{ phrase: string; snippet: string }>;
  tic_alerts?: Array<{ word: string; count: number; per_1k: number; snippet: string }>;
  traditional_hits?: Array<{ char: string; count: number; snippet: string }>;
  cliche_hits: CraftClicheHit[];
  pattern_alerts: CraftPatternAlert[];
  characters_present: string[];
  missing_outline_characters: string[];
  overdue_threads: CraftOverdueThread[];
  alerts: string[];
}

export interface BookCraftAudit {
  book_id: string;
  book_title: string;
  target_chapter_words: number;
  chapter_count: number;
  prose_chapter_count: number;
  draft_only_count: number;
  critiqued_chapter_count: number;
  avg_craft_score: number;
  min_craft_score: number;
  total_words: number;
  avg_chapter_words: number;
  total_markdown_leaks: number;
  markdown_leak_chapters: number;
  total_duplicate_glitches: number;
  total_traditional_glitches: number;
  high_exclamation_chapters: number;
  cross_chapter_tics: Array<{ word: string; count: number; per_chapter: number }>;
  volume_drift: Array<{
    volume_id: string | null;
    volume_no: number;
    title: string;
    chapter_count: number;
    avg_words: number;
    avg_craft_score: number;
    avg_exclamations: number;
    markdown_leak_chapters: number;
  }>;
  drift_warnings: string[];
  flagged_chapters: Array<{
    chapter_id: string;
    chapter_no: number;
    title: string;
    word_count: number;
    status: string;
    craft_score: number;
    markdown_count: number;
    exclamation_count: number;
    top_alerts: string[];
  }>;
}

export interface CritiqueAiFluffItem {
  quote: string;
  issue: string;
  rewrite_example: string;
}

export interface CritiqueResult {
  overall_verdict?: string;
  opening_hook?: { score?: string; comment?: string };
  ai_smell_and_fluff?: CritiqueAiFluffItem[];
  character_and_continuity?: { issues?: string[]; highlights?: string[] };
  pacing_and_ending_hook?: { score?: string; comment?: string };
  top_3_fixes?: string[];
}

export interface CritiqueRecord {
  id: string;
  book_id: string;
  chapter_id: string;
  focus: string;
  model: string;
  critique: CritiqueResult;
  created_at: string;
}

export interface MemoryPayload {
  summary?: string;
  timeline_marker?: string;
  character_updates?: Array<{ name: string; current_state: string; reason?: string }>;
  new_characters?: Array<{
    name: string;
    role?: string;
    profile?: string;
    voice?: string;
    current_state?: string;
  }>;
  thread_updates?: Array<{
    title: string;
    action?: string;
    kind?: string;
    description?: string;
    payoff_plan?: string;
  }>;
  lore_updates?: Array<{
    category?: string;
    title: string;
    content?: string;
    keywords?: string;
  }>;
}

export interface MemorySelection {
  summary?: boolean;
  timeline_marker?: boolean;
  character_updates?: number[];
  new_characters?: number[];
  thread_updates?: number[];
  lore_updates?: number[];
}

export interface MemoryProposal {
  id: string;
  book_id: string;
  chapter_id: string;
  payload_json: string;
  payload: MemoryPayload;
  status: 'pending' | 'applied' | 'dismissed' | string;
  created_at: string;
  applied_at?: string | null;
}

export interface TrendTopic {
  id: string;
  platform: string;
  category: string;
  title: string;
  golden_finger?: string;
  genre?: string;
  tags: string;
  heat_score: number;
  hook_formula: string;
  pitfalls: string;
  sample_idea: string;
  source: 'curated' | 'live_rss' | 'agent' | 'user' | string;
  source_url: string;
  published_at: string;
  pinned: number;
  created_at: string;
  updated_at: string;
}

export interface TrendPitch {
  title: string;
  golden_finger?: string;
  genre: string;
  target_platform: string;
  one_line_hook: string;
  golden_three_chapters: string;
  differentiation: string;
  style_hint: string;
  brainstorm_idea: string;
}

export interface TrendRefreshResult {
  mode: 'rss_only' | 'rss_ai' | string;
  custom_query?: string;
  batch_index?: number;
  search_provider?: string;
  search_note?: string;
  search_sources?: WebSearchSource[];
  fetched_count: number;
  saved: TrendTopic[];
  errors: string[];
  duration_ms?: number;
  metrics?: CallMetrics | null;
}

export interface TrendDerivative {
  platform: string;
  category: string;
  golden_finger?: string;
  genre?: string;
  title: string;
  tags: string;
  twist_mechanic: string;
  hook_formula: string;
  pitfalls: string;
  sample_idea: string;
}

export interface TrendExpandResult {
  seed_label: string;
  expand_mode?: 'both' | 'keep_gf' | 'keep_genre';
  derivatives: TrendDerivative[];
  search_provider?: string;
  search_note?: string;
  search_sources?: WebSearchSource[];
  duration_ms?: number;
  metrics?: CallMetrics | null;
}

export interface TrendMashupResult {
  pitches: TrendPitch[];
  search_provider?: string;
  search_note?: string;
  search_sources?: WebSearchSource[];
  duration_ms?: number;
  metrics?: CallMetrics | null;
}

export interface BrainstormPrefill {
  idea: string;
  genre?: string;
  styleHint?: string;
}

export type StreamEvent =
  | { type: 'meta'; brief_stats?: BriefResponse['stats']; model?: string }
  | { type: 'stage'; stage: string; message: string }
  | { type: 'thinking'; text: string }
  | { type: 'delta'; text: string }
  | {
      type: 'done';
      result?: unknown;
      chapter?: Chapter;
      text?: string;
      rewritten_text?: string;
      thinking?: string;
      duration_ms?: number;
      metrics?: CallMetrics;
    }
  | { type: 'error'; error: string };

export interface StreamCallOptions {
  onEvent?: (ev: StreamEvent) => void;
  signal?: AbortSignal;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {};
  if (init?.body) {
    headers['Content-Type'] = 'application/json';
  }
  const resp = await fetch(path, {
    ...init,
    headers: { ...headers, ...(init?.headers as Record<string, string> | undefined) },
  });
  if (!resp.ok) {
    let message = `HTTP ${resp.status}`;
    try {
      const data = (await resp.json()) as { detail?: string; error?: string };
      message = data.detail || data.error || message;
    } catch {
      const text = await resp.text().catch(() => '');
      if (text) message = text.slice(0, 200);
    }
    throw new Error(message);
  }
  return (await resp.json()) as T;
}

export async function streamPost(
  path: string,
  body: unknown,
  onEvent: (ev: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const resp = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body ?? {}),
    signal,
  });
  if (!resp.ok) {
    let message = `HTTP ${resp.status}`;
    try {
      const data = (await resp.json()) as { detail?: string; error?: string };
      message = data.detail || data.error || message;
    } catch {
      const text = await resp.text().catch(() => '');
      if (text) message = text.slice(0, 200);
    }
    throw new Error(message);
  }
  if (!resp.body) {
    throw new Error('当前环境不支持流式响应');
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  const flushBlock = (block: string) => {
    const lines = block.split('\n');
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line.startsWith('data:')) continue;
      const payload = line.slice(5).trim();
      if (!payload) continue;
      try {
        const parsed = JSON.parse(payload) as StreamEvent;
        onEvent(parsed);
      } catch {
        // Ignore malformed SSE chunk.
      }
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
    const parts = buffer.split('\n\n');
    buffer = parts.pop() ?? '';
    for (const part of parts) {
      if (part.trim()) flushBlock(part);
    }
  }
  if (buffer.trim()) {
    flushBlock(buffer);
  }
}

export async function streamOrJsonPost<T>(
  path: string,
  body: unknown,
  opts?: StreamCallOptions,
): Promise<T> {
  const resp = await fetch(path, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: opts?.onEvent ? 'text/event-stream, application/json' : 'application/json',
    },
    body: JSON.stringify(body ?? {}),
    signal: opts?.signal,
  });
  if (!resp.ok) {
    let message = `HTTP ${resp.status}`;
    try {
      const data = (await resp.json()) as { detail?: string; error?: string };
      message = data.detail || data.error || message;
    } catch {
      const text = await resp.text().catch(() => '');
      if (text) message = text.slice(0, 200);
    }
    throw new Error(message);
  }
  const contentType = (resp.headers.get('content-type') || '').toLowerCase();
  if (!contentType.includes('text/event-stream') || !resp.body) {
    return (await resp.json()) as T;
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  let resolved: T | null = null;
  let streamError: string | null = null;

  const flushBlock = (block: string) => {
    for (const rawLine of block.split('\n')) {
      const line = rawLine.trim();
      if (!line.startsWith('data:')) continue;
      const payload = line.slice(5).trim();
      if (!payload) continue;
      try {
        const parsed = JSON.parse(payload) as StreamEvent;
        opts?.onEvent?.(parsed);
        if (parsed.type === 'error') {
          streamError = parsed.error || '流式请求失败';
        } else if (parsed.type === 'done') {
          resolved = ((parsed.result !== undefined ? parsed.result : parsed) as T);
        }
      } catch {
        // Ignore malformed SSE chunk.
      }
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
    const parts = buffer.split('\n\n');
    buffer = parts.pop() ?? '';
    for (const part of parts) {
      if (part.trim()) flushBlock(part);
    }
  }
  if (buffer.trim()) {
    flushBlock(buffer);
  }
  if (streamError) {
    throw new Error(streamError);
  }
  if (resolved === null) {
    throw new Error('流意外结束，未收到完整结果');
  }
  return resolved;
}

export const api = {
  health: () => requestJson<HealthResponse>('/api/health'),
  getGlobalUsage: () => requestJson<BookUsageSummary>('/api/usage'),
  getSettings: () => requestJson<LLMSettings>('/api/settings'),
  updateSettings: (patch: Partial<LLMSettings>) =>
    requestJson<LLMSettings>('/api/settings', { method: 'PUT', body: JSON.stringify(patch) }),
  testSettings: () => requestJson<ConnectionTestResult>('/api/settings/test', { method: 'POST' }),

  listProfiles: () => requestJson<LLMProfile[]>('/api/llm/profiles'),
  createProfile: (payload: Partial<LLMProfile>) =>
    requestJson<LLMProfile>('/api/llm/profiles', { method: 'POST', body: JSON.stringify(payload) }),
  updateProfile: (profileId: string, patch: Partial<LLMProfile>) =>
    requestJson<LLMProfile>(`/api/llm/profiles/${profileId}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  activateProfile: (
    profileId: string,
    payload?: { model?: string; reasoning_effort?: string },
  ) =>
    requestJson<LLMProfile>(`/api/llm/profiles/${profileId}/activate`, {
      method: 'POST',
      body: JSON.stringify(payload ?? {}),
    }),
  testProfile: (profileId: string) =>
    requestJson<ConnectionTestResult>(`/api/llm/profiles/${profileId}/test`, { method: 'POST' }),
  deleteProfile: (profileId: string) =>
    requestJson<{ ok: boolean }>(`/api/llm/profiles/${profileId}`, { method: 'DELETE' }),

  getSearchSettings: () => requestJson<SearchSettings>('/api/search/settings'),
  updateSearchSettings: (patch: Partial<SearchSettings>) =>
    requestJson<SearchSettings>('/api/search/settings', {
      method: 'PUT',
      body: JSON.stringify(patch),
    }),
  testSearchSettings: (query = '2026 男频网文 爆款题材') =>
    requestJson<SearchTestResult>('/api/search/test', {
      method: 'POST',
      body: JSON.stringify({ query }),
    }),

  listTrends: (params?: { platform?: string; source?: string; search?: string }) => {
    const qs = new URLSearchParams();
    if (params?.platform) qs.set('platform', params.platform);
    if (params?.source) qs.set('source', params.source);
    if (params?.search) qs.set('search', params.search);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return requestJson<TrendTopic[]>(`/api/trends${suffix}`);
  },
  createTrend: (payload: Partial<TrendTopic>) =>
    requestJson<TrendTopic>('/api/trends', { method: 'POST', body: JSON.stringify(payload) }),
  updateTrend: (trendId: string, patch: Partial<TrendTopic>) =>
    requestJson<TrendTopic>(`/api/trends/${trendId}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteTrend: (trendId: string) =>
    requestJson<{ ok: boolean }>(`/api/trends/${trendId}`, { method: 'DELETE' }),
  clearTrends: (source = 'live_rss', keepPinned = true) =>
    requestJson<{ deleted: number }>('/api/trends/clear', {
      method: 'POST',
      body: JSON.stringify({ source, keep_pinned: keepPinned }),
    }),
  refreshTrends: (
    payload: {
      platforms?: string[];
      custom_query?: string;
      synthesize?: boolean;
      batch_index?: number;
      exclude_titles?: string[];
    },
    opts?: StreamCallOptions,
  ) => streamOrJsonPost<TrendRefreshResult>('/api/trends/refresh', payload, opts),
  expandTrends: (
    payload: {
      trend_id?: string;
      expand_mode?: 'both' | 'keep_gf' | 'keep_genre';
      seed_golden_finger?: string;
      seed_genre?: string;
      seed_keyword?: string;
      seed_title?: string;
      seed_hook?: string;
      platform?: string;
      direction?: string;
      use_web_search?: boolean;
      exclude_titles?: string[];
    },
    opts?: StreamCallOptions,
  ) => streamOrJsonPost<TrendExpandResult>('/api/trends/expand', payload, opts),
  mashupTrends: (
    payload: {
      platform: string;
      selected_ids: string[];
      tags: string[];
      user_idea: string;
      use_web_search?: boolean;
      exclude_titles?: string[];
    },
    opts?: StreamCallOptions,
  ) => streamOrJsonPost<TrendMashupResult>('/api/trends/mashup', payload, opts),

  listBooks: () => requestJson<Book[]>('/api/books'),
  createBook: (payload: Partial<Book>) =>
    requestJson<Book>('/api/books', { method: 'POST', body: JSON.stringify(payload) }),
  previewImport: (payload: { text: string; title?: string }) =>
    requestJson<ImportPreviewResult>('/api/books/import/preview', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  importBook: (payload: {
    text: string;
    title?: string;
    genre?: string;
    pov?: string;
    target_chapter_words?: number;
    book_id?: string;
  }) =>
    requestJson<ImportBookResult>('/api/books/import', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  brainstormBook: (
    payload: {
      idea: string;
      genre?: string;
      style_hint?: string;
      chapter_count?: number;
    },
    opts?: StreamCallOptions,
  ) =>
    streamOrJsonPost<BookOverview & { metrics?: CallMetrics; duration_ms?: number }>(
      '/api/books/brainstorm',
      { ...payload, save: true },
      opts,
    ),
  getBook: (bookId: string) => requestJson<BookOverview>(`/api/books/${bookId}`),
  updateBook: (bookId: string, patch: Partial<Book>) =>
    requestJson<Book>(`/api/books/${bookId}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  deleteBook: (bookId: string) =>
    requestJson<{ ok: boolean }>(`/api/books/${bookId}`, { method: 'DELETE' }),
  getBookUsage: (bookId: string) => requestJson<BookUsageSummary>(`/api/books/${bookId}/usage`),
  searchBook: (bookId: string, q: string) =>
    requestJson<SearchResult>(`/api/books/${bookId}/search?q=${encodeURIComponent(q)}&limit=12`),
  findInBook: (
    bookId: string,
    params: { q: string; case_sensitive?: boolean; use_regex?: boolean; include_titles?: boolean },
  ) => {
    const qs = new URLSearchParams({
      q: params.q,
      case_sensitive: String(params.case_sensitive ?? true),
      use_regex: String(params.use_regex ?? false),
      include_titles: String(params.include_titles ?? false),
    });
    return requestJson<FindInBookResult>(`/api/books/${bookId}/find?${qs.toString()}`);
  },
  replaceInBook: (
    bookId: string,
    payload: {
      find_text: string;
      replace_text: string;
      case_sensitive?: boolean;
      use_regex?: boolean;
      include_titles?: boolean;
      chapter_ids?: string[];
      dry_run?: boolean;
    },
  ) =>
    requestJson<ReplaceInBookResult>(`/api/books/${bookId}/replace`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getBookStats: (bookId: string, days = 30) =>
    requestJson<WritingStats>(`/api/books/${bookId}/stats?days=${days}`),
  getBookCraftAudit: (bookId: string) =>
    requestJson<BookCraftAudit>(`/api/books/${bookId}/craft-audit`),
  getGlobalStats: (days = 30) => requestJson<WritingStats>(`/api/stats?days=${days}`),
  listBackups: () => requestJson<{ backups: BackupEntry[] }>('/api/backups'),
  createBackup: (tag = 'manual') =>
    requestJson<BackupEntry & { pruned?: number }>('/api/backups', {
      method: 'POST',
      body: JSON.stringify({ tag }),
    }),
  bootstrapBookMemory: (
    bookId: string,
    payload: { max_chapters?: number; overwrite_book_meta?: boolean } = {},
    opts?: StreamCallOptions,
  ) => streamOrJsonPost<BootstrapMemoryResult>(`/api/books/${bookId}/bootstrap-memory`, payload, opts),
  exportUrl: (bookId: string, format: 'md' | 'txt' | 'json' | 'docx') =>
    `/api/books/${bookId}/export?format=${format}`,

  listVolumes: (bookId: string) => requestJson<Volume[]>(`/api/books/${bookId}/volumes`),
  createVolume: (bookId: string, payload: Partial<Volume>) =>
    requestJson<Volume>(`/api/books/${bookId}/volumes`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateVolume: (volumeId: string, patch: Partial<Volume>) =>
    requestJson<Volume>(`/api/volumes/${volumeId}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteVolume: (volumeId: string) =>
    requestJson<{ ok: boolean }>(`/api/volumes/${volumeId}`, { method: 'DELETE' }),
  summarizeVolume: (volumeId: string, opts?: StreamCallOptions) =>
    streamOrJsonPost<{ volume: Volume; metrics?: CallMetrics; duration_ms?: number }>(
      `/api/volumes/${volumeId}/summarize`,
      {},
      opts,
    ),

  createCharacter: (bookId: string, payload: Partial<Character>) =>
    requestJson<Character>(`/api/books/${bookId}/characters`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateCharacter: (charId: string, patch: Partial<Character>) =>
    requestJson<Character>(`/api/characters/${charId}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteCharacter: (charId: string) =>
    requestJson<{ ok: boolean }>(`/api/characters/${charId}`, { method: 'DELETE' }),

  createLore: (bookId: string, payload: Partial<LoreEntry>) =>
    requestJson<LoreEntry>(`/api/books/${bookId}/lore`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateLore: (loreId: string, patch: Partial<LoreEntry>) =>
    requestJson<LoreEntry>(`/api/lore/${loreId}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteLore: (loreId: string) =>
    requestJson<{ ok: boolean }>(`/api/lore/${loreId}`, { method: 'DELETE' }),

  createThread: (bookId: string, payload: Partial<PlotThread>) =>
    requestJson<PlotThread>(`/api/books/${bookId}/threads`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateThread: (threadId: string, patch: Partial<PlotThread>) =>
    requestJson<PlotThread>(`/api/threads/${threadId}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteThread: (threadId: string) =>
    requestJson<{ ok: boolean }>(`/api/threads/${threadId}`, { method: 'DELETE' }),

  createChapter: (bookId: string, payload: Partial<Chapter>) =>
    requestJson<Chapter>(`/api/books/${bookId}/chapters`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  reorderChapters: (bookId: string, chapterIds: string[]) =>
    requestJson<ChapterSummary[]>(`/api/books/${bookId}/chapters/reorder`, {
      method: 'POST',
      body: JSON.stringify({ chapter_ids: chapterIds }),
    }),
  insertChapter: (
    bookId: string,
    payload: { after_chapter_no: number; title?: string; volume_id?: string | null },
  ) =>
    requestJson<Chapter>(`/api/books/${bookId}/chapters/insert`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  planChaptersBatch: (
    bookId: string,
    payload: { count: number; direction?: string },
    opts?: StreamCallOptions,
  ) =>
    streamOrJsonPost<{ chapters: Chapter[]; metrics?: CallMetrics; duration_ms?: number }>(
      `/api/books/${bookId}/plan-batch`,
      payload,
      opts,
    ),
  getChapter: (chapterId: string) => requestJson<Chapter>(`/api/chapters/${chapterId}`),
  updateChapter: (
    chapterId: string,
    patch: Partial<Chapter> & { source?: string; note?: string; snapshot_previous?: boolean },
  ) =>
    requestJson<Chapter>(`/api/chapters/${chapterId}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteChapter: (chapterId: string) =>
    requestJson<{ ok: boolean }>(`/api/chapters/${chapterId}`, { method: 'DELETE' }),
  listVersions: (chapterId: string) =>
    requestJson<ChapterVersion[]>(`/api/chapters/${chapterId}/versions`),
  restoreVersion: (chapterId: string, versionId: string) =>
    requestJson<Chapter>(`/api/chapters/${chapterId}/versions/${versionId}/restore`, {
      method: 'POST',
    }),
  getBrief: (chapterId: string, includeCurrentDraft = false) =>
    requestJson<BriefResponse>(
      `/api/chapters/${chapterId}/brief?include_current_draft=${includeCurrentDraft}`,
    ),
  getChapterCraft: (chapterId: string) =>
    requestJson<CraftReport>(`/api/chapters/${chapterId}/craft`),
  listCritiques: (chapterId: string, limit = 10) =>
    requestJson<CritiqueRecord[]>(`/api/chapters/${chapterId}/critiques?limit=${limit}`),

  listProposals: (chapterId: string) =>
    requestJson<MemoryProposal[]>(`/api/chapters/${chapterId}/memory/proposals`),
  applyProposal: (proposalId: string, selection?: MemorySelection) =>
    requestJson<{ proposal: MemoryProposal; applied: Record<string, number | boolean> }>(
      `/api/memory/proposals/${proposalId}/apply`,
      { method: 'POST', body: JSON.stringify(selection ? { selection } : {}) },
    ),
  dismissProposal: (proposalId: string) =>
    requestJson<MemoryProposal>(`/api/memory/proposals/${proposalId}/dismiss`, { method: 'POST' }),
  extractMemory: (chapterId: string, opts?: StreamCallOptions) =>
    streamOrJsonPost<{
      mode: string;
      proposal: MemoryProposal;
      metrics?: CallMetrics;
      duration_ms?: number;
    }>(`/api/chapters/${chapterId}/memory/extract`, {}, opts),

  planChapter: (chapterId: string, direction = '', opts?: StreamCallOptions) =>
    streamOrJsonPost<{ chapter: Chapter; metrics?: CallMetrics; duration_ms?: number }>(
      `/api/chapters/${chapterId}/plan`,
      { direction },
      opts,
    ),
  critiqueChapter: (chapterId: string, focus = '', opts?: StreamCallOptions) =>
    streamOrJsonPost<{
      critique: CritiqueResult;
      critique_record?: CritiqueRecord;
      metrics?: CallMetrics;
      duration_ms?: number;
    }>(`/api/chapters/${chapterId}/critique`, { focus }, opts),
  streamDraft: (
    chapterId: string,
    payload: { instruction?: string; mode: 'full' | 'continue' | 'revise'; target_words?: number },
    onEvent: (ev: StreamEvent) => void,
    signal?: AbortSignal,
  ) => streamPost(`/api/chapters/${chapterId}/draft?stream=true`, payload, onEvent, signal),
  streamRewrite: (
    chapterId: string,
    payload: {
      selection: string;
      before_context: string;
      after_context: string;
      preset: string;
      instruction?: string;
    },
    onEvent: (ev: StreamEvent) => void,
    signal?: AbortSignal,
  ) => streamPost(`/api/chapters/${chapterId}/rewrite?stream=true`, payload, onEvent, signal),
};

export function countWordsClient(text: string): number {
  if (!text) return 0;
  return text.replace(/\s+/g, '').length;
}

export function formatTokens(n: number | undefined | null): string {
  const val = Number(n || 0);
  if (val >= 10000) return `${(val / 1000).toFixed(1)}k`;
  return val.toLocaleString('zh-CN');
}

export function formatDuration(ms: number | undefined | null): string {
  const val = Number(ms || 0);
  if (val < 1000) return `${val}ms`;
  if (val < 60000) return `${(val / 1000).toFixed(1)}s`;
  const m = Math.floor(val / 60000);
  const s = ((val % 60000) / 1000).toFixed(0);
  return `${m}m${s}s`;
}

export function formatShortTime(iso: string | undefined | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 16);
  return d.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export const CHAPTER_STATUS_LABEL: Record<string, string> = {
  outline: '细纲',
  draft: '草稿',
  revised: '精修',
  done: '定稿',
};

export const LORE_CATEGORY_LABEL: Record<string, string> = {
  world_rule: '规则',
  location: '地点',
  faction: '势力',
  item: '器物',
  timeline: '时间线',
};

export const SEARCH_PROVIDER_LABEL: Record<string, string> = {
  minimax: 'MiniMax WebSearch',
  deepseek: 'DeepSeek WebSearch',
  bocha: '博查 Bocha',
  tavily: 'Tavily',
  bing_rss: 'Bing 新闻 RSS',
};

export const VERSION_SOURCE_LABEL: Record<string, string> = {
  manual: '手动保存',
  ai_draft: 'AI起草',
  ai_revise: 'AI定向改稿',
  ai_rewrite: 'AI划词改写',
  agent_write: 'Agent写入',
  agent_patch: 'Agent微调',
  batch_replace: '全书批量替换',
  restore: '版本恢复',
};

export function taskLabel(task: string): string {
  if (task === 'brainstorm') return 'AI 开新书';
  if (task === 'plan') return '单章细纲';
  if (task === 'plan_batch') return '批量规划';
  if (task === 'draft') return '起草全章';
  if (task === 'continue') return '无缝续写';
  if (task === 'revise') return '定向改稿';
  if (task === 'critique') return '毒舌审读';
  if (task === 'memory_extract') return '提炼记忆';
  if (task === 'bootstrap_memory') return 'AI 逆向建档';
  if (task === 'volume_summary') return '分卷摘要';
  if (task === 'trend_mashup') return '选题碰撞';
  if (task === 'trend_refresh') return '联网风向提炼';
  if (task === 'trend_expand') return '题材衍生探索';
  if (task.startsWith('rewrite:')) return `划词改写(${task.slice(8)})`;
  return task;
}
