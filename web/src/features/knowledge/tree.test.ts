import { describe, expect, it } from "vitest";

import { ancestorIds, buildTree, pathOptions, subtreeIds, visibleNodes } from "./tree";
import type { PageSummary } from "./types";

const p = (id: string, parent: string | null, position = 0, title = id): PageSummary => ({
  id,
  parent_id: parent,
  slug: id,
  title,
  kind: "page",
  position,
  record_count: 0,
  updated_at: "2026-01-01T00:00:00Z",
  updated_by: { type: "user", label: "Owner" },
});

describe("buildTree", () => {
  it("nests children under parents and orders siblings by position then title", () => {
    const tree = buildTree([p("b", null, 2), p("a", null, 1), p("a2", "a", 2), p("a1", "a", 1), p("z", "a", 1, "Zeta")]);
    expect(tree.map((n) => n.page.id)).toEqual(["a", "b"]);
    expect(tree[0].children.map((n) => n.page.id)).toEqual(["a1", "z", "a2"]);
    expect(tree[0].children[0].depth).toBe(1);
  });

  it("promotes a page whose parent is missing to a root", () => {
    const tree = buildTree([p("a", null), p("orphan", "gone")]);
    expect(tree.map((n) => n.page.id).sort()).toEqual(["a", "orphan"]);
  });

  it("does not lose pages caught in a parent cycle", () => {
    const tree = buildTree([p("x", "y"), p("y", "x"), p("self", "self")]);
    const ids: string[] = [];
    const walk = (nodes: typeof tree) => nodes.forEach((n) => (ids.push(n.page.id), walk(n.children)));
    walk(tree);
    expect(ids.sort()).toEqual(["self", "x", "y"]);
  });

  it("returns an empty tree for no pages", () => {
    expect(buildTree([])).toEqual([]);
  });
});

describe("tree helpers", () => {
  const pages = [p("a", null), p("b", "a"), p("c", "b"), p("d", null)];

  it("lists ancestors from the root down", () => {
    expect(ancestorIds(pages, "c")).toEqual(["a", "b"]);
    expect(ancestorIds(pages, "d")).toEqual([]);
    expect(ancestorIds(pages, "missing")).toEqual([]);
  });

  it("collects a subtree, which a page cannot be moved under", () => {
    expect([...subtreeIds(pages, "a")].sort()).toEqual(["a", "b", "c"]);
  });

  it("shows only the rows under open nodes", () => {
    const roots = buildTree(pages);
    expect(visibleNodes(roots, () => false).map((n) => n.page.id)).toEqual(["a", "d"]);
    expect(visibleNodes(roots, () => true).map((n) => n.page.id)).toEqual(["a", "b", "c", "d"]);
    expect(visibleNodes(roots, (n) => n.page.id === "a").map((n) => n.page.id)).toEqual(["a", "b", "d"]);
  });

  it("builds path labels and leaves excluded subtrees out", () => {
    const roots = buildTree(pages);
    expect(pathOptions(roots).map((o) => o.label)).toEqual(["a", "a / b", "a / b / c", "d"]);
    expect(pathOptions(roots, subtreeIds(pages, "b")).map((o) => o.id)).toEqual(["a", "d"]);
  });
});
