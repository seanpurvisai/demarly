import { forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY } from "d3-force";
import type { Hit, PageSummary } from "./types";

export type EdgeKind = "contains" | "link" | "derived" | "related";
export type GraphNode = Pick<
  PageSummary,
  "id" | "kind" | "title" | "slug" | "record_count" | "updated_at" | "parent_id"
> & { degree: number };
export interface GraphEdge {
  source: string;
  target: string;
  kind: EdgeKind;
  weight: number;
}
export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
}
export interface Point {
  x: number;
  y: number;
}
export type LayoutNode = GraphNode & Point;

export const edgeLabels: Record<EdgeKind, string> = {
  link: "Wiki link",
  contains: "Parent–child",
  related: "Shared terms",
  derived: "Derived from source",
};

export function buildGraph(data: GraphData): GraphData {
  const nodes = new Map(data.nodes.map((n) => [n.id, { ...n, degree: 0 }]));
  const edges = new Map<string, GraphEdge>();
  for (const edge of data.edges) {
    if (!nodes.has(edge.source) || !nodes.has(edge.target) || edge.source === edge.target) continue;
    const pair = [edge.source, edge.target];
    if (edge.kind === "related") pair.sort();
    const key = [edge.kind, ...pair].join(":");
    if ((edges.get(key)?.weight ?? -Infinity) < edge.weight) edges.set(key, edge);
  }
  for (const { source, target } of edges.values()) {
    nodes.get(source)!.degree++;
    nodes.get(target)!.degree++;
  }
  return { nodes: [...nodes.values()].sort((a, b) => a.id.localeCompare(b.id)), edges: [...edges.values()] };
}

export function visibleEdges(edges: GraphEdge[], enabled: ReadonlySet<EdgeKind>) {
  return edges.filter((e) => enabled.has(e.kind));
}

export function matchingPages(hits: readonly Pick<Hit, "page_id">[]) {
  return new Set(hits.map((h) => h.page_id));
}

export function nodeRadius(n: GraphNode) {
  return Math.min(19, 8 + 1.5 * Math.sqrt(n.degree) + Math.log1p(n.record_count));
}

export function seedLayout(nodes: GraphNode[], previous?: ReadonlyMap<string, Point>): LayoutNode[] {
  return [...nodes]
    .sort((a, b) => a.id.localeCompare(b.id))
    .map((n, i) => {
      const angle = Math.PI * (3 - Math.sqrt(5)) * i;
      const distance = 47 * Math.sqrt(i);
      return { ...n, ...(previous?.get(n.id) ?? { x: Math.cos(angle) * distance, y: Math.sin(angle) * distance }) };
    });
}

export function layoutSimulation(nodes: LayoutNode[], edges: GraphEdge[]) {
  const links = forceLink<LayoutNode, GraphEdge>(edges.map((e) => ({ ...e })))
    .id((n) => n.id)
    .distance((e) => (e.kind === "related" ? 170 : 125))
    .strength((e) => (e.kind === "related" ? 0.12 : 0.38));
  return forceSimulation(nodes)
    .stop()
    .alphaDecay(0.065)
    .force("links", links)
    .force("repel", forceManyBody().strength(-640))
    .force(
      "collision",
      forceCollide<LayoutNode>().radius((n) => nodeRadius(n) + 42),
    )
    // The canvas is wide: hold the map vertically and let it spread sideways, so labels have room.
    .force("x", forceX().strength(0.02))
    .force("y", forceY().strength(0.1))
    .force("center", forceCenter());
}
