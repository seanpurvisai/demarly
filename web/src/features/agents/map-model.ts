import type { Handoff } from "@/features/handoffs/types";

import { buildOrg } from "./contract";
import type { Agent, OrgNode } from "./types";

export type Point = { x: number; y: number };
export type Size = { width: number; height: number };
export type LayoutEdge = { id: string; source: string; target: string; /** px above the child's top where the line turns */ drop: number };

export const NODE_W = 222;
export const NODE_H = 96;
/** Horizontal space between neighbouring cards, and the width of the trunk channel. */
export const COLUMN_GAP = 32;
/** Space between a parent and its first row of reports. */
export const LEVEL_GAP = 64;
/** Space between two wrapped rows of the same parent's reports. */
export const WRAP_GAP = 46;
/** More direct reports than this wrap into rows of this many around a central trunk. */
export const MAX_ROW = 4;
/** Room kept free around every card when placing one that has no saved position. */
const PLACE_MARGIN = 16;

export function nodeSize(agent: Pick<Agent, "is_orchestrator">): Size {
  return agent.is_orchestrator ? { width: 250, height: 108 } : { width: NODE_W, height: NODE_H };
}

const LEAD = { width: 270, height: NODE_H };
const SPECIALIST = { width: LEAD.width - 22, height: NODE_H };

/**
 * A shallow team with named departments reads left to right, with specialists stacked
 * under their own lead. IDs, never display names or provider types, identify the groups.
 * Fall back to the general tree if the team has changed shape.
 */
export function departmentLayout(agents: Agent[], departments: ReadonlyMap<string, string>, folded = false) {
  const root = agents.find((a) => a.is_orchestrator);
  if (!root || !departments.size) return null;
  const pitch = LEAD.width + COLUMN_GAP;
  const count = folded ? Math.min(2, departments.size) : departments.size;
  const positions: Record<string, Point> = {};
  const sizes = new Map<string, Size>();
  const edges: LayoutEdge[] = [];
  const place = (agent: Agent, x: number, y: number, size: Size, drop: number) => {
    positions[agent.id] = { x, y };
    sizes.set(agent.id, size);
    if (agent.reports_to) edges.push({ id: `${agent.reports_to}->${agent.id}`, source: agent.reports_to, target: agent.id, drop });
  };
  const head = nodeSize(root);
  place(root, (pitch * (count - 1) + LEAD.width - head.width) / 2, 0, head, 0);
  const nextRow = Array<number>(count).fill(head.height + LEVEL_GAP);
  for (const id of departments.keys()) {
    const lead = agents.find((a) => a.id === id);
    if (!lead || lead.reports_to !== root.id) return null;
    // On phones put the next department under the shorter column. The trunk
    // between columns remains open all the way down to the last lead.
    const top = Math.min(...nextRow);
    const column = nextRow.indexOf(top);
    const x = column * pitch;
    place(lead, x, top, LEAD, 34);
    const reports = agents.filter((a) => a.reports_to === id);
    let y = top + LEAD.height;
    for (const agent of reports) {
      y += 26;
      place(agent, x + LEAD.width - SPECIALIST.width, y, SPECIALIST, 13);
      y += SPECIALIST.height;
    }
    nextRow[column] = y + 52;
  }
  return sizes.size === agents.length ? { positions, edges, sizes } : null;
}

/** Split `n` siblings into rows. Every row but the last holds an even count so the trunk passes between cards. */
export function rowSizes(n: number, columns: 2 | 4 = MAX_ROW): number[] {
  const rows: number[] = [];
  for (let left = n; left > 0; left -= columns) rows.push(Math.min(columns, left));
  return rows;
}

type Box = { left: number; right: number; height: number }; // extents from the node's centre line

/**
 * A top-down tree with a clear central channel for lines to lower rows. When two
 * subteams sit side by side, each uses half the usual columns. Otherwise each new
 * manager could add another four cards to the width of the tree.
 */
export function autoLayout(agents: Agent[], maxColumns: 2 | 4 = MAX_ROW) {
  const positions: Record<string, Point> = {};
  const edges: LayoutEdge[] = [];
  const boxes = new Map<string, Box>();

  const rowsOf = new Map<string, OrgNode[][]>();

  function arrange(node: OrgNode, columns: 2 | 4): OrgNode[][] {
    const rows: OrgNode[][] = [];
    const chunk = (list: OrgNode[]) => {
      let i = 0;
      for (const size of rowSizes(list.length, columns)) {
        rows.push(list.slice(i, i + size));
        i += size;
      }
    };
    if (node.reports.length <= columns) chunk(node.reports);
    else {
      const staff = node.reports.filter((r) => !r.reports.length);
      const leads = node.reports.filter((r) => r.reports.length);
      // One remaining report can share the last row between two subteams.
      if (columns === MAX_ROW && leads.length === 2 && staff.length % columns === 1) {
        leads.splice(1, 0, staff.pop()!);
      }
      chunk(staff);
      chunk(leads);
    }
    rowsOf.set(node.id, rows);
    return rows;
  }

  function measure(node: OrgNode, columns: 2 | 4 = maxColumns): Box {
    const size = nodeSize(node);
    const rows = arrange(node, columns);
    let left = size.width / 2;
    let right = size.width / 2;
    let height = size.height;
    rows.forEach((row, r) => {
      const split = row.filter((c) => c.reports.length).length > 1;
      for (const child of row) measure(child, split ? 2 : maxColumns);
      const ext = rowExtents(row, rows.length > 1, r === rows.length - 1);
      left = Math.max(left, ext.left);
      right = Math.max(right, ext.right);
      height += (r === 0 ? LEVEL_GAP : WRAP_GAP) + Math.max(...row.map((c) => boxes.get(c.id)!.height));
    });
    const box = { left, right, height };
    boxes.set(node.id, box);
    return box;
  }

  /** Left/right extents of a row around the trunk, and each child's centre offset from it. */
  function rowExtents(row: OrgNode[], wrapped: boolean, last: boolean) {
    const widths = row.map((c) => boxes.get(c.id)!.left + boxes.get(c.id)!.right);
    const centres: number[] = [];
    if (!wrapped || (last && row.length % 2 === 1)) {
      // One centred run of cards: an ordinary row, or the last wrapped row with its middle card on the trunk.
      const total = widths.reduce((a, b) => a + b, 0) + (row.length - 1) * COLUMN_GAP;
      let x = -total / 2;
      row.forEach((c, i) => {
        centres.push(x + boxes.get(c.id)!.left);
        x += widths[i] + COLUMN_GAP;
      });
      return { left: total / 2, right: total / 2, centres };
    }
    // Split either side of the trunk channel.
    const half = Math.ceil(row.length / 2);
    let x = -COLUMN_GAP / 2;
    for (let i = half - 1; i >= 0; i--) {
      centres[i] = x - boxes.get(row[i].id)!.right;
      x -= widths[i] + (i ? COLUMN_GAP : 0);
    }
    const left = -x;
    x = COLUMN_GAP / 2;
    for (let i = half; i < row.length; i++) {
      centres[i] = x + boxes.get(row[i].id)!.left;
      x += widths[i] + (i < row.length - 1 ? COLUMN_GAP : 0);
    }
    return { left, right: Math.max(x, 0), centres };
  }

  function place(node: OrgNode, centre: number, top: number) {
    const size = nodeSize(node);
    positions[node.id] = { x: centre - size.width / 2, y: top };
    const rows = rowsOf.get(node.id) ?? [];
    let rowTop = top + size.height;
    rows.forEach((row, r) => {
      const gap = r === 0 ? LEVEL_GAP : WRAP_GAP;
      rowTop += gap;
      const { centres } = rowExtents(row, rows.length > 1, r === rows.length - 1);
      row.forEach((child, c) => {
        edges.push({ id: `${node.id}->${child.id}`, source: node.id, target: child.id, drop: Math.round(gap / 2) });
        place(child, centre + centres[c], rowTop);
      });
      rowTop += Math.max(...row.map((c) => boxes.get(c.id)!.height));
    });
  }

  let left = 0;
  for (const root of buildOrg(agents)) {
    const box = measure(root);
    place(root, left + box.left, 0);
    left += box.left + box.right + COLUMN_GAP * 2;
  }
  return { positions, edges };
}

type Rect = { x: number; y: number; width: number; height: number };

function collides(a: Rect, rects: Rect[]) {
  return rects.some((b) =>
    a.x < b.x + b.width + PLACE_MARGIN && b.x < a.x + a.width + PLACE_MARGIN &&
    a.y < b.y + b.height + PLACE_MARGIN && b.y < a.y + a.height + PLACE_MARGIN);
}

/**
 * Final card positions. Saved positions win. An agent without one takes its auto-layout spot when that is
 * free; otherwise the nearest free spot below its manager (or beside the map), so a card added after the
 * user arranged the map never lands on top of another one.
 */
export function placeNodes(agents: Agent[], layout: { positions: Record<string, Point> }, saved: Record<string, Point | null | undefined>) {
  const out: Record<string, Point> = {};
  const rects: Rect[] = [];
  const byId = new Map(agents.map((a) => [a.id, a]));
  const unsaved: Agent[] = [];
  for (const agent of agents) {
    const pos = saved[agent.id];
    if (pos) {
      out[agent.id] = pos;
      rects.push({ ...pos, ...nodeSize(agent) });
    } else unsaved.push(agent);
  }
  if (!rects.length) return { ...layout.positions };

  // Managers before their reports, so a report can be placed under where its manager ended up.
  const depth = (a: Agent) => {
    let d = 0;
    for (let cur = a; cur.reports_to && byId.has(cur.reports_to) && d < agents.length; d++) cur = byId.get(cur.reports_to)!;
    return d;
  };
  unsaved.sort((a, b) => depth(a) - depth(b));

  const bounds = rects.reduce((b, r) => ({ maxX: Math.max(b.maxX, r.x + r.width), minY: Math.min(b.minY, r.y) }), { maxX: -Infinity, minY: Infinity });
  for (const agent of unsaved) {
    const size = nodeSize(agent);
    const free = (p: Point) => !collides({ ...p, ...size }, rects);
    const auto = layout.positions[agent.id];
    let spot = auto && free(auto) ? auto : undefined;
    const parent = agent.reports_to ? byId.get(agent.reports_to) : undefined;
    const parentPos = parent ? out[parent.id] : undefined;
    if (!spot && parent && parentPos) {
      const ps = nodeSize(parent);
      const centre = parentPos.x + ps.width / 2 - size.width / 2;
      const stepX = size.width + COLUMN_GAP;
      const stepY = size.height + WRAP_GAP;
      search: for (let r = 0; r < 40; r++) {
        const y = parentPos.y + ps.height + LEVEL_GAP + r * stepY;
        for (let k = 0; k <= 8; k++) {
          for (const sign of k ? [1, -1] : [1]) {
            const p = { x: centre + sign * k * stepX, y };
            if (free(p)) { spot = p; break search; }
          }
        }
      }
    }
    if (!spot) {
      // Beside everything already on the map.
      for (let r = 0; !spot && r < 200; r++) {
        const p = { x: bounds.maxX + COLUMN_GAP * 2, y: (Number.isFinite(bounds.minY) ? bounds.minY : 0) + r * (size.height + WRAP_GAP) };
        if (free(p)) spot = p;
      }
    }
    spot ??= { x: bounds.maxX + COLUMN_GAP * 2, y: 0 };
    out[agent.id] = spot;
    rects.push({ ...spot, ...size });
  }
  return out;
}

/**
 * Where a reporting line turns, as px above the child's top. Auto-laid-out pairs keep the layout's turn
 * (so lines to wrapped rows run down the trunk); moved cards turn halfway between the two cards.
 */
export function edgeDrop(edge: LayoutEdge, sourceBottom: number, targetTop: number, onLayout: boolean) {
  if (onLayout) return edge.drop;
  return Math.max(12, Math.min(LEVEL_GAP / 2, (targetTop - sourceBottom) / 2));
}

/** The list is newest first. Inbox delivery and expired leases do not count as work. */
export function currentWork(active: Pick<Handoff, "agent_id" | "title" | "state" | "accepted_at" | "lease_expires_at">[], now: number) {
  const byAgent = new Map<string, (typeof active)[number]>();
  for (const handoff of active) {
    if (!handoff.agent_id || !handoff.accepted_at) continue;
    if (handoff.state !== "accepted" && handoff.state !== "working" && handoff.state !== "needs_input") continue;
    const currentLease = handoff.lease_expires_at !== null
      ? Date.parse(handoff.lease_expires_at) > now
      : handoff.state === "needs_input";
    if (!currentLease) continue;
    const current = byAgent.get(handoff.agent_id);
    if (!current || (handoff.state === "working" && current.state !== "working")) byAgent.set(handoff.agent_id, handoff);
  }
  return byAgent;
}
