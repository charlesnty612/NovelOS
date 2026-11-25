// S4（2026-11-25）：章节用量条。接口 mock，验证展示值来自 usageApi。

import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';

import { usageApi } from '../../api/endpoints';
import { ChapterUsageBar } from './ChapterUsageBar';

vi.mock('../../api/endpoints', () => ({
  usageApi: {
    getProjectUsage: vi.fn(),
  },
}));

describe('ChapterUsageBar', () => {
  beforeEach(() => {
    vi.mocked(usageApi.getProjectUsage).mockReset();
  });

  it('展示本章累计有效 token 与预算', async () => {
    vi.mocked(usageApi.getProjectUsage).mockResolvedValue({
      project_id: 'prj_1',
      totals: { calls: 3, prompt_tokens: 160, cached_tokens: 90, completion_tokens: 60, effective_tokens: 1000 },
      by_chapter: [],
      by_agent: [],
      by_model: [],
      default_budget_tokens: 150000,
    });

    render(<ChapterUsageBar projectId="prj_1" chapterId="ch_1" />);

    await waitFor(() => expect(screen.getByTestId('chapter-usage-bar')).toBeTruthy());
    const text = screen.getByTestId('chapter-usage-value').textContent ?? '';
    expect(text).toContain('1,000');
    expect(text).toContain('150,000');
    expect(usageApi.getProjectUsage).toHaveBeenCalledWith('prj_1', 'ch_1');
  });

  it('接口失败时静默隐藏（不制造报错噪音）', async () => {
    vi.mocked(usageApi.getProjectUsage).mockRejectedValue(new Error('boom'));
    render(<ChapterUsageBar projectId="prj_1" chapterId="ch_1" />);
    await waitFor(() => expect(usageApi.getProjectUsage).toHaveBeenCalled());
    expect(screen.queryByTestId('chapter-usage-bar')).toBeNull();
  });
});
