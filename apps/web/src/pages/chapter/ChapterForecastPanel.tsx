import { useState } from 'react';
import { forecastApi } from '../../api/endpoints';
import type { ForecastResponse } from '../../api/types.generated';

/**
 * A1（2026-11-25）写前叙事预报：生成 3 条分支横评 → 选一条写入本章大纲。
 *
 * 边界（与后端一致）：预报**不写 story_states**；选支只写 `chapters.outline_json`
 * （受既有 outline 缓存指纹保护）。选支失败（正史已推进 ⇒ 409 stale）时给可读提示。
 */
function _text(branch: Record<string, unknown>, key: string): string {
  const value = branch[key];
  return typeof value === 'string' ? value : '';
}

function _beats(branch: Record<string, unknown>): string[] {
  const value = branch['beats'];
  return Array.isArray(value) ? value.map((b) => String(b)) : [];
}

export interface ChapterForecastPanelProps {
  projectId: string;
  chapterId: string;
  /** 选支成功后通知父级刷新章节（大纲已变）。 */
  onSelected?: () => void;
}

export function ChapterForecastPanel({
  projectId,
  chapterId,
  onSelected,
}: ChapterForecastPanelProps) {
  const [loading, setLoading] = useState(false);
  const [forecast, setForecast] = useState<ForecastResponse | null>(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  async function generate() {
    setLoading(true);
    setError('');
    setMessage('');
    try {
      setForecast(await forecastApi.generate(projectId, chapterId, 3));
    } catch (e) {
      setError(`生成失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }

  async function choose(index: number) {
    if (!forecast) return;
    setLoading(true);
    setError('');
    try {
      await forecastApi.select(projectId, chapterId, forecast.forecast_id, index);
      setMessage(`已选分支 ${index + 1}，已写入本章大纲（不改正史状态）。`);
      onSelected?.();
    } catch (e) {
      // 409 forecast_stale：正史已推进，旧预报不能盲选（后端要求 force 显式放行）。
      setError(`选支失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }

  const branches = forecast?.branches ?? [];

  return (
    <div className="chapter-forecast-panel" data-testid="chapter-forecast-panel">
      <div className="row" style={{ gap: 8, alignItems: 'center' }}>
        <button type="button" className="btn" disabled={loading} onClick={() => void generate()}>
          {loading ? '处理中…' : '生成叙事预报（3 分支）'}
        </button>
        {forecast ? (
          <span className="muted small" data-testid="forecast-meta">
            基准版本 v{forecast.base_state_version} / 当前 v{forecast.current_state_version}
            {forecast.is_stale ? '（已过期，需重新生成）' : ''}
          </span>
        ) : null}
      </div>

      {branches.length > 0 ? (
        <div className="chapter-forecast-branches" data-testid="forecast-branches">
          {branches.map((branch, index) => (
            <div key={index} className="chapter-forecast-branch" data-testid="forecast-branch">
              <div className="small">
                <strong>{_text(branch, 'title') || `分支 ${index + 1}`}</strong>
              </div>
              <div className="muted small">{_text(branch, 'summary')}</div>
              {_beats(branch).length > 0 ? (
                <ol className="small chapter-forecast-beats">
                  {_beats(branch).map((beat, i) => (
                    <li key={i}>{beat}</li>
                  ))}
                </ol>
              ) : null}
              <button
                type="button"
                className="btn btn-ghost"
                disabled={loading}
                onClick={() => void choose(index)}
              >
                选此分支
              </button>
            </div>
          ))}
        </div>
      ) : null}

      {message ? (
        <div className="small" data-testid="forecast-message">
          {message}
        </div>
      ) : null}
      {error ? (
        <div className="alert small" data-testid="forecast-error">
          {error}
        </div>
      ) : null}
    </div>
  );
}
