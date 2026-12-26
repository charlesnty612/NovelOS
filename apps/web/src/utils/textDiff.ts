import { countWordsClient } from '../api';

export type DiffHunkType = 'equal' | 'replace' | 'insert' | 'delete';

export interface DiffHunk {
  id: number;
  type: DiffHunkType;
  beforeParas: string[];
  afterParas: string[];
}

export interface ParagraphDiffResult {
  hunks: DiffHunk[];
  changedHunks: number;
  beforeWords: number;
  afterWords: number;
  deltaWords: number;
}

function splitParagraphs(text: string): string[] {
  return (text || '')
    .replace(/\r\n/g, '\n')
    .split(/\n+/)
    .map((p) => p.trim())
    .filter(Boolean);
}

/**
 * Paragraph-level LCS diff with adjacent delete+insert coalesced into `replace` hunks.
 */
export function computeParagraphDiff(before: string, after: string): ParagraphDiffResult {
  const a = splitParagraphs(before);
  const b = splitParagraphs(after);
  const beforeWords = countWordsClient(before);
  const afterWords = countWordsClient(after);

  // Trim common prefix & suffix first to keep DP matrix tiny on long chapters.
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
  let endA = a.length;
  let endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
    endA -= 1;
    endB -= 1;
  }

  const hunks: DiffHunk[] = [];
  let nextId = 1;
  if (start > 0) {
    hunks.push({ id: nextId++, type: 'equal', beforeParas: a.slice(0, start), afterParas: b.slice(0, start) });
  }

  const midA = a.slice(start, endA);
  const midB = b.slice(start, endB);

  if (midA.length > 0 || midB.length > 0) {
    const ops: Array<{ kind: 'equal' | 'del' | 'ins'; line: string }> = [];
    // Safety guard for huge rewrites: fallback to single replace hunk.
    if (midA.length * midB.length > 160000) {
      hunks.push({ id: nextId++, type: 'replace', beforeParas: midA, afterParas: midB });
    } else {
      const m = midA.length;
      const n = midB.length;
      const dp: number[][] = Array.from({ length: m + 1 }, () => new Array<number>(n + 1).fill(0));
      for (let i = m - 1; i >= 0; i -= 1) {
        for (let j = n - 1; j >= 0; j -= 1) {
          if (midA[i] === midB[j]) {
            dp[i][j] = dp[i + 1][j + 1] + 1;
          } else {
            dp[i][j] = dp[i + 1][j] >= dp[i][j + 1] ? dp[i + 1][j] : dp[i][j + 1];
          }
        }
      }
      let i = 0;
      let j = 0;
      while (i < m && j < n) {
        if (midA[i] === midB[j]) {
          ops.push({ kind: 'equal', line: midA[i] });
          i += 1;
          j += 1;
        } else if (dp[i + 1][j] >= dp[i][j + 1]) {
          ops.push({ kind: 'del', line: midA[i] });
          i += 1;
        } else {
          ops.push({ kind: 'ins', line: midB[j] });
          j += 1;
        }
      }
      while (i < m) ops.push({ kind: 'del', line: midA[i++] });
      while (j < n) ops.push({ kind: 'ins', line: midB[j++] });

      let idx = 0;
      while (idx < ops.length) {
        if (ops[idx].kind === 'equal') {
          const eq: string[] = [];
          while (idx < ops.length && ops[idx].kind === 'equal') {
            eq.push(ops[idx].line);
            idx += 1;
          }
          hunks.push({ id: nextId++, type: 'equal', beforeParas: eq, afterParas: eq });
        } else {
          const dels: string[] = [];
          const ins: string[] = [];
          while (idx < ops.length && ops[idx].kind !== 'equal') {
            if (ops[idx].kind === 'del') dels.push(ops[idx].line);
            else ins.push(ops[idx].line);
            idx += 1;
          }
          const type: DiffHunkType =
            dels.length > 0 && ins.length > 0 ? 'replace' : dels.length > 0 ? 'delete' : 'insert';
          hunks.push({ id: nextId++, type, beforeParas: dels, afterParas: ins });
        }
      }
    }
  }

  if (endA < a.length) {
    hunks.push({
      id: nextId++,
      type: 'equal',
      beforeParas: a.slice(endA),
      afterParas: b.slice(endB),
    });
  }

  const changedHunks = hunks.filter((h) => h.type !== 'equal').length;
  return {
    hunks,
    changedHunks,
    beforeWords,
    afterWords,
    deltaWords: afterWords - beforeWords,
  };
}

export function applyDiffSelections(hunks: DiffHunk[], keepAfterMap: Record<number, boolean>): string {
  const out: string[] = [];
  for (const h of hunks) {
    if (h.type === 'equal') {
      out.push(...h.afterParas);
    } else {
      const keepAfter = keepAfterMap[h.id] ?? true;
      out.push(...(keepAfter ? h.afterParas : h.beforeParas));
    }
  }
  return out.join('\n\n');
}

export interface InlineSegment {
  type: 'equal' | 'del' | 'ins';
  text: string;
}

function tokenizeInline(text: string): string[] {
  return (text || '').match(/[A-Za-z0-9_]+|\s+|[\s\S]/gu) ?? [];
}

function pushInline(out: InlineSegment[], type: InlineSegment['type'], text: string): void {
  if (!text) return;
  const last = out[out.length - 1];
  if (last && last.type === type) {
    last.text += text;
  } else {
    out.push({ type, text });
  }
}

/**
 * Token-level inline diff tailored for Chinese characters, Latin words, and punctuation.
 */
export function computeInlineDiff(before: string, after: string): InlineSegment[] {
  const a = tokenizeInline(before);
  const b = tokenizeInline(after);

  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
  let endA = a.length;
  let endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
    endA -= 1;
    endB -= 1;
  }

  const out: InlineSegment[] = [];
  if (start > 0) pushInline(out, 'equal', a.slice(0, start).join(''));

  const midA = a.slice(start, endA);
  const midB = b.slice(start, endB);

  if (midA.length > 0 || midB.length > 0) {
    if (midA.length === 0) {
      pushInline(out, 'ins', midB.join(''));
    } else if (midB.length === 0) {
      pushInline(out, 'del', midA.join(''));
    } else if (midA.length * midB.length > 250000) {
      pushInline(out, 'del', midA.join(''));
      pushInline(out, 'ins', midB.join(''));
    } else {
      const m = midA.length;
      const n = midB.length;
      const dp: Uint16Array[] = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
      for (let i = m - 1; i >= 0; i -= 1) {
        const row = dp[i];
        const nextRow = dp[i + 1];
        for (let j = n - 1; j >= 0; j -= 1) {
          if (midA[i] === midB[j]) {
            row[j] = nextRow[j + 1] + 1;
          } else {
            row[j] = nextRow[j] >= row[j + 1] ? nextRow[j] : row[j + 1];
          }
        }
      }
      let i = 0;
      let j = 0;
      while (i < m && j < n) {
        if (midA[i] === midB[j]) {
          pushInline(out, 'equal', midA[i]);
          i += 1;
          j += 1;
        } else if (dp[i + 1][j] >= dp[i][j + 1]) {
          pushInline(out, 'del', midA[i]);
          i += 1;
        } else {
          pushInline(out, 'ins', midB[j]);
          j += 1;
        }
      }
      while (i < m) pushInline(out, 'del', midA[i++]);
      while (j < n) pushInline(out, 'ins', midB[j++]);
    }
  }

  if (endA < a.length) pushInline(out, 'equal', a.slice(endA).join(''));
  return out;
}
