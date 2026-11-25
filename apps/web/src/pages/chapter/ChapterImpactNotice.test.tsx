// A3（2026-11-25 · 竞品对标 Wave 3）：已定稿章的改动影响面提示。

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';

import { storyStateApi } from '../../api/endpoints';
import { ChapterImpactNotice } from './ChapterImpactNotice';

vi.mock('../../api/endpoints', () => ({
  storyStateApi: {
    getDownstreamImpacts: vi.fn(),
  },
}));

const _row = (n: number, extra: Record<string, unknown> = {}) => ({
  chapter_id: `ch_${n}`,
  chapter_number: n,
  ...extra,
});

describe('ChapterImpactNotice', () => {
  beforeEach(() => {
    vi.mocked(storyStateApi.getDownstreamImpacts).mockReset();
  });

  it('展示直接/传递/不可判定三组章号', async () => {
    vi.mocked(storyStateApi.getDownstreamImpacts).mockResolvedValue({
      project_id: 'prj_1',
      chapter_id: 'ch_2',
      chapter_number: 2,
      own_entities: ['hook:hk_1'],
      direct: [_row(5, { matched_entities: ['hook:hk_1'] })],
      transitive: [_row(9, { matched_entities: ['hook:hk_b'], depth: 2 })],
      undetermined: [_row(8, { reason: 'no_impact_fingerprint' })],
    });

    render(<ChapterImpactNotice projectId="prj_1" chapterId="ch_2" enabled />);

    await waitFor(() => expect(screen.getByTestId('chapter-impact-notice')).toBeTruthy());
    const text = screen.getByTestId('chapter-impact-notice').textContent ?? '';
    expect(text).toContain('直接影响 1 章（第 5 章）');
    expect(text).toContain('间接传导 1 章（第 9 章）');
    expect(text).toContain('无法判定（第 8 章');
    expect(storyStateApi.getDownstreamImpacts).toHaveBeenCalledWith('prj_1', 'ch_2');
  });

  it('未定稿（enabled=false）不请求、不渲染', () => {
    render(<ChapterImpactNotice projectId="prj_1" chapterId="ch_2" enabled={false} />);
    expect(storyStateApi.getDownstreamImpacts).not.toHaveBeenCalled();
    expect(screen.queryByTestId('chapter-impact-notice')).toBeNull();
  });

  it('接口失败时静默隐藏', async () => {
    vi.mocked(storyStateApi.getDownstreamImpacts).mockRejectedValue(new Error('boom'));
    render(<ChapterImpactNotice projectId="prj_1" chapterId="ch_2" enabled />);
    await waitFor(() => expect(storyStateApi.getDownstreamImpacts).toHaveBeenCalled());
    expect(screen.queryByTestId('chapter-impact-notice')).toBeNull();
  });
});
