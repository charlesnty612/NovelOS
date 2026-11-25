// 改动影响面提示（A3 · 2026-11-25 · 竞品对标 Wave 3）。
//
// 只在**已定稿章**（COMMITTED）显示：作者要改这一章之前，先看到「哪些后章碰过同一
// 实体（direct）／沿新写实体传导（transitive）／判不出来（undetermined）」。
// 数据源 `commit_impacts`（0039，commit 时确定性提取、回滚时同事务清除）。
//
// 防御：`storyStateApi.getDownstreamImpacts` 在测试 mock 里可能缺席（旧测试文件），
// 缺失时静默跳过——影响面提示是附加可观测性，不是主流程依赖。

import { useEffect, useState } from 'react';

import { storyStateApi } from '../../api/endpoints';
import type { DownstreamImpactsResponse } from '../../api/types.generated';

function _numbers(rows: { chapter_number: number }[]): string {
  return rows.map((r) => `第 ${r.chapter_number} 章`).join('、');
}

export function ChapterImpactNotice({
  projectId,
  chapterId,
  enabled,
}: {
  projectId: string;
  chapterId: string;
  enabled: boolean;
}) {
  const [impacts, setImpacts] = useState<DownstreamImpactsResponse | null>(null);

  useEffect(() => {
    if (!enabled) {
      setImpacts(null);
      return;
    }
    // vi.mock 只 mock 部分导出时，缺失导出在**属性访问**处就会 throw（vitest 的
    // mock 代理行为），可选链挡不住 ⇒ 只能 try/catch；缺失即静默（非关键路径）。
    let fn: ((pid: string, cid: string) => Promise<DownstreamImpactsResponse>) | undefined;
    try {
      fn = storyStateApi?.getDownstreamImpacts;
    } catch {
      fn = undefined;
    }
    if (typeof fn !== 'function') return;
    let alive = true;
    fn(projectId, chapterId)
      .then((r) => {
        if (alive) setImpacts(r);
      })
      .catch(() => {
        // 静默：影响面不是关键路径
      });
    return () => {
      alive = false;
    };
  }, [projectId, chapterId, enabled]);

  if (!enabled || !impacts) return null;
  const direct = impacts.direct ?? [];
  const transitive = impacts.transitive ?? [];
  const undetermined = impacts.undetermined ?? [];
  if (direct.length + transitive.length + undetermined.length === 0) return null;

  return (
    <div className="chapter-impact-notice" data-testid="chapter-impact-notice">
      <span className="small">
        改动影响面：
        {direct.length > 0 ? `直接影响 ${direct.length} 章（${_numbers(direct)}）` : '无直接受影响章'}
        {transitive.length > 0
          ? `；间接传导 ${transitive.length} 章（${_numbers(transitive)}）`
          : ''}
        {undetermined.length > 0
          ? `；另有 ${undetermined.length} 章无法判定（${_numbers(undetermined)}，缺影响指纹）`
          : ''}
      </span>
    </div>
  );
}
