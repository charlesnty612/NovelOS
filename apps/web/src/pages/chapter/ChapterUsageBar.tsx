// 章节用量条（S4 · 2026-11-25 · 竞品对标 Wave 2）。
//
// 轻量化、只读：显示本章累计 effective token / 默认单章预算。
// 数据源 `GET /api/projects/{pid}/usage?chapter_id=`（非章级 run 不计入）。
// 失败时**静默隐藏**——用量是可观测性附加信息，不是主流程依赖；不让它制造报错噪音。

import { useEffect, useState } from 'react';

import { usageApi } from '../../api/endpoints';
import type { ProjectUsage } from '../../api/types.generated';

export function ChapterUsageBar({
  projectId,
  chapterId,
}: {
  projectId: string;
  chapterId: string;
}) {
  const [usage, setUsage] = useState<ProjectUsage | null>(null);

  useEffect(() => {
    let alive = true;
    usageApi
      .getProjectUsage(projectId, chapterId)
      .then((u) => {
        if (alive) setUsage(u);
      })
      .catch(() => {
        // 静默：用量条不是关键路径
      });
    return () => {
      alive = false;
    };
  }, [projectId, chapterId]);

  if (!usage) return null;
  const used = usage.totals.effective_tokens ?? 0;
  const budget = usage.default_budget_tokens ?? 0;
  const pct = budget > 0 ? Math.max(0, Math.min(100, Math.round((used / budget) * 100))) : 0;

  return (
    <div className="chapter-usage-bar" data-testid="chapter-usage-bar">
      <div className="chapter-usage-bar__row">
        <span className="muted small">本章累计 token</span>
        <span className="small" data-testid="chapter-usage-value">
          {used.toLocaleString()} / {budget.toLocaleString()}（{pct}%）
        </span>
      </div>
      <div className="chapter-usage-bar__track" aria-hidden="true">
        <div
          className={
            'chapter-usage-bar__fill' +
            (pct >= 100 ? ' chapter-usage-bar__fill--over' : '')
          }
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}
