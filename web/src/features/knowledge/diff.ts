// A small line diff (no dependency) for proposal review.

export type DiffKind = "same" | "add" | "del";

export interface DiffLine {
  kind: DiffKind;
  text: string;
  /** 1-based line number in the old text (absent for added lines). */
  oldNo?: number;
  /** 1-based line number in the new text (absent for removed lines). */
  newNo?: number;
}

export interface DiffStats {
  added: number;
  removed: number;
}

/** Beyond this many cells in the changed middle we stop doing an exact LCS and show it as replaced. */
const MAX_CELLS = 4_000_000;

function splitLines(text: string): string[] {
  if (text === "") return [];
  return text.replace(/\r\n?/g, "\n").split("\n");
}

/** Line diff via longest common subsequence, after trimming the shared head and tail. */
export function diffLines(oldText: string, newText: string): DiffLine[] {
  const a = splitLines(oldText);
  const b = splitLines(newText);

  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;

  const out: DiffLine[] = [];
  for (let i = 0; i < head; i++) out.push({ kind: "same", text: a[i], oldNo: i + 1, newNo: i + 1 });

  const am = a.slice(head, a.length - tail);
  const bm = b.slice(head, b.length - tail);
  const n = am.length;
  const m = bm.length;

  if (n && m && n * m <= MAX_CELLS) {
    // lcs[i][j] = LCS length of am[i..] and bm[j..]
    const w = m + 1;
    const lcs = new Uint32Array((n + 1) * w);
    for (let i = n - 1; i >= 0; i--) {
      for (let j = m - 1; j >= 0; j--) {
        lcs[i * w + j] = am[i] === bm[j] ? lcs[(i + 1) * w + j + 1] + 1 : Math.max(lcs[(i + 1) * w + j], lcs[i * w + j + 1]);
      }
    }
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (am[i] === bm[j]) {
        out.push({ kind: "same", text: am[i], oldNo: head + i + 1, newNo: head + j + 1 });
        i++;
        j++;
      } else if (lcs[(i + 1) * w + j] >= lcs[i * w + j + 1]) {
        out.push({ kind: "del", text: am[i], oldNo: head + i + 1 });
        i++;
      } else {
        out.push({ kind: "add", text: bm[j], newNo: head + j + 1 });
        j++;
      }
    }
    for (; i < n; i++) out.push({ kind: "del", text: am[i], oldNo: head + i + 1 });
    for (; j < m; j++) out.push({ kind: "add", text: bm[j], newNo: head + j + 1 });
  } else {
    for (let i = 0; i < n; i++) out.push({ kind: "del", text: am[i], oldNo: head + i + 1 });
    for (let j = 0; j < m; j++) out.push({ kind: "add", text: bm[j], newNo: head + j + 1 });
  }

  for (let k = 0; k < tail; k++) {
    out.push({ kind: "same", text: a[a.length - tail + k], oldNo: a.length - tail + k + 1, newNo: b.length - tail + k + 1 });
  }
  return out;
}

export function diffStats(lines: readonly DiffLine[]): DiffStats {
  let added = 0;
  let removed = 0;
  for (const l of lines) {
    if (l.kind === "add") added++;
    else if (l.kind === "del") removed++;
  }
  return { added, removed };
}

export interface SideRow {
  left?: DiffLine;
  right?: DiffLine;
}

/** Pair a diff into two columns: unchanged lines on both sides, a removed block beside the added block that replaced it. */
export function toSideBySide(lines: readonly DiffLine[]): SideRow[] {
  const rows: SideRow[] = [];
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (l.kind === "same") {
      rows.push({ left: l, right: l });
      i++;
      continue;
    }
    const dels: DiffLine[] = [];
    const adds: DiffLine[] = [];
    while (i < lines.length && lines[i].kind !== "same") {
      (lines[i].kind === "del" ? dels : adds).push(lines[i]);
      i++;
    }
    const len = Math.max(dels.length, adds.length);
    for (let k = 0; k < len; k++) rows.push({ left: dels[k], right: adds[k] });
  }
  return rows;
}

export type DiffItem = { type: "line"; line: DiffLine } | { type: "gap"; hidden: number };

/** Keep `context` unchanged lines around each change and fold the rest into gaps. */
export function foldUnchanged(lines: readonly DiffLine[], context = 3): DiffItem[] {
  const keep = new Array<boolean>(lines.length).fill(false);
  lines.forEach((l, i) => {
    if (l.kind === "same") return;
    for (let k = Math.max(0, i - context); k <= Math.min(lines.length - 1, i + context); k++) keep[k] = true;
  });
  const out: DiffItem[] = [];
  let hidden = 0;
  lines.forEach((line, i) => {
    if (keep[i]) {
      if (hidden) out.push({ type: "gap", hidden });
      hidden = 0;
      out.push({ type: "line", line });
    } else hidden++;
  });
  if (hidden) out.push({ type: "gap", hidden });
  return out;
}
