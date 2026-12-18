import { nodeRadius, type GraphEdge, type LayoutNode, type Point } from "./graph-model";

/** Theme variables the graph draws with; read through useThemeColors so a theme switch redraws it. */
export const GRAPH_COLOR_VARS = [
  "--foreground",
  "--muted-foreground",
  "--accent",
  "--surface",
  "--background",
  "--control",
  "--rule-strong",
  "--selected",
  "--attention",
] as const;

export type GraphColors = Record<(typeof GRAPH_COLOR_VARS)[number], string>;

export function graphPalette(colors: GraphColors, font: string) {
  return {
    ink: colors["--foreground"],
    muted: colors["--muted-foreground"],
    accent: colors["--accent"],
    surface: colors["--surface"],
    ground: colors["--background"],
    line: colors["--control"],
    rule: colors["--rule-strong"],
    selected: colors["--selected"],
    attention: colors["--attention"],
    font,
  };
}

export interface Camera extends Point {
  zoom: number;
}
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
  palette: ReturnType<typeof graphPalette>;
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
  const neighborhood = new Set([active]);
  const points = new Map(
    nodes.map((n) => [
      n.id,
      {
        x: (n.x - camera.x) * camera.zoom + width / 2,
        y: (n.y - camera.y) * camera.zoom + height / 2,
        r: Math.max(3.5, Math.min(35, nodeRadius(n) * camera.zoom)),
      },
    ]),
  );
  for (const e of edges) {
    if (active === e.target) neighborhood.add(e.source);
    if (active === e.source) neighborhood.add(e.target);
  }

  const pairKey = (e: GraphEdge) => [e.source, e.target].sort().join(":");
  const multiplicity = new Map<string, number>();
  for (const edge of edges) multiplicity.set(pairKey(edge), (multiplicity.get(pairKey(edge)) ?? 0) + 1);
  const drawn = new Map<string, number>();
  for (const edge of edges) {
    const a = points.get(edge.source),
      b = points.get(edge.target);
    if (!a || !b) continue;
    const lit = !!active && (active === edge.source || active === edge.target);
    ctx.globalAlpha = active && !lit ? 0.15 : edge.kind === "contains" && !lit ? 0.55 : 0.92;
    ctx.strokeStyle = lit || edge.kind === "link" ? p.accent : p.line;
    ctx.lineWidth = lit ? 2 : edge.kind === "related" ? 1.45 : 1.3;
    ctx.setLineDash(edge.kind === "related" ? [2, 5] : edge.kind === "derived" ? [7, 4] : []);
    const key = pairKey(edge);
    const slot = drawn.get(key) ?? 0;
    drawn.set(key, slot + 1);
    const d = Math.max(1, Math.hypot(b.x - a.x, b.y - a.y)),
      dx = (b.x - a.x) / d,
      dy = (b.y - a.y) / d;
    const bend = (slot - (multiplicity.get(key)! - 1) / 2) * 23 * (edge.source < edge.target ? 1 : -1);
    const cx = (a.x + b.x) / 2 - dy * bend,
      cy = (a.y + b.y) / 2 + dx * bend;
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.quadraticCurveTo(cx, cy, b.x, b.y);
    ctx.stroke();
    if (edge.kind === "link" || edge.kind === "contains") {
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
  const labelBoxes = new Map<string, Rect>();
  const occupied: Rect[] = [];
  for (const n of nodes) {
    const { x, y, r } = points.get(n.id)!;
    if (x < -160 || x > width + 160 || y < -50 || y > height + 50) continue;
    const lit = active === n.id || matches.has(n.id) || n.id === selected;
    ctx.globalAlpha = (active && !neighborhood.has(n.id) && !lit) || (!active && matches.size && !lit) ? 0.27 : 1;
    const color = n.kind === "index" ? p.attention : n.kind === "source" ? p.accent : p.ink;
    if (lit) {
      ctx.strokeStyle = p.accent;
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.arc(x, y, r + 5, 0, 2 * Math.PI);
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
    ctx.fillStyle = n.kind === "source" ? p.selected : p.surface;
    ctx.fill();
    ctx.strokeStyle = color;
    ctx.lineWidth = lit ? 2.4 : 1.6;
    ctx.stroke();
    if (r >= 6) {
      ctx.beginPath();
      if (n.kind === "source") {
        ctx.moveTo(x - r * 0.42, y - r * 0.25);
        ctx.lineTo(x + r * 0.42, y - r * 0.25);
        ctx.moveTo(x - r * 0.42, y + r * 0.17);
        ctx.lineTo(x + r * 0.13, y + r * 0.17);
        ctx.stroke();
      } else {
        ctx.fillStyle = color;
        ctx.arc(x, y, Math.max(2, r * 0.25), 0, Math.PI * 2);
        ctx.fill();
      }
    }
    occupied.push({ x: x - r - 2, y: y - r - 2, w: r * 2 + 4, h: r * 2 + 4 });
  }
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  const priority = (n: LayoutNode) =>
    (n.id === active ? 10000 : 0) + (n.id === selected ? 5000 : 0) + (matches.has(n.id) ? 1000 : 0) + nodeRadius(n);
  const ordered = [...nodes].sort((a, b) => priority(b) - priority(a));
  for (const n of ordered) {
    const { x, y, r } = points.get(n.id)!;
    const focus = n.id === active || n.id === selected || matches.has(n.id);
    const large = nodeRadius(n) >= 17;
    if (!focus && !large && nodes.length > 24 && camera.zoom < 0.75 && n !== ordered[0]) continue;
    if (x < -60 || x > width + 60 || y < -40 || y > height + 20) continue;
    ctx.font = (focus ? "600 " : "500 ") + "12px " + p.font;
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
      occupied.reduce((sum, a) => sum + (intersects(a, b) ? (Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * (Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y)) : 0), 0);
    const free = candidates.find((b) => !occupied.some((a) => intersects(a, b)));
    const box = free ?? (focus || large || nodes.length <= 16 ? candidates.reduce((best, b) => (overlap(b) < overlap(best) ? b : best)) : null);
    if (!box) continue;
    occupied.push(box);
    labelBoxes.set(n.id, box);
    const faded = (active && !neighborhood.has(n.id) && !focus) || (!active && matches.size && !focus);
    ctx.globalAlpha = faded ? 0.32 : focus || large || nodes.length <= 24 ? 1 : Math.min(1, camera.zoom);
    ctx.lineJoin = "round";
    ctx.lineWidth = 4;
    ctx.strokeStyle = p.ground;
    ctx.fillStyle = focus ? p.accent : p.ink;
    for (const [i, line] of lines.entries()) {
      ctx.strokeText(line, box.x + w / 2, box.y + i * 15);
      ctx.fillText(line, box.x + w / 2, box.y + i * 15);
    }
  }
  ctx.globalAlpha = 1;
  return labelBoxes;
}
