// Curved beams and depth cues adapted from affectUI's Model Orbit (MIT,
// Copyright (c) 2026 Florian Höller). See licenses/affectui-MIT.txt.
import { mat4, vec4 } from "gl-matrix";

import type { LayoutEdge, Point, Size } from "./map-model";
import type { Agent } from "./types";

export type Site = Point & Size & {
  diameter: number;
  depth: number;
  layer: number;
};

export type Track = { rx: number; ry: number; cy: number };
export type Scene = { sites: Map<string, Site>; tracks: Track[] };

type Member = Pick<Agent, "id" | "name" | "is_orchestrator">;
const TAU = Math.PI * 2;
// JS engines differ by a few bits in trig and hypot. Serialize identical SVG
// coordinates on the server and client without changing the camera math.
const px = (v: number) => Math.round(v * 100) / 100;

/**
 * The team sits on a plane tilted towards the camera. Each branch gets a sector
 * proportional to its leaf count. Angles live in world space, so a turn changes
 * both the order in depth and the apparent size of a mark, never its identity.
 * Edges have already been checked by buildOrg, including missing parents and loops.
 */
export function spatialLayout(agents: Member[], edges: LayoutEdge[], turn: number, portrait: boolean): Scene {
  const sites = new Map<string, Site>();
  const tracks: Track[] = [];
  const byId = new Map(agents.map((a) => [a.id, a]));
  const children = new Map<string, string[]>();
  const attached = new Set<string>();
  for (const { source, target } of edges) {
    const list = children.get(source) ?? [];
    list.push(target);
    children.set(source, list);
    attached.add(target);
  }
  const roots = agents.filter((a) => !attached.has(a.id));
  const hub = roots.find((a) => a.is_orchestrator) ?? (roots.length === 1 ? roots[0] : undefined);
  // Independent agents share the inner track without inventing a reporting line.
  const inner = [...(hub ? children.get(hub.id) ?? [] : []), ...roots.filter((a) => a !== hub).map((a) => a.id)];
  const weight = new Map<string, number>();
  const layers: number[] = [0];
  function measure(id: string, layer: number): number {
    layers[layer] = (layers[layer] ?? 0) + 1;
    const count = (children.get(id) ?? []).reduce((n, child) => n + measure(child, layer + 1), 0) || 1;
    weight.set(id, count);
    return count;
  }
  const total = inner.reduce((n, id) => n + measure(id, 1), 0);
  const radii = [0];
  for (let i = 1; i < layers.length; i++) {
    const spacing = portrait ? 212 : i === 1 ? 341 : 290;
    radii.push(Math.max(radii[i - 1] + spacing, layers[i] * (portrait ? 35 : 48)));
  }
  const pitch = Math.asin(portrait ? 0.89 : 0.439);
  const stretch = portrait ? 0.515 : 1;
  const distance = Math.max(1900, radii[radii.length - 1] * 5);
  const view = mat4.create();
  // A perspective divide in pixel units keeps text upright in the DOM.
  view[11] = -1 / distance;
  mat4.scale(view, view, [stretch, 1, 1]);
  mat4.rotateX(view, view, -pitch);
  mat4.rotateY(view, view, -turn);
  for (const r of radii.slice(1)) {
    // The projected circle is an ellipse shifted towards the viewer.
    const k = (r * Math.cos(pitch)) / distance;
    const ry = (r * Math.sin(pitch)) / (1 - k * k);
    tracks.push({ rx: px((r * stretch) / Math.sqrt(1 - k * k)), ry: px(ry), cy: px(ry * k) });
  }

  function place(id: string, layer: number, angle: number, arc: number) {
    const r = radii[layer];
    const p = vec4.fromValues(r * Math.cos(angle), 0, r * Math.sin(angle), 1);
    vec4.transformMat4(p, p, view);
    const scale = 1 / p[3];
    const sparse = agents.length < 12 && !portrait;
    const base = layer === 0 ? 104 : layer === 1 ? 78 : 61;
    const diameter = Math.round(base * scale * (sparse ? 1.18 : 1));
    const letters = byId.get(id)!.name.length;
    const width = portrait ? (layer === 0 ? 162 : 142) : Math.max(178, Math.min(238, 24 + letters * 10.5));
    const height = diameter + (portrait && letters > 10 ? 87 : layer === 0 ? 76 : 63);
    sites.set(id, {
      x: p[0] * scale - width / 2,
      y: p[1] * scale - height / 2,
      depth: p[2], layer, diameter, width, height,
    });
    if (!layer) return;
    let start = angle - arc / 2;
    for (const child of children.get(id) ?? []) {
      const span = (arc * weight.get(child)!) / weight.get(id)!;
      place(child, layer + 1, start + span / 2, span);
      start += span;
    }
  }
  if (hub) place(hub.id, 0, 0, 0);
  if (inner.length) {
    const step = TAU / total;
    const sector = (id: string) => Math.sqrt(weight.get(id)!);
    const unit = TAU / inner.reduce((n, id) => n + sector(id), 0);
    let start = (portrait ? -Math.PI / 2 : Math.PI - step * 0.21) - (unit * sector(inner[0])) / 2;
    for (const id of inner) {
      const arc = unit * sector(id);
      place(id, 1, start + arc / 2, Math.min(arc, Math.PI * 0.86));
      start += arc;
    }
  }
  separate([...sites.values()]);
  for (const site of sites.values()) {
    site.x = px(site.x);
    site.y = px(site.y);
  }
  return { sites, tracks };
}

// At the sides of a tilted ring, a pair of otherwise distant agents can project
// onto the same label. Resolve only those intersections. Keep the hub anchored.
function separate(nodes: Site[]) {
  for (let pass = 0; pass < 16; pass++) {
    let changed = false;
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        const dx = b.x + b.width / 2 - a.x - a.width / 2;
        const dy = b.y + b.height / 2 - a.y - a.height / 2;
        const mx = (b.width + a.width) / 2 + 12 - Math.abs(dx);
        const my = (b.height + a.height) / 2 + 12 - Math.abs(dy);
        if (mx <= 0 || my <= 0) continue;
        const axis = mx < my ? "x" : "y";
        const push = (Math.min(mx, my) + 0.25) * ((axis === "x" ? dx : dy) < 0 ? -1 : 1);
        const share = a.layer === 0 ? 0 : a.layer < b.layer ? 0.25 : a.layer > b.layer ? 0.75 : 0.5;
        a[axis] -= push * share;
        b[axis] += push * (1 - share);
        changed = true;
      }
    }
    if (!changed) break;
  }
}

export type Obstacle = Point & { radius: number };

/** Prefer a shallow arc. When that would hide a reporting line behind a
 * neighbour, sample progressively wider curves on either side of the chord. */
export function spatialBeam(
  sx: number, sy: number, tx: number, ty: number,
  from: number, to: number, obstacles: Obstacle[] = [],
): [string, number, number] {
  const dx = tx - sx, dy = ty - sy;
  const length = Math.hypot(dx, dy);
  const mx = (sx + tx) / 2, my = (sy + ty) / 2;
  let cx = mx + dy * 0.085, cy = my - Math.min(94, length * 0.24);
  const near = obstacles.filter((p) =>
    Math.abs(p.x - mx) < length * 0.6 + p.radius && Math.abs(p.y - my) < length * 0.6 + p.radius,
  );
  function clearance(x: number, y: number) {
    let score = 1;
    for (const p of near) {
      for (let i = 1; i < 16; i++) {
        const t = i / 16, u = 1 - t;
        const ax = u * u * sx + 2 * t * u * x + t * t * tx - p.x;
        const ay = u * u * sy + 2 * t * u * y + t * t * ty - p.y;
        score = Math.min(score, (ax * ax + ay * ay) / (p.radius * p.radius));
      }
    }
    return score;
  }
  let best = clearance(cx, cy);
  for (const bend of [0, 0.26, -0.26, 0.48, -0.48, 0.72, -0.72]) {
    if (best >= 1) break;
    const x = mx + dy * bend, y = my - dx * bend;
    const score = clearance(x, y);
    if (score > best) {
      cx = x;
      cy = y;
      best = score;
    }
  }
  // Trim the ends at the glass rims, including when two cards are dragged together.
  const point = (x: number, y: number, radius: number) => {
    const t = Math.min(0.8, radius / (Math.hypot(cx - x, cy - y) || 1));
    return [x + (cx - x) * t, y + (cy - y) * t];
  };
  const [x, y] = point(sx, sy, from);
  const [u, v] = point(tx, ty, to);
  const path = `M ${px(x)} ${px(y)} Q ${px(cx)} ${px(cy)} ${px(u)} ${px(v)}`;
  return [path, px((x + 2 * cx + u) / 4), px((y + 2 * cy + v) / 4)];
}
