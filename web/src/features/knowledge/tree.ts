// Page tree helpers: the API sends a flat PageSummary[]; the rail needs nesting.
import type { PageSummary } from "./types";

export interface TreeNode {
  page: PageSummary;
  depth: number;
  children: TreeNode[];
}

function byPosition(a: PageSummary, b: PageSummary): number {
  return a.position - b.position || a.title.localeCompare(b.title) || a.id.localeCompare(b.id);
}

/**
 * Nest a flat list. Siblings are ordered by position, then title. A page whose parent is missing
 * (deleted, or not visible) becomes a root, and so does any page caught in a parent cycle, so
 * nothing ever disappears from the rail.
 */
export function buildTree(pages: readonly PageSummary[]): TreeNode[] {
  const byId = new Map(pages.map((p) => [p.id, p]));
  const kids = new Map<string | null, PageSummary[]>();
  for (const p of pages) {
    const key = p.parent_id && p.parent_id !== p.id && byId.has(p.parent_id) ? p.parent_id : null;
    const list = kids.get(key);
    if (list) list.push(p);
    else kids.set(key, [p]);
  }

  const seen = new Set<string>();
  const make = (p: PageSummary, depth: number): TreeNode => {
    seen.add(p.id);
    const children = (kids.get(p.id) ?? [])
      .slice()
      .sort(byPosition)
      .filter((c) => !seen.has(c.id))
      .map((c) => make(c, depth + 1));
    return { page: p, depth, children };
  };

  const roots = (kids.get(null) ?? []).slice().sort(byPosition).map((p) => make(p, 0));
  // Cycles: whatever was not reached from a root is promoted to a root itself.
  for (const p of pages.slice().sort(byPosition)) {
    if (!seen.has(p.id)) roots.push(make(p, 0));
  }
  return roots;
}

/** Ids from the root down to (and excluding) the page itself. Empty when the page is a root or unknown. */
export function ancestorIds(pages: readonly PageSummary[], id: string): string[] {
  const byId = new Map(pages.map((p) => [p.id, p]));
  const out: string[] = [];
  const guard = new Set<string>([id]);
  let cur = byId.get(id)?.parent_id ?? null;
  while (cur && byId.has(cur) && !guard.has(cur)) {
    out.unshift(cur);
    guard.add(cur);
    cur = byId.get(cur)!.parent_id;
  }
  return out;
}

/** The node itself plus every descendant id: the pages a page may not be moved under. */
export function subtreeIds(pages: readonly PageSummary[], id: string): Set<string> {
  const out = new Set<string>([id]);
  const kids = new Map<string, string[]>();
  for (const p of pages) {
    if (!p.parent_id) continue;
    const l = kids.get(p.parent_id);
    if (l) l.push(p.id);
    else kids.set(p.parent_id, [p.id]);
  }
  const stack = [id];
  while (stack.length) {
    for (const c of kids.get(stack.pop()!) ?? []) {
      if (!out.has(c)) {
        out.add(c);
        stack.push(c);
      }
    }
  }
  return out;
}

/** Rows the rail shows, in order, given which nodes are open. */
export function visibleNodes(roots: readonly TreeNode[], isOpen: (node: TreeNode) => boolean): TreeNode[] {
  const out: TreeNode[] = [];
  const walk = (nodes: readonly TreeNode[]) => {
    for (const n of nodes) {
      out.push(n);
      if (n.children.length && isOpen(n)) walk(n.children);
    }
  };
  walk(roots);
  return out;
}

/** Pages in tree order with their depth, for "Move under" pickers. */
export function flattenTree(roots: readonly TreeNode[]): TreeNode[] {
  return visibleNodes(roots, () => true);
}

/** "Handbook / Returns / Refund policy" labels for pickers, in tree order. */
export function pathOptions(roots: readonly TreeNode[], exclude?: ReadonlySet<string>): { id: string; label: string }[] {
  const out: { id: string; label: string }[] = [];
  const walk = (nodes: readonly TreeNode[], trail: string[]) => {
    for (const n of nodes) {
      if (exclude?.has(n.page.id)) continue;
      const path = [...trail, n.page.title];
      out.push({ id: n.page.id, label: path.join(" / ") });
      walk(n.children, path);
    }
  };
  walk(roots, []);
  return out;
}
