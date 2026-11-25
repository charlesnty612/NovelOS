// A1（2026-11-25 · 竞品对标 Wave 4）：写前叙事预报面板（生成 → 选支）。

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { forecastApi } from '../../api/endpoints';
import { ChapterForecastPanel } from './ChapterForecastPanel';

vi.mock('../../api/endpoints', () => ({
  forecastApi: {
    generate: vi.fn(),
    select: vi.fn(),
  },
}));

const _forecast = {
  forecast_id: 'fc_1',
  project_id: 'prj_1',
  chapter_id: 'ch_2',
  base_state_version: 3,
  current_state_version: 3,
  is_stale: false,
  selected_index: null,
  status: 'open',
  created_at: '2026-11-25T00:00:00+08:00',
  branches: [
    { title: '正面硬碰', summary: '直接冲突升级', beats: ['对峙', '摊牌'] },
    { title: '迂回取证', summary: '侧面切入', beats: ['潜入'] },
  ],
  warnings: [],
};

describe('ChapterForecastPanel', () => {
  beforeEach(() => {
    vi.mocked(forecastApi.generate).mockReset();
    vi.mocked(forecastApi.select).mockReset();
  });

  it('生成后显示分之横评，选支调用 select 并留成功提示', async () => {
    vi.mocked(forecastApi.generate).mockResolvedValue(_forecast);
    vi.mocked(forecastApi.select).mockResolvedValue({
      forecast_id: 'fc_1',
      chapter_id: 'ch_2',
      branch_index: 0,
      is_stale: false,
      outline: {},
    });
    const onSelected = vi.fn();

    render(
      <ChapterForecastPanel projectId="prj_1" chapterId="ch_2" onSelected={onSelected} />,
    );
    fireEvent.click(screen.getByText('生成叙事预报（3 分支）'));

    await waitFor(() => expect(screen.getByTestId('forecast-branches')).toBeTruthy());
    expect(forecastApi.generate).toHaveBeenCalledWith('prj_1', 'ch_2', 3);
    const branches = screen.getAllByTestId('forecast-branch');
    expect(branches).toHaveLength(2);
    expect(branches[0].textContent).toContain('正面硬碰');
    expect(branches[0].textContent).toContain('对峙');

    fireEvent.click(screen.getAllByText('选此分支')[0]);
    await waitFor(() => expect(screen.getByTestId('forecast-message')).toBeTruthy());
    expect(forecastApi.select).toHaveBeenCalledWith('prj_1', 'ch_2', 'fc_1', 0);
    expect(screen.getByTestId('forecast-message').textContent).toContain('已选分支 1');
    expect(onSelected).toHaveBeenCalled();
  });

  it('生成失败显示可读错误', async () => {
    vi.mocked(forecastApi.generate).mockRejectedValue(new Error('模型未配置'));
    render(<ChapterForecastPanel projectId="prj_1" chapterId="ch_2" />);
    fireEvent.click(screen.getByText('生成叙事预报（3 分支）'));
    await waitFor(() => expect(screen.getByTestId('forecast-error')).toBeTruthy());
    expect(screen.getByTestId('forecast-error').textContent).toContain('模型未配置');
  });
});
