import { describe, expect, it } from "vitest";

import { layoutOrganization, type ChartGeometry, type LayoutNode, type OrgLayoutInput } from "./layout";

const G: ChartGeometry = {
  leaderWidth: 200, leaderHeight: 80, managerWidth: 200, managerHeight: 80, memberWidth: 200, memberHeight: 80,
  gap: 30, levelGap: 60, padding: 20, taskHeight: 0, sparsePadding: 20, fitZoomMax: 1, sparseFitZoomMax: 1,
};

const node = (id: string, reports: OrgLayoutInput[] = []): OrgLayoutInput => ({ id, name: id, reports });

function flat(nodes: LayoutNode[]): LayoutNode[] {
  return nodes.flatMap((n) => [n, ...flat(n.children)]);
}

function disjoint(nodes: LayoutNode[]) {
  for (let i = 0; i < nodes.length; i++) {
    for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i];
      const b = nodes[j];
      const hit = a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
      expect(hit, `${a.id} overlaps ${b.id}`).toBe(false);
    }
  }
}

describe("layoutOrganization", () => {
  it("returns nothing for an empty forest", () => {
    expect(layoutOrganization([], { width: 800, height: 600 }, G).roots).toEqual([]);
  });

  it("lays out a small tree with parents above children and no overlaps", () => {
    const out = layoutOrganization([node("r", [node("a", [node("a1")]), node("b")])], { width: 900, height: 600 }, G);
    const all = flat(out.roots);
    expect(all.map((n) => n.id).sort()).toEqual(["a", "a1", "b", "r"]);
    disjoint(all);
    const by = Object.fromEntries(all.map((n) => [n.id, n]));
    expect(by.r.y).toBeLessThan(by.a.y);
    expect(by.a.y).toBeLessThan(by.a1.y);
  });

  it("lays out a wide tree with no overlaps", () => {
    const kids = Array.from({ length: 20 }, (_, i) => node(`k${i}`, i % 5 === 0 ? [node(`g${i}`)] : []));
    const out = layoutOrganization([node("r", kids)], { width: 1200, height: 700 }, G);
    const all = flat(out.roots);
    expect(all).toHaveLength(1 + 20 + 4);
    disjoint(all);
  });
});
