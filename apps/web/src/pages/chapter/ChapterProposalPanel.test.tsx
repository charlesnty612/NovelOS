// A4（2026-11-25 · 竞品对标 Wave 4）：提案制修订面板（应用 = 新建草稿版本）。

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { proposalApi } from '../../api/endpoints';
import { ChapterProposalPanel } from './ChapterProposalPanel';

vi.mock('../../api/endpoints', () => ({
  proposalApi: {
    list: vi.fn(),
    apply: vi.fn(),
    reject: vi.fn(),
  },
}));

const _row = {
  proposal_id: 'prp_1',
  project_id: 'prj_1',
  chapter_id: 'ch_2',
  base_draft_version: 1,
  base_content_hash: 'h',
  proposed_content: '第一段改得更紧。\n\n第二段保持。',
  rationale: '收紧开头',
  source: 'agent:polisher:v1',
  status: 'pending',
  created_by: 'agent:polisher',
  applied_draft_version: null,
  applied_by: null,
  applied_at: null,
  created_at: '2026-11-25T00:00:00+08:00',
};

describe('ChapterProposalPanel', () => {
  beforeEach(() => {
    vi.mocked(proposalApi.list).mockReset();
    vi.mocked(proposalApi.apply).mockReset();
    vi.mocked(proposalApi.reject).mockReset();
  });

  it('显示 pending 提案，应用时走 three_way 并提示新草稿版本', async () => {
    vi.mocked(proposalApi.list).mockResolvedValue([_row]);
    vi.mocked(proposalApi.apply).mockResolvedValue({
      proposal_id: 'prp_1',
      status: 'applied',
      draft_id: 'dr_3',
      draft_version: 3,
      applied_by: 'user:local:author',
      merge: {},
    });
    const onApplied = vi.fn();

    render(<ChapterProposalPanel projectId="prj_1" chapterId="ch_2" onApplied={onApplied} />);

    await waitFor(() => expect(screen.getByTestId('chapter-proposal-panel')).toBeTruthy());
    expect(proposalApi.list).toHaveBeenCalledWith('prj_1', 'ch_2', 'pending');
    expect(screen.getByTestId('proposal-row').textContent).toContain('agent:polisher:v1');
    expect(screen.getByTestId('proposal-row').textContent).toContain('收紧开头');

    fireEvent.click(screen.getByText('应用（三向合并）'));
    await waitFor(() => expect(screen.getByTestId('proposal-message')).toBeTruthy());
    expect(proposalApi.apply).toHaveBeenCalledWith('prj_1', 'ch_2', 'prp_1', 'three_way');
    expect(screen.getByTestId('proposal-message').textContent).toContain('新建草稿 v3');
    expect(onApplied).toHaveBeenCalled();
  });

  it('无 pending 提案时不占位', async () => {
    vi.mocked(proposalApi.list).mockResolvedValue([]);
    render(<ChapterProposalPanel projectId="prj_1" chapterId="ch_2" />);
    await waitFor(() => expect(proposalApi.list).toHaveBeenCalled());
    expect(screen.queryByTestId('chapter-proposal-panel')).toBeNull();
  });

  it('应用后列表清空，成功提示仍然可见（F14）', async () => {
    vi.mocked(proposalApi.list).mockResolvedValueOnce([_row]).mockResolvedValue([]);
    vi.mocked(proposalApi.apply).mockResolvedValue({
      proposal_id: 'prp_1',
      status: 'applied',
      draft_id: 'dr_3',
      draft_version: 3,
      applied_by: 'user:local:author',
      merge: {},
    });

    render(<ChapterProposalPanel projectId="prj_1" chapterId="ch_2" />);
    await waitFor(() => expect(screen.getByTestId('proposal-row')).toBeTruthy());
    fireEvent.click(screen.getByText('应用（三向合并）'));

    await waitFor(() => expect(screen.getByTestId('proposal-message')).toBeTruthy());
    expect(screen.getByTestId('proposal-message').textContent).toContain('新建草稿 v3');
    expect(screen.queryByTestId('proposal-row')).toBeNull();
  });

  it('加载失败时显示错误而不是静默空态（F14）', async () => {
    vi.mocked(proposalApi.list).mockRejectedValue(new Error('network down'));
    render(<ChapterProposalPanel projectId="prj_1" chapterId="ch_2" />);

    await waitFor(() => expect(screen.getByTestId('proposal-error')).toBeTruthy());
    expect(screen.getByTestId('proposal-error').textContent).toContain('network down');
  });
});
