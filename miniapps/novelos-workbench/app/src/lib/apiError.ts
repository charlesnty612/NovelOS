/**
 * 从错误响应体中提取可读 detail。
 * 兼容两种形状：FastAPI 的 { detail: ... } 与本 Mini App BFF 的裸 JSON { error: ... }。
 * BFF 的 409/428 冲突体直接平铺 error / currentVersion 等字段；若沿用 FastAPI 假设会
 * 得到 JSON.stringify(undefined) === undefined，使冲突弹窗失效、页面显示「undefined」。
 */
export function extractApiDetail(text: string, fallback: string): string {
  if (!text) return fallback;
  try {
    const body = JSON.parse(text);
    if (typeof body?.detail === 'string') return body.detail;
    if (body?.detail !== undefined) return JSON.stringify(body.detail);
    return JSON.stringify(body);
  } catch {
    return text.slice(0, 500);
  }
}
