import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function sseResponse(events: unknown[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream({
    start(controller) {
      for (const ev of events) {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(ev)}\n\n`));
      }
      controller.close();
    },
  });
  return new Response(body, {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

const SAMPLE_SETTINGS = {
  id: 'default',
  provider: 'openai_compatible',
  base_url: 'https://api.minimax.cn/v1',
  model: 'MiniMax-M4',
  api_key: '***',
  has_api_key: true,
  temperature: 0.85,
  max_tokens: 16384,
  timeout_s: 300,
  reasoning_effort: 'low',
};

const SAMPLE_BOOK = {
  id: 'book_1',
  title: '子时，替死人上弦',
  genre: '民国奇诡悬疑',
  premise: '江城旧钟铺，子时能拨回死者三小时记忆。',
  writing_rules: '每章只揭一层真相',
  style_sample: '雨把码头钉进黑水。',
  pov: '第三人称限知',
  target_chapter_words: 2800,
  chapter_count: 1,
  total_words: 22,
  created_at: '2026-12-26T08:00:00+00:00',
  updated_at: '2026-12-26T08:30:00+00:00',
};

const SAMPLE_CHAPTER = {
  id: 'ch_1',
  book_id: 'book_1',
  chapter_no: 1,
  title: '表盖里的死人',
  outline: '顾临霜带着怀表撞门而入。',
  summary: '',
  timeline_marker: '民国二十三年子时',
  content: '门闩撞上墙，铜铃在梁下晃了两下，一声也没响。沈砚夹起镊子。',
  word_count: 26,
  status: 'draft',
  created_at: '2026-12-26T08:00:00+00:00',
  updated_at: '2026-12-26T08:30:00+00:00',
};

const SAMPLE_PROPOSAL = {
  id: 'mem_1',
  book_id: 'book_1',
  chapter_id: 'ch_1',
  payload_json: '{}',
  status: 'pending',
  created_at: '2026-12-26T08:31:00+00:00',
  payload: {
    summary: '顾临霜带着刻有沈梨的怀表闯入钟铺。',
    timeline_marker: '子时，钟铺',
    character_updates: [{ name: '沈砚', current_state: '认出怀表刻字，心神紧绷' }],
    thread_updates: [{ title: '沈梨怀表', action: 'new', description: '银壳怀表自行走针' }],
  },
};

describe('NovelOS v2 Workbench', () => {
  let usageCalls = 0;
  let lastApplyBody: unknown = null;
  let lastActivateBody: unknown = null;
  let lastMashupBody: unknown = null;
  let lastRefreshBody: unknown = null;
  let lastExpandBody: unknown = null;
  let lastClearBody: unknown = null;
  let lastDraftBody: unknown = null;
  let currentTrends: Array<Record<string, unknown>> = [];
  let currentProposals = [SAMPLE_PROPOSAL];
  let currentProfiles = [
    {
      id: 'prof_minimax',
      name: 'MiniMax',
      provider: 'openai_compatible',
      base_url: 'https://api.minimax.cn/v1',
      api_key: '***',
      has_api_key: true,
      model: 'MiniMax-M4',
      models: ['MiniMax-M4', 'MiniMax-M3.1-Flash'],
      temperature: 0.85,
      max_tokens: 16384,
      timeout_s: 300,
      reasoning_effort: 'low',
      is_active: true,
    },
    {
      id: 'prof_ds',
      name: 'DeepSeek',
      provider: 'openai_compatible',
      base_url: 'https://api.deepseek.com/v1',
      api_key: '***',
      has_api_key: true,
      model: 'deepseek-chat',
      models: ['deepseek-chat', 'deepseek-reasoner'],
      temperature: 0.8,
      max_tokens: 16384,
      timeout_s: 300,
      reasoning_effort: 'low',
      is_active: false,
    },
  ];

  beforeEach(() => {
    usageCalls = 0;
    lastApplyBody = null;
    lastActivateBody = null;
    lastMashupBody = null;
    lastRefreshBody = null;
    lastExpandBody = null;
    lastClearBody = null;
    lastDraftBody = null;
    currentTrends = [
      {
        id: 'trd_1',
        platform: '番茄男频',
        category: '悬疑脑洞',
        golden_finger: '改写折子戏词篡改规则',
        genre: '中式民俗 · 规则怪谈',
        title: '改写折子戏词篡改规则 + 中式民俗 · 规则怪谈',
        tags: '规则怪谈,中式民俗',
        heat_score: 96,
        hook_formula: '前300字抛致命规则悖论',
        pitfalls: '勿堆形容词',
        sample_idea: '继承废弃戏院反向改写折子戏',
        source: 'curated',
        source_url: '',
        published_at: '2026-12',
        pinned: 0,
        created_at: '',
        updated_at: '',
      },
      {
        id: 'trd_2',
        platform: '起点男频',
        category: '幻想修仙',
        golden_finger: '放灵根分期贷十倍返还',
        genre: '爆梗反套路 · 宗门修仙',
        title: '放灵根分期贷十倍返还 + 爆梗反套路 · 宗门修仙',
        tags: '爆梗修仙,十二天王',
        heat_score: 96,
        hook_formula: '反差人设开场',
        pitfalls: '勿无脑玩梗',
        sample_idea: '破产洞府债主靠分期贷收编天骄',
        source: 'curated',
        source_url: '',
        published_at: '2026-12',
        pinned: 0,
        created_at: '',
        updated_at: '',
      },
    ];
    currentProposals = [SAMPLE_PROPOSAL];
    currentProfiles = currentProfiles.map((p, i) => ({
      ...p,
      is_active: i === 0,
      reasoning_effort: 'low',
    }));

    global.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method || 'GET').toUpperCase();

      if (url === '/api/health' && method === 'GET') {
        return jsonResponse({
          status: 'ok',
          version: '4.0.0',
          books: 1,
          model: 'MiniMax-M4',
          has_api_key: true,
          project_root: 'd:/zcodeproject/NovelOS',
          python_exe: 'd:/zcodeproject/NovelOS/.venv/Scripts/python.exe',
        });
      }
      if (url === '/api/usage' && method === 'GET') {
        return jsonResponse({
          calls: 3,
          prompt_tokens: 1500,
          completion_tokens: 900,
          reasoning_tokens: 200,
          total_duration_ms: 15000,
          total_tokens: 2400,
          avg_tokens_per_sec: 60.0,
          recent: [],
        });
      }
      if (url === '/api/settings' && method === 'GET') {
        const active = currentProfiles.find((p) => p.is_active) || currentProfiles[0];
        return jsonResponse({ ...SAMPLE_SETTINGS, model: active.model, reasoning_effort: active.reasoning_effort });
      }
      if (url === '/api/llm/profiles' && method === 'GET') return jsonResponse(currentProfiles);
      if (url.match(/^\/api\/llm\/profiles\/[^/]+\/activate$/) && method === 'POST') {
        const pid = url.split('/')[4];
        const body = JSON.parse(String(init?.body || '{}'));
        lastActivateBody = { pid, ...body };
        currentProfiles = currentProfiles.map((p) =>
          p.id === pid
            ? {
                ...p,
                is_active: true,
                model: body.model ?? p.model,
                reasoning_effort: body.reasoning_effort ?? p.reasoning_effort,
              }
            : { ...p, is_active: false },
        );
        return jsonResponse(currentProfiles.find((p) => p.id === pid));
      }
      if (url === '/api/search/settings' && method === 'GET') {
        return jsonResponse({
          enabled: true,
          provider: 'minimax',
          base_url: 'https://api.minimax.cn/v1/coding_plan/search',
          api_key: '***',
          has_api_key: true,
          key_source: 'inherited',
          max_results: 6,
          timeout_s: 15,
          presets: {
            minimax: { label: 'MiniMax WebSearch', base_url: 'https://api.minimax.cn/v1/coding_plan/search', needs_key: true, description: 'MiniMax 搜索' },
            deepseek: { label: 'DeepSeek WebSearch', base_url: 'https://api.deepseek.com/v1/tools/search', needs_key: true, description: 'DeepSeek 搜索' },
          },
        });
      }
      if (url === '/api/books' && method === 'GET') return jsonResponse([SAMPLE_BOOK]);
      if (url === '/api/trends/clear' && method === 'POST') {
        lastClearBody = JSON.parse(String(init?.body || '{}'));
        currentTrends = currentTrends.filter((t) => t.source !== 'live_rss' || Boolean(t.pinned));
        return jsonResponse({ deleted: 1 });
      }
      if (url.startsWith('/api/trends') && method === 'GET') {
        return jsonResponse(currentTrends);
      }
      if (url === '/api/trends/refresh' && method === 'POST') {
        lastRefreshBody = JSON.parse(String(init?.body || '{}'));
        return jsonResponse({
          mode: 'rss_ai',
          batch_index: (lastRefreshBody as { batch_index?: number }).batch_index ?? 0,
          search_provider: 'minimax',
          search_sources: [],
          fetched_count: 3,
          saved: [
            {
              id: 'trd_fresh_1',
              platform: '番茄男频',
              category: '新风向',
              title: '全新末世×机械飞升',
              tags: '末世,科幻',
              heat_score: 93,
              hook_formula: '新钩子',
              pitfalls: '',
              sample_idea: '新脑洞',
              source: 'live_rss',
              source_url: '',
              published_at: '2026-12-26',
              pinned: 0,
              created_at: '',
              updated_at: '2026-12-26T10:00:00+00:00',
            },
          ],
          errors: [],
        });
      }
      if (url === '/api/trends/expand' && method === 'POST') {
        lastExpandBody = JSON.parse(String(init?.body || '{}'));
        return jsonResponse({
          seed_label: (lastExpandBody as { seed_keyword?: string }).seed_keyword || '规则怪谈',
          derivatives: [
            {
              platform: '番茄男频',
              category: '词条高武',
              golden_finger: '拆解合成负面词条',
              genre: '都市高武 · 废校逆袭',
              title: '拆解合成负面词条 + 都市高武 · 废校逆袭',
              tags: '词条,高武',
              twist_mechanic: '拆解废弃负面词条拼出神技。',
              hook_formula: '第1章捡废词条反杀天才。',
              pitfalls: '勿堆面板。',
              sample_idea: '武校清洁工靠回收废词条逆袭。',
            },
          ],
          search_provider: 'minimax',
          search_sources: [],
          metrics: {
            model: 'MiniMax-M4',
            duration_ms: 3500,
            ttft_ms: 1200,
            tokens_per_sec: 72.0,
            gen_tokens_per_sec: 95.0,
            prompt_tokens: 400,
            completion_tokens: 252,
            reasoning_tokens: 80,
            total_tokens: 652,
          },
        });
      }
      if (url === '/api/trends/mashup' && method === 'POST') {
        lastMashupBody = JSON.parse(String(init?.body || '{}'));
        return jsonResponse({
          pitches: [
            {
              title: '子夜戏楼改规人',
              genre: '规则怪谈',
              target_platform: '番茄男频',
              one_line_hook: '唱错戏词会被规则抹杀',
              golden_three_chapters: '第1章破假词，第3章揭幕后戏班',
              differentiation: '主动改规则而非被动逃生',
              style_hint: '冷冽凌厉',
              brainstorm_idea: '继承废弃戏院靠改写折子戏猎杀规则怪谈。',
            },
          ],
          metrics: {
            model: 'MiniMax-M4',
            duration_ms: 4200,
            ttft_ms: 1500,
            tokens_per_sec: 64.0,
            gen_tokens_per_sec: 90.0,
            prompt_tokens: 450,
            completion_tokens: 268,
            reasoning_tokens: 90,
            total_tokens: 718,
          },
        });
      }
      if (url === '/api/books/book_1' && method === 'GET') {
        return jsonResponse({
          book: SAMPLE_BOOK,
          characters: [
            {
              id: 'chr_1',
              book_id: 'book_1',
              name: '沈砚',
              role: '主角',
              profile: '钟铺掌柜',
              voice: '冷短',
              secrets: '',
              relationships: '',
              current_state: '守店',
              always_include: 1,
              created_at: '',
              updated_at: '',
            },
          ],
          lore: [],
          threads: [],
          chapters: [
            {
              ...SAMPLE_CHAPTER,
              content: undefined,
            },
          ],
        });
      }
      if (url === '/api/books/book_1/usage' && method === 'GET') {
        usageCalls += 1;
        return jsonResponse({
          calls: usageCalls,
          prompt_tokens: 1200 * usageCalls,
          completion_tokens: 2400 * usageCalls,
          reasoning_tokens: 300 * usageCalls,
          total_duration_ms: 50000 * usageCalls,
          total_tokens: 3600 * usageCalls,
          avg_tokens_per_sec: 48.0,
          recent: [
            {
              id: 'use_1',
              book_id: 'book_1',
              chapter_id: 'ch_1',
              task: 'draft',
              model: 'MiniMax-M4',
              prompt_tokens: 1200,
              completion_tokens: 2400,
              reasoning_tokens: 300,
              duration_ms: 50000,
              ttft_ms: 8200,
              tokens_per_sec: 48.0,
              created_at: '2026-12-26T08:30:00+00:00',
            },
          ],
        });
      }
      if (url === '/api/chapters/ch_1' && method === 'GET') return jsonResponse(SAMPLE_CHAPTER);
      if (url === '/api/chapters/ch_1/craft' && method === 'GET') {
        return jsonResponse({
          status: 'ok',
          word_count: 34,
          target_words: 2800,
          length_ratio: 0.01,
          length_status: 'short',
          craft_score: 76,
          paragraph_count: 1,
          avg_paragraph_chars: 34,
          dialogue_ratio: 0,
          short_narrative_ratio: 0,
          max_consecutive_short_narrative: 0,
          cliche_hits: [
            {
              phrase: '铜铃在梁下',
              category: 'ai_cliche',
              count: 1,
              snippet: '铜铃在梁下晃了两下，一声也没响。',
            },
          ],
          pattern_alerts: [],
          characters_present: ['沈砚'],
          missing_outline_characters: [],
          overdue_threads: [],
          alerts: ['检出 1 处常见 AI 套话/说明书表达，点击词条可直接定位修改'],
        });
      }
      if (url === '/api/chapters/ch_1' && method === 'PATCH') {
        const body = JSON.parse(String(init?.body || '{}'));
        return jsonResponse({
          ...SAMPLE_CHAPTER,
          ...body,
          updated_at: '2026-12-26T08:40:00+00:00',
        });
      }
      if (url === '/api/chapters/ch_1/critique' && method === 'POST') {
        const critiquePayload = {
          critique: {
            overall_verdict: '开场利落，细节可再硬一点。',
            opening_hook: { score: '强', comment: '动作入戏很快。' },
            ai_smell_and_fluff: [
              {
                quote: '铜铃在梁下晃了两下，一声也没响。',
                issue: '略平，缺少压迫细节',
                rewrite_example: '铜铃在梁下猛晃两下，锈舌卡死，半点声息没漏。',
              },
            ],
            character_and_continuity: { issues: [], highlights: ['镊子细节准确'] },
            pacing_and_ending_hook: { score: '强', comment: '钩子稳。' },
            top_3_fixes: ['收紧铜铃镜头'],
          },
          metrics: {
            model: 'MiniMax-M4',
            duration_ms: 2000,
            ttft_ms: 700,
            tokens_per_sec: 70.0,
            gen_tokens_per_sec: 90.0,
            prompt_tokens: 300,
            completion_tokens: 140,
            reasoning_tokens: 40,
            total_tokens: 440,
          },
        };
        return sseResponse([
          { type: 'stage', stage: 'critiquing', message: '主编正在通读正文并核对人设…' },
          { type: 'thinking', text: '检查铜铃细节与开场节奏' },
          { type: 'done', result: critiquePayload },
        ]);
      }
      if (url === '/api/chapters/ch_1/memory/proposals' && method === 'GET') {
        return jsonResponse(currentProposals);
      }
      if (url === '/api/chapters/ch_1/draft?stream=true' && method === 'POST') {
        lastDraftBody = JSON.parse(String(init?.body || '{}'));
        return sseResponse([
          { type: 'meta', model: 'MiniMax-M4' },
          { type: 'thinking', text: '先从门闩与冷雨入戏。' },
          { type: 'delta', text: '雨风灌进钟铺，' },
          { type: 'delta', text: '满墙挂钟同时停了半拍。' },
          {
            type: 'done',
            text: '雨风灌进钟铺，满墙挂钟同时停了半拍。',
            chapter: {
              ...SAMPLE_CHAPTER,
              content: '雨风灌进钟铺，满墙挂钟同时停了半拍。',
              word_count: 16,
              updated_at: '2026-12-26T08:35:00+00:00',
            },
            metrics: {
              model: 'MiniMax-M4',
              duration_ms: 12000,
              ttft_ms: 3500,
              tokens_per_sec: 42.5,
              gen_tokens_per_sec: 55.2,
              prompt_tokens: 1300,
              completion_tokens: 510,
              reasoning_tokens: 120,
              total_tokens: 1810,
            },
          },
        ]);
      }
      if (url === '/api/chapters/ch_1/rewrite?stream=true' && method === 'POST') {
        return sseResponse([
          { type: 'delta', text: '门闩狠狠砸墙，铜铃竟无声轻颤。' },
          {
            type: 'done',
            rewritten_text: '门闩狠狠砸墙，铜铃竟无声轻颤。',
            metrics: {
              model: 'MiniMax-M4',
              duration_ms: 3200,
              ttft_ms: 1200,
              tokens_per_sec: 58.6,
              gen_tokens_per_sec: 80.1,
              prompt_tokens: 400,
              completion_tokens: 188,
              reasoning_tokens: 80,
              total_tokens: 588,
            },
          },
        ]);
      }
      if (url === '/api/memory/proposals/mem_1/apply' && method === 'POST') {
        lastApplyBody = JSON.parse(String(init?.body || '{}'));
        currentProposals = [{ ...SAMPLE_PROPOSAL, status: 'applied' }];
        return jsonResponse({ proposal: currentProposals[0], applied: { summary_updated: true } });
      }
      return jsonResponse({ error: 'unmocked', url }, 404);
    });
  });

  it('opens a book from bookshelf into the 3-pane workbench', async () => {
    const user = userEvent.setup();
    render(<App />);

    expect(await screen.findByText('子时，替死人上弦')).toBeInTheDocument();
    await user.click(screen.getByTestId('book-card-book_1'));

    expect(await screen.findByTestId('prose-editor')).toHaveValue(SAMPLE_CHAPTER.content);
    expect(screen.getByTestId('usage-badge')).toHaveTextContent('tok/s');
  });

  it('streams chapter draft with live speed & usage metrics and refreshes book usage', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await screen.findByTestId('book-card-book_1'));
    await screen.findByTestId('prose-editor');

    await user.click(screen.getByRole('button', { name: '开始起草' }));

    const metricsBar = await screen.findByTestId('metrics-bar-done');
    expect(metricsBar).toHaveTextContent('42.5 tok/s');
    expect(metricsBar).toHaveTextContent('纯出字 55.2 tok/s');
    expect(metricsBar).toHaveTextContent('合计 1,810 tok');
    expect(metricsBar).toHaveTextContent('含思考 120');
    expect(screen.getByTestId('prose-editor')).toHaveValue('雨风灌进钟铺，满墙挂钟同时停了半拍。');
    expect(usageCalls).toBeGreaterThanOrEqual(2);
  });

  it('triggers selection rewrite bar, streams diff with metrics, and applies replacement', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await screen.findByTestId('book-card-book_1'));
    const editor = (await screen.findByTestId('prose-editor')) as HTMLTextAreaElement;

    const firstSentenceEnd = SAMPLE_CHAPTER.content.indexOf('。') + 1;
    editor.setSelectionRange(0, firstSentenceEnd);
    fireEvent.select(editor);

    expect(await screen.findByTestId('rewrite-bar')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '去AI味' }));

    expect(await screen.findByTestId('rewrite-after')).toHaveTextContent('门闩狠狠砸墙，铜铃竟无声轻颤。');
    await user.click(screen.getByRole('button', { name: '替换应用' }));

    await waitFor(() => {
      expect(screen.getByTestId('prose-editor')).toHaveValue('门闩狠狠砸墙，铜铃竟无声轻颤。沈砚夹起镊子。');
    });
  });

  it('renders pending memory proposal and applies selected items', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await screen.findByTestId('book-card-book_1'));
    await screen.findByTestId('prose-editor');

    await user.click(screen.getByRole('button', { name: /记忆同步/ }));
    expect(await screen.findByTestId('proposal-card-mem_1')).toBeInTheDocument();

    const checkboxes = screen.getAllByRole('checkbox');
    // Uncheck the second item (timeline_marker)
    await user.click(checkboxes[1]);
    await user.click(screen.getByRole('button', { name: '应用所选' }));

    await waitFor(() => {
      expect(lastApplyBody).toEqual({
        selection: {
          summary: true,
          timeline_marker: false,
          character_updates: [0],
          new_characters: [],
          thread_updates: [0],
          lore_updates: [],
        },
      });
    });
  });

  it('opens settings modal showing MiniMax-M4 and external Agent MCP guide', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('子时，替死人上弦');

    await user.click(screen.getByRole('button', { name: /MiniMax-M4/ }));
    expect(await screen.findByTestId('settings-modal')).toBeInTheDocument();
    expect(screen.getByLabelText(/当前模型名称/)).toHaveValue('MiniMax-M4');
    expect(screen.getByLabelText(/API Key/)).toHaveValue('***');

    await user.click(screen.getByRole('button', { name: /联网搜索 \(Web Search\)/ }));
    expect(screen.getByRole('option', { name: 'MiniMax WebSearch' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'DeepSeek WebSearch' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /外部 Agent 接入/ }));
    expect(screen.getByText(/"-m", "novelos", "mcp"/)).toBeInTheDocument();
    expect(screen.getByText(/book list/)).toBeInTheDocument();
    expect(screen.getByText(/chapter brief 1 --book-id/)).toBeInTheDocument();
    expect(screen.getByText(/skills\/novelos\/SKILL\.md/)).toBeInTheDocument();
  });

  it('shows hover quick-switcher menu for vendors, models, and reasoning effort', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('子时，替死人上弦');

    const menuWrap = screen.getByTestId('model-quick-menu');
    fireEvent.mouseEnter(menuWrap);

    const dropdown = await screen.findByTestId('model-quick-dropdown');
    expect(dropdown).toHaveTextContent('已配置厂商');
    expect(dropdown).toHaveTextContent('DeepSeek');
    expect(dropdown).toHaveTextContent('MiniMax-M3.1-Flash');

    await user.click(screen.getByRole('button', { name: 'high' }));
    await waitFor(() => {
      expect(lastActivateBody).toEqual({ pid: 'prof_minimax', reasoning_effort: 'high' });
    });
  });

  it('switches to TopicStudioView, mashes up pitches with metrics, and prefills AI brainstorm modal', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('子时，替死人上弦');

    await user.click(screen.getAllByRole('button', { name: /选题工作台/ })[0]);
    expect(await screen.findByTestId('topic-studio')).toBeInTheDocument();
    expect(await screen.findByTestId('trend-card-trd_1')).toBeInTheDocument();

    await user.click(screen.getAllByRole('button', { name: '加入碰撞' })[0]);
    await user.click(screen.getByRole('button', { name: /碰撞 3 个爆款新书方案/ }));

    expect(await screen.findByTestId('pitch-card-0')).toHaveTextContent('子夜戏楼改规人');
    expect(screen.getByTestId('metrics-bar-done')).toHaveTextContent('64.0 tok/s');

    await user.click(screen.getByTestId('mashup-next-batch'));
    await waitFor(() => {
      expect((lastMashupBody as { exclude_titles?: string[] })?.exclude_titles).toContain(
        '子夜戏楼改规人',
      );
    });

    await user.click(screen.getByRole('button', { name: /用此方案 AI 开新书/ }));
    expect(await screen.findByTestId('ai-book-modal')).toBeInTheDocument();
    expect(screen.getByLabelText(/核心灵感/)).toHaveValue(
      '继承废弃戏院靠改写折子戏猎杀规则怪谈。',
    );
  });

  it('paginates trends into batches of 6 and supports live refresh next batch', async () => {
    currentTrends = Array.from({ length: 7 }, (_, i) => ({
      id: `trd_b_${i + 1}`,
      platform: i % 2 === 0 ? '番茄男频' : '起点男频',
      category: '爆款测试',
      title: `赛道卡片_${i + 1}`,
      tags: '测试',
      heat_score: 95 - i,
      hook_formula: '钩子',
      pitfalls: '',
      sample_idea: '',
      source: 'curated',
      source_url: '',
      published_at: '2026-12',
      pinned: 0,
      created_at: '',
      updated_at: '',
    }));

    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('子时，替死人上弦');

    await user.click(screen.getAllByRole('button', { name: /选题工作台/ })[0]);
    expect(await screen.findByTestId('trend-card-trd_b_1')).toBeInTheDocument();
    expect(screen.getByTestId('trend-card-trd_b_6')).toBeInTheDocument();
    expect(screen.queryByTestId('trend-card-trd_b_7')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('radar-next-batch'));
    expect(await screen.findByTestId('trend-card-trd_b_7')).toBeInTheDocument();
    expect(screen.queryByTestId('trend-card-trd_b_1')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('radar-refresh-more'));
    await waitFor(() => {
      expect(lastRefreshBody).toMatchObject({
        batch_index: 1,
        exclude_titles: expect.arrayContaining(['赛道卡片_1', '赛道卡片_7']),
      });
    });
  });

  it('supports custom refresh keyword and tag/card derivative explorer', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('子时，替死人上弦');

    await user.click(screen.getAllByRole('button', { name: /选题工作台/ })[0]);
    expect(await screen.findByTestId('trend-card-trd_1')).toBeInTheDocument();

    const queryInput = screen.getByTestId('refresh-query-input');
    await user.type(queryInput, '词条');
    await user.click(screen.getByRole('button', { name: /联网刷新风向/ }));
    await waitFor(() => {
      expect(lastRefreshBody).toMatchObject({ custom_query: '词条' });
    });

    await user.click(screen.getByRole('button', { name: '#规则怪谈' }));
    expect(await screen.findByTestId('derive-panel')).toBeInTheDocument();
    expect(await screen.findByTestId('derive-card-0')).toHaveTextContent('拆解合成负面词条');

    await user.click(screen.getByTestId('derive-next-batch'));
    await waitFor(() => {
      expect((lastExpandBody as { exclude_titles?: string[] })?.exclude_titles).toContain(
        '拆解合成负面词条 + 都市高武 · 废校逆袭',
      );
    });

    await user.click(screen.getByTestId('expand-gf-trd_1'));
    await waitFor(() => {
      expect(lastExpandBody).toMatchObject({
        expand_mode: 'keep_gf',
        seed_golden_finger: '改写折子戏词篡改规则',
      });
    });
  });

  it('shows global usage badge on Home and supports clearing unpinned live cards', async () => {
    currentTrends.push({
      id: 'trd_live_old',
      platform: '番茄男频',
      category: '联网风向',
      golden_finger: '旧外挂',
      genre: '都市',
      title: '旧外挂 + 都市',
      tags: '旧标签',
      heat_score: 80,
      hook_formula: '旧钩子',
      pitfalls: '',
      sample_idea: '',
      source: 'live_rss',
      source_url: '',
      published_at: '2026-12-01',
      pinned: 0,
      created_at: '',
      updated_at: '',
    });
    vi.spyOn(window, 'confirm').mockReturnValue(true);

    const user = userEvent.setup();
    render(<App />);
    expect(await screen.findByTestId('global-usage-badge')).toHaveTextContent('2,400 tok');

    await user.click(screen.getAllByRole('button', { name: /选题工作台/ })[0]);
    const clearBtn = await screen.findByTestId('clear-live-trends');
    await user.click(clearBtn);

    await waitFor(() => {
      expect(lastClearBody).toEqual({ source: 'live_rss', keep_pinned: true });
      expect(screen.queryByTestId('trend-card-trd_live_old')).not.toBeInTheDocument();
    });
  });

  it('supports critique quote locate and one-click replace in EditorPane', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await screen.findByTestId('book-card-book_1'));
    await screen.findByTestId('prose-editor');

    await user.click(screen.getByRole('button', { name: '审读' }));
    await user.click(screen.getByRole('button', { name: '主编毒舌审读' }));

    expect(await screen.findByRole('button', { name: '定位原文' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '定位原文' }));
    expect(await screen.findByTestId('rewrite-bar')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '一键采用示范' }));
    await waitFor(() => {
      expect(screen.getByTestId('prose-editor')).toHaveValue(
        '门闩撞上墙，铜铃在梁下猛晃两下，锈舌卡死，半点声息没漏。沈砚夹起镊子。',
      );
      expect(screen.getByRole('button', { name: '已采用 ✓' })).toBeDisabled();
    });
  });

  it('shows craft diagnostics, triggers one-click revise, and toggles reader mode', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await screen.findByTestId('book-card-book_1'));
    await screen.findByTestId('prose-editor');

    // Toggle reader mode (试读)
    await user.click(screen.getByRole('button', { name: '试读' }));
    expect(await screen.findByTestId('reader-article')).toHaveTextContent('表盖里的死人');
    await user.click(screen.getByRole('button', { name: '编辑' }));
    expect(await screen.findByTestId('prose-editor')).toBeInTheDocument();

    // Instant zero-LLM craft card + cliché chip click locate
    await user.click(screen.getByRole('button', { name: '审读' }));
    expect(await screen.findByTestId('craft-report-card')).toHaveTextContent('体检 76 分');
    await user.click(screen.getByRole('button', { name: /铜铃在梁下 ×1/ }));
    expect(await screen.findByTestId('rewrite-bar')).toBeInTheDocument();

    // Critique -> one-click revise dispatches mode='revise'
    await user.click(screen.getByRole('button', { name: '主编毒舌审读' }));
    const reviseBtn = await screen.findByRole('button', { name: /一键按选中意见改稿/ });
    await user.click(reviseBtn);
    await waitFor(() => {
      expect(lastDraftBody).toMatchObject({ mode: 'revise' });
      expect((lastDraftBody as { instruction?: string })?.instruction).toContain('收紧铜铃镜头');
    });
  });
});
