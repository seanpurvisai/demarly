// The 3D view: glass spheres, blocks and gems, joined by tapering threads, painted back to front.
import { vec3 } from "gl-matrix";

import { NEAR, orientation, projector, type Camera, type Size } from "./graph-camera";
import { edgeBends, neighborhoodOf, paintLabels, type MapFrame, type Palette, type Rect, type Spot } from "./graph-drawing";
import { nodeRadius, type LayoutNode, type Point3 } from "./graph-model";

/** Glass needs a little more room than a flat dot to show its shape. */
const BODY = 1.3;

export const bodyRadius = (n: LayoutNode) => nodeRadius(n) * BODY;

export interface Placed extends Spot {
  node: LayoutNode;
  away: number;
  /** 0 when the node is at the camera, 1 when it is clear of it. */
  clear: number;
}

/** Every node on screen, farthest first. Picking walks the same list from the other end. */
export function placeNodes(nodes: readonly LayoutNode[], camera: Camera, size: Size, palette?: Palette): Placed[] {
  const project = projector(camera, size);
  const placed = nodes.map((node) => {
    const { x, y, scale, away } = project(node);
    const clear = away <= NEAR ? 0 : Math.min(1, (away - NEAR) / 0.22);
    const section = !node.parent_id && node.kind === "page";
    const r = Math.max(section ? 8 : 3.5, Math.min(72, bodyRadius(node) * scale));
    return { node, x, y, scale, away, clear, r, color: palette?.inks[node.ink] ?? "", ink: 1 };
  });
  return placed.sort((a, b) => b.away - a.away);
}

/** The frontmost node under a point. Small nodes get a finger-sized target if nothing else is there. */
export function pickNode(placed: readonly Placed[], x: number, y: number): string | undefined {
  let near: Placed | undefined;
  let best = Infinity;
  for (let i = placed.length - 1; i >= 0; i--) {
    const p = placed[i];
    if (p.clear < 0.4) continue;
    const d = Math.hypot(p.x - x, p.y - y);
    if (d <= p.r) return p.node.id;
    if (d <= Math.max(8, p.r) + 3 && d - p.r < best) {
      near = p;
      best = d - p.r;
    }
  }
  return near?.node.id;
}

/* ---------- Glass ---------- */

const balls = new WeakMap<Palette, Map<string, HTMLCanvasElement>>();

type Circles = [number, number, number, number, number, number];
type Stops = [number, string][];

function radial(ctx: CanvasRenderingContext2D, circles: Circles, stops: Stops) {
  const gradient = ctx.createRadialGradient(...circles);
  for (const [at, color] of stops) gradient.addColorStop(at, color);
  return gradient;
}

/** A pool of one colour that fades out. Cut to shape, since a theme colour has no clear version. */
function glow({ light, lightClear }: Palette, color: string): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 64;
  const ctx = canvas.getContext("2d");
  if (!ctx) return canvas;
  ctx.fillStyle = color;
  ctx.fillRect(0, 0, 64, 64);
  ctx.globalCompositeOperation = "destination-in";
  ctx.fillStyle = radial(ctx, [38, 45, 0, 36, 40, 25], [[0, light], [0.25, light], [1, lightClear]]);
  ctx.fillRect(0, 0, 64, 64);
  return canvas;
}

/** A glass sphere in one colour, drawn once per theme and size, then stamped. */
function ball(palette: Palette, color: string, size: number): HTMLCanvasElement {
  let made = balls.get(palette);
  if (!made) balls.set(palette, (made = new Map()));
  const key = color + size;
  const ready = made.get(key);
  if (ready) return ready;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  made.set(key, canvas);
  const ctx = canvas.getContext("2d");
  if (!ctx) return canvas;
  const { light, lightClear, shade, shadeClear } = palette;
  // Work in units of the radius, from the centre.
  ctx.translate(size / 2, size / 2);
  ctx.scale(size / 2, size / 2);
  const layer = (alpha: number, circles: Circles, stops: Stops) => {
    ctx.globalAlpha = alpha;
    ctx.fillStyle = radial(ctx, circles, stops);
    ctx.fillRect(-1, -1, 2, 2);
  };
  ctx.beginPath();
  ctx.arc(0, 0, 0.985, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
  ctx.globalCompositeOperation = "source-atop";
  // The body deepens towards its edge, away from the light.
  layer(0.8, [-0.22, -0.28, 0.2, -0.04, -0.06, 1.08], [[0.3, shadeClear], [0.86, shade], [1, shade]]);
  // Light passing through gathers on the far side, in the colour of the glass and then white.
  ctx.globalAlpha = 0.95;
  ctx.drawImage(glow(palette, color), -1, -1, 2, 2);
  layer(0.5, [0.27, 0.56, 0, 0.22, 0.48, 0.44], [[0, light], [1, lightClear]]);
  // A soft bloom, then the sharp reflection of the light itself.
  layer(0.4, [-0.32, -0.42, 0, -0.28, -0.36, 0.72], [[0, light], [1, lightClear]]);
  ctx.save();
  ctx.translate(-0.33, -0.5);
  ctx.rotate(-0.6);
  ctx.scale(1, 0.55);
  layer(1, [0, 0, 0, 0, 0, 0.3], [[0, light], [0.62, light], [1, lightClear]]);
  ctx.restore();
  // Rim: bright where it faces the light and again opposite.
  const rim = ctx.createLinearGradient(-0.7, -0.7, 0.7, 0.7);
  rim.addColorStop(0, light);
  rim.addColorStop(0.4, lightClear);
  rim.addColorStop(0.62, lightClear);
  rim.addColorStop(1, light);
  ctx.globalAlpha = 0.72;
  ctx.strokeStyle = rim;
  ctx.lineWidth = 0.05;
  ctx.beginPath();
  ctx.arc(0, 0, 0.945, 0, Math.PI * 2);
  ctx.stroke();
  return canvas;
}

type Face = readonly Point3[];
const face = (...corners: [number, number, number][]): Face => corners.map(([x, y, z]) => ({ x, y, z }));

/** An index is an octahedron and a source is a block: the diamond and the square of the flat view. */
const GEM: Face[] = [-1, 1].flatMap((x) =>
  [-1, 1].flatMap((y) => [-1, 1].map((z) => face([x, 0, 0], [0, y, 0], [0, 0, z]))),
);
const HALF = 0.68;
const BLOCK: Face[] = [-HALF, HALF].flatMap((s) => [
  face([s, -HALF, -HALF], [s, HALF, -HALF], [s, HALF, HALF], [s, -HALF, HALF]),
  face([-HALF, s, -HALF], [HALF, s, -HALF], [HALF, s, HALF], [-HALF, s, HALF]),
  face([-HALF, -HALF, s], [HALF, -HALF, s], [HALF, HALF, s], [-HALF, HALF, s]),
]);
const LIGHT = vec3.normalize(vec3.create(), [-0.5, -0.72, 0.6]);

interface Facet {
  corners: vec3[];
  /** How squarely the face meets the light, -1 to 1. */
  lit: number;
  front: boolean;
}

function turned(faces: Face[], camera: Camera): Facet[] {
  const turn = orientation(camera);
  return faces
    .map((corners) => {
      const seen = corners.map((c) => vec3.transformMat4(vec3.create(), [c.x, c.y, c.z], turn));
      // Both solids are centred, so a face looks the way its middle lies.
      const normal = vec3.create();
      for (const c of seen) vec3.add(normal, normal, c);
      vec3.normalize(normal, normal);
      return { corners: seen, lit: vec3.dot(normal, LIGHT), front: normal[2] > 0 };
    })
    .sort((a, b) => Number(a.front) - Number(b.front));
}

function paintSolid(ctx: CanvasRenderingContext2D, facets: Facet[], at: Placed, palette: Palette, alpha: number) {
  ctx.lineJoin = "round";
  for (const { corners, lit, front } of facets) {
    ctx.beginPath();
    for (const c of corners) ctx.lineTo(at.x + c[0] * at.r, at.y + c[1] * at.r);
    ctx.closePath();
    ctx.globalAlpha = alpha * (front ? 0.84 : 1);
    ctx.fillStyle = at.color;
    ctx.fill();
    ctx.globalAlpha = alpha * (lit > 0 ? lit * 0.5 : -lit * 0.62 + 0.1);
    ctx.fillStyle = lit > 0 ? palette.light : palette.shade;
    ctx.fill();
    if (!front) continue;
    ctx.globalAlpha = alpha * (0.35 + 0.4 * Math.max(0, lit));
    ctx.strokeStyle = palette.light;
    ctx.lineWidth = Math.max(0.6, at.r * 0.05);
    ctx.stroke();
  }
}

/* ---------- Scene ---------- */

interface End {
  x: number;
  y: number;
  scale: number;
}

/** A thread between two notes: as wide as its distance makes it, with a lit upper edge up close. */
function paintThread(ctx: CanvasRenderingContext2D, a: End, b: End, bend: number, width: number, dash: number[], glint?: string) {
  const length = Math.hypot(b.x - a.x, b.y - a.y);
  if (length < 1) return null;
  const nx = -(b.y - a.y) / length;
  const ny = (b.x - a.x) / length;
  const bow = bend * Math.min(1, (a.scale + b.scale) / 2);
  const cx = (a.x + b.x) / 2 + nx * bow;
  const cy = (a.y + b.y) / 2 + ny * bow;
  const wa = Math.max(0.35, Math.min(3, (width * a.scale) / 2));
  const wb = Math.max(0.35, Math.min(3, (width * b.scale) / 2));
  const wide = wa + wb;
  ctx.beginPath();
  if (dash.length) {
    const size = Math.max(0.7, Math.min(2, wide / 2));
    ctx.setLineDash(dash.map((d) => d * size));
    ctx.lineCap = dash[0] ? "butt" : "round";
    ctx.lineWidth = Math.max(0.8, wide * 0.9);
    ctx.moveTo(a.x, a.y);
    ctx.quadraticCurveTo(cx, cy, b.x, b.y);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.lineCap = "butt";
  } else {
    ctx.moveTo(a.x + nx * wa, a.y + ny * wa);
    ctx.quadraticCurveTo(cx + (nx * wide) / 2, cy + (ny * wide) / 2, b.x + nx * wb, b.y + ny * wb);
    ctx.lineTo(b.x - nx * wb, b.y - ny * wb);
    ctx.quadraticCurveTo(cx - (nx * wide) / 2, cy - (ny * wide) / 2, a.x - nx * wa, a.y - ny * wa);
    ctx.closePath();
    ctx.fill();
    if (glint && wide > 1.7) {
      const up = ny > 0 ? -0.45 : 0.45;
      ctx.beginPath();
      ctx.moveTo(a.x + nx * wa * up, a.y + ny * wa * up);
      ctx.quadraticCurveTo(cx + (nx * wide * up) / 2, cy + (ny * wide * up) / 2, b.x + nx * wb * up, b.y + ny * wb * up);
      ctx.strokeStyle = glint;
      ctx.lineWidth = wide * 0.22;
      ctx.globalAlpha *= 0.6;
      ctx.stroke();
    }
  }
  return Math.atan2(b.y - cy, b.x - cx);
}

/** Where a thread leaves a node's surface on its way to another. */
function surface(from: LayoutNode, to: LayoutNode, radius: number, depth: number): Point3 {
  const d = Math.hypot(to.x - from.x, to.y - from.y, (to.z - from.z) * depth) || 1;
  const t = Math.min(0.45, (radius * 0.94) / d);
  return { x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t, z: from.z + (to.z - from.z) * t };
}

export function paintScene(ctx: CanvasRenderingContext2D, frame: MapFrame, sides: Map<string, number>, dpr = 1) {
  const { nodes, edges, camera, palette, selected, hovered, matches, width, height } = frame;
  ctx.clearRect(0, 0, width, height);
  const active = hovered ?? selected;
  const neighborhood = neighborhoodOf(active, edges);
  const project = projector(camera, frame);
  const placed = placeNodes(nodes, camera, frame, palette);
  const spots = new Map(placed.map((p) => [p.node.id, p]));

  // Far things step back a little. A nearly flat scene has no far side, so nothing in it fades.
  const far = placed[0]?.away ?? 1;
  const reach = far - (placed.at(-1)?.away ?? 1);
  const fade = Math.min(1, reach / 0.3) * 0.3;
  const presence = (away: number) => (reach > 0 ? 1 - fade * Math.max(0, 1 - (far - away) / reach) : 1);

  // Nodes and threads share one back-to-front order, so a thread passes behind what is in front of it.
  const steps: { away: number; paint: () => void }[] = [];

  const bends = edgeBends(edges);
  for (const [i, edge] of edges.entries()) {
    const a = spots.get(edge.source);
    const b = spots.get(edge.target);
    if (!a || !b || a.away <= NEAR || b.away <= NEAR) continue;
    const start = project(surface(a.node, b.node, a.r / a.scale, camera.depth));
    const end = project(surface(b.node, a.node, b.r / b.scale, camera.depth));
    if (start.away <= NEAR || end.away <= NEAR) continue;
    const away = (start.away + end.away) / 2;
    const lit = !!active && (active === edge.source || active === edge.target);
    const local = a.color === b.color;
    // Keep every enabled connection discoverable, with the section structure
    // clearest at rest. Selecting a note brings its cross-section links forward.
    const strength = lit ? 1 : active ? 0.06 : local ? 0.65 : edge.kind === "related" ? 0.11 : 0.17;
    const alpha = strength * (lit ? 1 : presence(away)) * Math.min(a.clear, b.clear);
    steps.push({
      away,
      paint: () => {
        const color = lit ? spots.get(active!)!.color : local ? a.color : palette.muted;
        ctx.globalAlpha = alpha;
        ctx.strokeStyle = ctx.fillStyle = color;
        const dash = edge.kind === "related" ? [0, 5] : edge.kind === "derived" ? [6, 4] : [];
        const angle = paintThread(ctx, start, end, bends[i], lit ? 3 : local ? 2.3 : 1.5, dash, palette.light);
        if (angle === null || !lit || (edge.kind !== "link" && edge.kind !== "contains")) return;
        const size = Math.max(6, Math.min(13, 9 * end.scale));
        ctx.globalAlpha = alpha;
        ctx.beginPath();
        ctx.moveTo(end.x, end.y);
        ctx.lineTo(end.x - size * Math.cos(angle - 0.4), end.y - size * Math.sin(angle - 0.4));
        ctx.lineTo(end.x - size * Math.cos(angle + 0.4), end.y - size * Math.sin(angle + 0.4));
        ctx.closePath();
        ctx.fill();
      },
    });
  }

  const gem = turned(GEM, camera);
  const block = turned(BLOCK, camera);
  const tilt = Math.sin(camera.pitch * camera.depth);
  const occupied: Rect[] = [];
  for (const spot of placed) {
    const { node: n, x, y, r, clear, color } = spot;
    const lit = n.id === active || n.id === selected || matches.has(n.id);
    const dim = (active && !neighborhood.has(n.id) && !lit) || (!active && matches.size && !lit);
    const shown = lit ? 1 : presence(spot.away);
    // Titles stay readable at any distance; only the glass recedes.
    spot.ink = clear < 0.4 ? 0 : Math.max(0.9, shown);
    if (!clear || x < -160 || x > width + 160 || y < -120 || y > height + 120) continue;
    occupied.push({ x: x - r - 2, y: y - r - 2, w: r * 2 + 4, h: r * 2 + 4 });
    const alpha = clear * shown * (dim ? 0.24 : 1);
    steps.push({
      away: spot.away,
      paint: () => {
        const section = !n.parent_id && n.kind === "page";
        // A section wears a level ring. Its far half goes behind the glass, so it shows the tilt.
        const ring = (front: boolean) => {
          ctx.globalAlpha = alpha * (front ? 0.95 : 0.45);
          ctx.strokeStyle = color;
          ctx.lineWidth = Math.max(1, r * 0.075);
          ctx.beginPath();
          ctx.ellipse(x, y, r * 1.52, r * 1.52 * Math.abs(tilt), 0, 0, Math.PI, front !== tilt > 0);
          ctx.stroke();
        };
        if (section) ring(false);
        if (n.kind === "page") {
          // Clear the threads behind the glass, with a hairline of space around it.
          ctx.globalAlpha = dim ? alpha : clear;
          ctx.fillStyle = palette.ground;
          ctx.beginPath();
          ctx.arc(x, y, r + 1.25, 0, Math.PI * 2);
          ctx.fill();
          ctx.globalAlpha = alpha;
          ctx.drawImage(ball(palette, color, r * dpr > 30 ? 256 : 72), x - r, y - r, r * 2, r * 2);
        } else paintSolid(ctx, n.kind === "source" ? block : gem, spot, palette, alpha);
        if (section) ring(true);
        if (lit) {
          ctx.globalAlpha = clear;
          ctx.strokeStyle = palette.ink;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(x, y, r + 4.5, 0, Math.PI * 2);
          ctx.stroke();
        }
      },
    });
  }

  steps.sort((a, b) => b.away - a.away);
  ctx.imageSmoothingQuality = "high";
  for (const step of steps) step.paint();
  ctx.globalAlpha = 1;
  return paintLabels(ctx, frame, spots, occupied, sides);
}
