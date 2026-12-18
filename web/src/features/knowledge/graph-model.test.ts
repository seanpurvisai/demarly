import { describe, expect, it } from "vitest";
import { buildGraph, layoutSimulation, matchingPages, seedLayout, visibleEdges, type GraphData } from "./graph-model";

const data: GraphData = {
  nodes: ["a", "b", "a"].map((id) => ({
    id,
    slug: id,
    title: id,
    parent_id: null,
    updated_at: "",
    kind: "page",
    record_count: 0,
    degree: 34,
  })),
  edges: [
    { source: "a", target: "b", kind: "related", weight: 1 },
    { source: "b", target: "a", kind: "related", weight: 3 },
    { source: "a", target: "b", kind: "link", weight: 1 },
    { source: "b", target: "a", kind: "link", weight: 1 },
    { source: "a", target: "c", kind: "contains", weight: 1 },
  ],
};
describe("wiki graph", () => {
  it("deduplicates symmetric edges, preserves link direction, and counts incident edges", () => {
    const graph = buildGraph(data);
    expect(graph.nodes.map((n) => [n.id, n.degree])).toEqual([
      ["a", 3],
      ["b", 3],
    ]);
    expect(visibleEdges(graph.edges, new Set(["related"]))).toEqual([data.edges[1]]);
    expect(visibleEdges(graph.edges, new Set(["link"]))).toHaveLength(2);
  });
  it("maps ranked records to distinct matched pages", () => {
    expect([...matchingPages(["b", "a", "b"].map((page_id) => ({ page_id })))]).toEqual(["b", "a"]);
  });
  it("seeds and settles identically regardless of node order", () => {
    const { nodes, edges } = buildGraph(data);
    const a = seedLayout(nodes);
    const b = seedLayout([...nodes].reverse());
    expect(a).toEqual(b);
    layoutSimulation(a, edges).tick(64);
    layoutSimulation(b, edges).tick(64);
    expect(a).toEqual(b);
  });
});
