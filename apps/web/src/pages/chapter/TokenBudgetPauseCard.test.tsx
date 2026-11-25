// S4（2026-11-25）：token 预算超限恢复卡。验证明细渲染与提额续跑入参。

import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { isTokenBudgetPause, TokenBudgetPauseCard } from './TokenBudgetPauseCard';

const basePayload = {
  pause_reason: 'token_budget_exceeded',
  used_effective_tokens: 154200,
  budget_tokens: 150000,
  suggested_new_budget: 250000,
  breakdown: [{ node_id: 'write_draft', effective: 82000, calls: 2 }],
};

describe('TokenBudgetPauseCard', () => {
  it('识别 token 预算暂停载荷', () => {
    expect(isTokenBudgetPause(basePayload)).toBe(true);
    expect(isTokenBudgetPause({ stage: 'chapter-review' })).toBe(false);
    expect(isTokenBudgetPause(undefined)).toBe(false);
  });

  it('渲染用量明细并以建议额度续跑', async () => {
    const onResume = vi.fn().mockResolvedValue(undefined);
    render(
      <TokenBudgetPauseCard
        pausePayload={basePayload}
        submitting={false}
        onResume={onResume}
      />,
    );

    expect(screen.getByTestId('token-budget-pause-card')).toBeTruthy();
    expect(screen.getByTestId('token-budget-breakdown')).toBeTruthy();
    expect((screen.getByTestId('token-budget-input') as HTMLInputElement).value).toBe('250000');

    fireEvent.click(screen.getByTestId('token-budget-resume'));
    await waitFor(() => expect(onResume).toHaveBeenCalledWith(250000, null));
  });

  it('自定义额度必须大于已用量', async () => {
    const onResume = vi.fn().mockResolvedValue(undefined);
    render(
      <TokenBudgetPauseCard
        pausePayload={basePayload}
        submitting={false}
        onResume={onResume}
      />,
    );

    fireEvent.change(screen.getByTestId('token-budget-input'), {
      target: { value: '100000' },
    });
    fireEvent.change(screen.getByTestId('token-budget-reason'), {
      target: { value: '本章关键冲突需要展开' },
    });
    fireEvent.click(screen.getByTestId('token-budget-resume'));

    expect(screen.getByRole('alert').textContent).toContain('必须大于已用量');
    expect(onResume).not.toHaveBeenCalled();
  });
});
