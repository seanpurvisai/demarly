import { INKS, inkVar, type Ink } from "./sections";
import type { Camera } from "./graph-camera";
import { nodeRadius, type GraphEdge, type LayoutNode, type Point } from "./graph-model";

/** Theme variables the graph draws with; read through useThemeColors so a theme switch redraws it. */
export const GRAPH_COLOR_VARS = [
  "--foreground",
  "--muted-foreground",
  "--background",
  "--kb-glass-light",
  "--kb-glass-light-clear",
  "--kb-glass-shade",
  "--kb-glass-shade-clear",
  ...INKS.map(inkVar),
] as const;

export type GraphColors = Record<(typeof GRAPH_COLOR_VARS)[number], string>;

export function graphPalette(colors: GraphColors, font: string) {
  return {
    inks: Object.fromEntries(INKS.map((ink) => [ink, colors[inkVar(ink)]])) as Record<Ink, string>,
    ink: colors["--foreground"],
    muted: colors["--muted-foreground"],
    ground: colors["--background"],
    light: colors["--kb-glass-light"],
    lightClear: colors["--kb-glass-light-clear"],
    shade: colors["--kb-glass-shade"],
    shadeClear: colors["--kb-glass-shade-clear"],
    font,
  };
}
export type Palette = ReturnType<typeof graphPalette>;

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}
export interface MapFrame {
  width: number;
  height: number;
  camera: Camera;
  nodes: LayoutNode[];
  edges: GraphEdge[];
  selected: string | null;
  hovered: string | null;
  matches: ReadonlySet<string>;
  palette: Palette;
}
/** Where a node landed on screen, for its label. */
export interface Spot extends Point {
  r: number;
  color: string;
  /** Pixels per layout unit here: small ones give up their label first. */
  scale: number;
  /** Strength of an unemphasised label, 0 to 1. Zero hides it. */
  ink: number;
}

/** The active node with everything it connects to. */
export function neighborhoodOf(active: string | null, edges: readonly GraphEdge[]): Set<string | null> {
  const near = new Set([active]);
  for (const e of edges) {
    if (active === e.target) near.add(e.source);
    if (active === e.source) near.add(e.target);
  }
  return near;
}

/** Where each edge sits among the edges that join the same two notes: 0 is straight, others bow. */
export function edgeBends(edges: readonly GraphEdge[]): number[] {
  const pairKey = (e: GraphEdge) => [e.source, e.target].sort().join(":");
  const total = new Map<string, number>();
  for (const edge of edges) total.set(pairKey(edge), (total.get(pairKey(edge)) ?? 0) + 1);
  const seen = new Map<string, number>();
  return edges.map((edge) => {
    const key = pairKey(edge);
    const slot = seen.get(key) ?? 0;
    seen.set(key, slot + 1);
    return (slot - (total.get(key)! - 1) / 2) * 23 * (edge.source < edge.target ? 1 : -1);
  });
}

function intersects(a: Rect, b: Rect) {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
}

function labelLines(ctx: CanvasRenderingContext2D, title: string) {
  const lines: string[] = [];
  let line = "";
  for (const word of title.replace(/([\p{L}])[-_]([\p{L}])/gu, "$1 $2").split(/\s+/)) {
    if (line && ctx.measureText(line + " " + word).width > 147) {
      lines.push(line);
      line = word;
    } else line = line ? line + " " + word : word;
  }
  lines.push(line);
  return lines.slice(0, 2).map((s, i) => {
    let t = s;
    while (t.length && ctx.measureText(t).width > 149) t = t.slice(0, -1);
    return t.length < s.length || (i === 1 && lines.length > 2) ? t + "…" : t;
  });
}

export function paintGraph(ctx: CanvasRenderingContext2D, frame: MapFrame) {
  const { nodes, edges, camera, palette: p, selected, hovered, matches, width, height } = frame;
  ctx.clearRect(0, 0, width, height);
  const active = hovered ?? selected;
  const neighborhood = neighborhoodOf(active, edges);
  const points = new Map(
    nodes.map((n) => [
      n.id,
      {
        color: p.inks[n.ink],
        x: (n.x - camera.x) * camera.zoom + width / 2,
        y: (n.y - camera.y) * camera.zoom + height / 2,
        r: Math.max(3.5, Math.min(35, nodeRadius(n) * camera.zoom)),
        scale: camera.zoom,
        ink: 1,
      },
    ]),
  );
  const bends = edgeBends(edges);
  for (const [i, edge] of edges.entries()) {
    const a = points.get(edge.source),
      b = points.get(edge.target);
    if (!a || !b) continue;
    const lit = !!active && (active === edge.source || active === edge.target);
    const local = a.color === b.color;
    ctx.globalAlpha = lit ? 0.95 : active ? 0.07 : local ? 0.46 : edge.kind === "related" ? 0.16 : 0.27;
    ctx.strokeStyle = lit ? points.get(active!)!.color : local ? a.color : p.muted;
    ctx.lineWidth = lit ? 1.8 : local ? 1.25 : 0.85;
    ctx.setLineDash(edge.kind === "related" ? [2, 5] : edge.kind === "derived" ? [7, 4] : []);
    const d = Math.max(1, Math.hypot(b.x - a.x, b.y - a.y)),
      dx = (b.x - a.x) / d,
      dy = (b.y - a.y) / d;
    const bend = bends[i];
    const cx = (a.x + b.x) / 2 - dy * bend,
      cy = (a.y + b.y) / 2 + dx * bend;
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.quadraticCurveTo(cx, cy, b.x, b.y);
    ctx.stroke();
    if (lit && (edge.kind === "link" || edge.kind === "contains")) {
      const angle = Math.atan2(b.y - cy, b.x - cx),
        x = b.x - (b.r + 3) * Math.cos(angle),
        y = b.y - (b.r + 3) * Math.sin(angle);
      ctx.beginPath();
      ctx.moveTo(x - 6 * Math.cos(angle - 0.46), y - 6 * Math.sin(angle - 0.46));
      ctx.lineTo(x, y);
      ctx.lineTo(x - 6 * Math.cos(angle + 0.46), y - 6 * Math.sin(angle + 0.46));
      ctx.stroke();
    }
  }
  ctx.setLineDash([]);
  const occupied: Rect[] = [];
  for (const n of nodes) {
    const { x, y, r } = points.get(n.id)!;
    if (x < -160 || x > width + 160 || y < -50 || y > height + 50) continue;
    const lit = active === n.id || matches.has(n.id) || n.id === selected;
    ctx.globalAlpha = (active && !neighborhood.has(n.id) && !lit) || (!active && matches.size && !lit) ? 0.27 : 1;
    const color = points.get(n.id)!.color;
    if (lit || (!n.parent_id && n.kind === "page")) {
      ctx.beginPath();
      ctx.arc(x, y, r + 4, 0, 2 * Math.PI);
      ctx.strokeStyle = lit ? p.ink : color;
      ctx.lineWidth = lit ? 2 : 1;
      ctx.stroke();
    }
    ctx.beginPath();
    if (n.kind === "source") ctx.roundRect(x - r, y - r, r * 2, r * 2, Math.max(2, r * 0.32));
    else if (n.kind === "page") ctx.arc(x, y, r, 0, Math.PI * 2);
    else {
      ctx.moveTo(x, y - r);
      ctx.lineTo(x + r, y);
      ctx.lineTo(x, y + r);
      ctx.lineTo(x - r, y);
      ctx.closePath();
    }
    ctx.fillStyle = color;
    ctx.fill();
    ctx.strokeStyle = p.ground;
    ctx.lineWidth = 1.5;
    ctx.stroke();
    occupied.push({ x: x - r - 2, y: y - r - 2, w: r * 2 + 4, h: r * 2 + 4 });
  }
  return paintLabels(ctx, frame, points, occupied);
}

/**
 * Titles, most important first, each where it covers the least. Returns their boxes, for picking.
 * The 3D scene passes `sides`, which remembers the side each title took so titles hold still while it
 * turns. Its nearest notes are larger than the rest, so it also names notes at a smaller scale.
 */
export function paintLabels(
  ctx: CanvasRenderingContext2D,
  frame: Omit<MapFrame, "camera">,
  points: ReadonlyMap<string, Spot>,
  occupied: Rect[],
  sides?: Map<string, number>,
) {
  const { nodes, edges, palette: p, selected, hovered, matches, width, height } = frame;
  const active = hovered ?? selected;
  const neighborhood = neighborhoodOf(active, edges);
  const labelBoxes = new Map<string, Rect>();
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  const priority = (n: LayoutNode) =>
    (n.id === active ? 10000 : 0) + (n.id === selected ? 5000 : 0) + (matches.has(n.id) ? 1000 : 0) + nodeRadius(n) * points.get(n.id)!.scale;
  const ordered = [...nodes].sort((a, b) => priority(b) - priority(a));
  for (const n of ordered) {
    const { x, y, r, scale, ink } = points.get(n.id)!;
    if (!ink) continue;
    const focus = n.id === active || n.id === selected || matches.has(n.id);
    const large = nodeRadius(n) >= 17 || n.kind === "index";
    if (
      !focus &&
      !large &&
      !neighborhood.has(n.id) &&
      nodes.length > 24 &&
      (scale < 0.48 || (scale < (sides ? 0.6 : 0.82) && n.degree < 13))
    )
      continue;
    if (x < -60 || x > width + 60 || y < -40 || y > height + 20) continue;
    ctx.font = (focus || large ? "650 13px " : "500 12px ") + p.font;
    const lines = labelLines(ctx, n.title);
    const w = Math.max(...lines.map((l) => ctx.measureText(l).width)) + 8;
    const h = 15 * lines.length + 3;
    const candidates = [
      { x: x - w / 2, y: y + r + 6, w, h },
      { x: x - w / 2, y: y - r - h - 4, w, h },
      { x: x + r + 5, y: y - h / 2, w, h },
      { x: x - r - w - 5, y: y - h / 2, w, h },
      { x: x + r * 0.7 + 4, y: y + r * 0.7 + 2, w, h },
      { x: x - r * 0.7 - w - 4, y: y + r * 0.7 + 2, w, h },
      { x: x + r * 0.7 + 4, y: y - r * 0.7 - h - 2, w, h },
      { x: x - r * 0.7 - w - 4, y: y - r * 0.7 - h - 2, w, h },
    ];
    // Least overlap with labels already placed; a crowded label is skipped unless it must show.
    const overlap = (b: Rect) =>
      occupied.reduce(
        (sum, a) =>
          sum +
          (intersects(a, b)
            ? (Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) *
              (Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y))
            : 0),
        0,
      );
    const isFree = (b: Rect) =>
      b.x >= 1 && b.x + w < width && b.y > 0 && b.y + h < height && !occupied.some((a) => intersects(a, b));
    const kept = candidates[sides?.get(n.id) ?? 0];
    const free = isFree(kept) ? kept : candidates.find(isFree);
    if (free) sides?.set(n.id, candidates.indexOf(free));
    const bounded = candidates.map((b) => ({
      ...b,
      x: Math.max(2, Math.min(width - w - 2, b.x)),
      y: Math.max(2, Math.min(height - h - 2, b.y)),
    }));
    const box = free ?? (focus || large ? bounded.reduce((best, b) => (overlap(b) < overlap(best) ? b : best)) : null);
    if (!box || (!free && !focus && (x < 0 || x > width || y < 0 || y > height))) continue;
    occupied.push(box);
    labelBoxes.set(n.id, box);
    const faded = (active && !neighborhood.has(n.id) && !focus) || (!active && matches.size && !focus);
    ctx.globalAlpha = faded ? 0.32 : focus ? 1 : ink * (large || nodes.length <= 24 ? 1 : 0.9);
    ctx.lineJoin = "round";
    ctx.lineWidth = 4;
    ctx.strokeStyle = p.ground;
    ctx.fillStyle = focus || large ? points.get(n.id)!.color : p.ink;
    for (const [i, line] of lines.entries()) {
      ctx.strokeText(line, box.x + w / 2, box.y + i * 15);
      ctx.fillText(line, box.x + w / 2, box.y + i * 15);
    }
  }
  ctx.globalAlpha = 1;
  return labelBoxes;
}
