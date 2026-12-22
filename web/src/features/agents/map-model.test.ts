import { describe, expect, it } from "vitest";

import { mapCard } from "./map-card";
import { MAX_ROW, NODE_H, NODE_W, autoLayout, currentWork, edgeDrop, nodeSize, placeNodes, rowSizes, type Point } from "./map-model";
import type { Agent } from "./types";

function agent(id: string, reportsTo: string | null, extra: Partial<Agent> = {}): Agent {
  return {
    id,
    public_id: `agt_${id}`,
    link_id: null,
    name: id,
    title: "",
    capabilities: "",
    reports_to: reportsTo,
    is_orchestrator: reportsTo === null && id === "root",
    status: "ready",
    adapter_type: "mailbox",
    adapter_config: {},
    adapter_capabilities: null,
    where: "cloud",
    position: null,
    secret_names: [],
    paused_at: null,
    last_seen_at: null,
    created_at: "2026-01-01T00:00:00Z",
    ...extra,
  };
}

describe("map card", () => {
  it("announces a provider just once when the agent uses its default name", () => {
    const card = mapCard(agent("ChatGPT", "root", { product: "chatgpt" }));
    expect(card.label).toBe("ChatGPT, ready. Cloud. Open details.");
    expect(card.style).toMatchObject({ width: NODE_W, height: NODE_H, "--agent-tone": "var(--agent-tone-chatgpt)" });
  });

  it("preserves a distinct name, provider, role and assignment", () => {
    const editor = agent("Ada", "root", { product: "claude", title: "Editor", status: "working" });
    expect(mapCard(editor, 0, "Check copy").label)
      .toBe("Ada, Claude, Editor, working. Cloud. In flight: Check copy. Open details.");
  });
});

// The orchestrator ("root" in these tests) has a larger card.
const BIG = nodeSize({ is_orchestrator: true });
const sizeOf = (id: string) => (id === "root" ? BIG : { width: NODE_W, height: NODE_H });
function overlaps(a: Point, b: Point, aId: string, bId: string) {
  const sa = sizeOf(aId);
  const sb = sizeOf(bId);
  return a.x < b.x + sb.width && b.x < a.x + sa.width && a.y < b.y + sb.height && b.y < a.y + sa.height;
}

function assertDisjoint(positions: Record<string, Point>) {
  const ids = Object.keys(positions);
  for (let i = 0; i < ids.length; i++) {
    for (let j = i + 1; j < ids.length; j++) {
      expect(overlaps(positions[ids[i]], positions[ids[j]], ids[i], ids[j]), `${ids[i]} overlaps ${ids[j]}`).toBe(false);
    }
  }
}

function centre(agentId: string, positions: Record<string, Point>, root = false) {
  return positions[agentId].x + (root ? BIG.width : NODE_W) / 2;
}

describe("autoLayout", () => {
  it("places a small tree without overlaps, orchestrator on top", () => {
    const agents = [agent("root", null), agent("a", "root"), agent("b", "root"), agent("c", "a")];
    const { positions } = autoLayout(agents);
    expect(Object.keys(positions).sort()).toEqual(["a", "b", "c", "root"]);
    assertDisjoint(positions);
    expect(positions.root.y).toBeLessThan(positions.a.y);
    expect(positions.a.y).toBeLessThan(positions.c.y);
  });

  it("places a wide tree (14 direct reports plus a branch) without overlaps", () => {
    const agents = [agent("root", null)];
    for (let i = 0; i < 14; i++) agents.push(agent(`w${i}`, "root"));
    agents.push(agent("deep1", "w0"), agent("deep2", "w0"), agent("deep3", "w1"));
    const { positions } = autoLayout(agents);
    expect(Object.keys(positions)).toHaveLength(agents.length);
    assertDisjoint(positions);
    for (const p of Object.values(positions)) {
      expect(p.x).toBeGreaterThanOrEqual(0);
      expect(p.y).toBeGreaterThanOrEqual(0);
    }
  });

  it("keeps an agent with a dangling reports_to as its own root", () => {
    const agents = [agent("root", null), agent("lost", "gone")];
    const { positions } = autoLayout(agents);
    expect(Object.keys(positions)).toHaveLength(2);
    assertDisjoint(positions);
  });
});

describe("reporting lines", () => {
  it("builds one edge per reporting line and keeps siblings at the same level", () => {
    const agents = [agent("root", null), agent("a", "root"), agent("b", "a"), agent("c", "root")];
    const { edges, positions } = autoLayout(agents);
    expect(edges.map((e) => `${e.source}>${e.target}`).sort()).toEqual(["a>b", "root>a", "root>c"]);
    expect(positions.a.y).toBe(positions.c.y);
    expect(positions.b.y).toBeGreaterThan(positions.c.y);
  });

  it("lights only the incoming edge of the recipient and shows its current work", () => {
    const { edges } = autoLayout([agent("root", null), agent("a", "root"), agent("b", "a")]);
    const now = Date.parse("2026-12-03T12:00:00Z");
    const live = { accepted_at: "2026-12-03T11:00:00Z", lease_expires_at: "2026-12-03T13:00:00Z" };
    const inbox = { ...live, accepted_at: null };
    const work = currentWork([
      { ...inbox, agent_id: "a", title: "Next brief", state: "sent" },
      { ...inbox, agent_id: "a", title: "Withdrawn", state: "stop_requested" },
      { ...live, agent_id: "a", title: "Stale", state: "working", lease_expires_at: "2026-12-03T12:00:00Z" },
      { ...live, agent_id: null, title: "Unassigned", state: "accepted" },
      { ...live, agent_id: "b", title: "Current brief", state: "working" },
      { ...live, agent_id: "b", title: "Older brief", state: "working" },
    ], now);
    expect(edges.filter((e) => work.has(e.target)).map((e) => e.source)).toEqual(["a"]);
    expect(work.get("b")?.title).toBe("Current brief");
    expect(currentWork([], now).size).toBe(0);
  });
});

describe("wrapping wide rows", () => {
  it("splits siblings into rows of at most MAX_ROW, every row but the last even", () => {
    expect(rowSizes(0)).toEqual([]);
    expect(rowSizes(3)).toEqual([3]);
    expect(rowSizes(MAX_ROW)).toEqual([MAX_ROW]);
    expect(rowSizes(5)).toEqual([4, 1]);
    expect(rowSizes(8)).toEqual([4, 4]);
    expect(rowSizes(9)).toEqual([4, 4, 1]);
  });

  it("wraps eight direct reports into two rows of four, centred on the orchestrator", () => {
    const agents = [agent("root", null)];
    for (let i = 0; i < 8; i++) agents.push(agent(`w${i}`, "root"));
    const { positions, edges } = autoLayout(agents);
    assertDisjoint(positions);
    const rows = new Map<number, string[]>();
    for (let i = 0; i < 8; i++) rows.set(positions[`w${i}`].y, [...(rows.get(positions[`w${i}`].y) ?? []), `w${i}`]);
    expect([...rows.values()].map((r) => r.length)).toEqual([4, 4]);
    // The map is about four cards wide, not eight.
    const xs = Object.values(positions).map((p) => p.x);
    expect(Math.max(...xs) + NODE_W - Math.min(...xs)).toBeLessThan(4 * NODE_W + 4 * 40);
    // The trunk straight below the orchestrator passes between cards in the first row.
    const trunk = centre("root", positions, true);
    for (const id of [...rows.values()][0]) {
      const p = positions[id];
      expect(trunk <= p.x || trunk >= p.x + NODE_W, `${id} sits on the trunk`).toBe(true);
    }
    // Lines into the second row turn closer to their row than lines into the first.
    const drops = new Map(edges.map((e) => [e.target, e.drop]));
    expect(drops.get([...rows.values()][1][0])!).toBeLessThan(drops.get([...rows.values()][0][0])!);
  });

  it("puts managers below the plain reports, the last odd row centred on the trunk", () => {
    const agents = [agent("root", null)];
    for (let i = 0; i < 6; i++) agents.push(agent(`leaf${i}`, "root"));
    agents.push(agent("lead", "root"), agent("r1", "lead"), agent("r2", "lead"));
    const { positions } = autoLayout(agents);
    assertDisjoint(positions);
    for (let i = 0; i < 6; i++) expect(positions.lead.y).toBeGreaterThan(positions[`leaf${i}`].y);
    expect(centre("lead", positions)).toBeCloseTo(centre("root", positions, true));
    expect(positions.r1.y).toBe(positions.r2.y);
  });

  it("packs two teams of four and five individual agents into five columns without crossing cards", () => {
    const agents = [agent("root", null), agent("left", "root"), agent("right", "root")];
    for (let i = 0; i < 5; i++) agents.push(agent("staff" + i, "root"));
    for (const lead of ["left", "right"]) {
      for (let i = 0; i < 4; i++) agents.push(agent(lead + i, lead));
    }
    const { positions, edges } = autoLayout(agents);
    assertDisjoint(positions);
    expect(edges).toHaveLength(15);
    expect(Math.max(...Object.values(positions).map((p) => p.x + NODE_W))).toBeLessThan(5 * (NODE_W + 32));
    expect(new Set(Object.values(positions).map((p) => p.y)).size).toBe(5);
    for (const { source, target } of edges) {
      const trunk = centre(source, positions, source === "root");
      for (const p of Object.values(positions)) {
        if (p.y > positions[source].y && p.y < positions[target].y) {
          expect(trunk <= p.x || trunk >= p.x + NODE_W).toBe(true);
        }
      }
    }
  });

  it("stacks subteams in a narrow viewport and keeps the same reporting relationships", () => {
    const agents = [agent("root", null), agent("a", "root"), agent("b", "root"), agent("c", "root"),
      agent("w", "a"), agent("x", "b"), agent("y", "c"), agent("z", "c")];
    const { positions, edges } = autoLayout(agents, 2);
    assertDisjoint(positions);
    expect(edges.map((e) => e.id).sort()).toEqual(autoLayout(agents).edges.map((e) => e.id).sort());
    expect(positions.w.y).toBeLessThan(positions.c.y);
    expect(Math.max(...Object.values(positions).map((p) => p.x + NODE_W))).toBeLessThan(500);
  });

  it("keeps a deep, wide tree disjoint", () => {
    const agents = [agent("root", null)];
    for (let i = 0; i < 7; i++) agents.push(agent(`m${i}`, "root"));
    for (let i = 0; i < 7; i++) for (let j = 0; j < i; j++) agents.push(agent(`m${i}c${j}`, `m${i}`));
    assertDisjoint(autoLayout(agents).positions);
  });
});

describe("placing cards without saved positions", () => {
  const tree = () => [agent("root", null), agent("a", "root"), agent("b", "root"), agent("c", "a")];

  it("uses the auto-layout when nothing was saved", () => {
    const agents = tree();
    const layout = autoLayout(agents);
    expect(placeNodes(agents, layout, {})).toEqual(layout.positions);
  });

  it("leaves untouched branches in place when one agent moves into free space", () => {
    const agents = tree();
    const layout = autoLayout(agents);
    const moved = { x: 1200, y: 1000 };
    expect(placeNodes(agents, layout, { c: moved })).toEqual({ ...layout.positions, c: moved });
  });

  it("keeps saved positions and never drops a new card on top of an old one", () => {
    const agents = tree();
    const layout = autoLayout(agents);
    // The user stacked a and b where the new agent "d" (a report of root) would normally go.
    const saved: Record<string, Point> = { root: layout.positions.root, a: layout.positions.a, b: layout.positions.b, c: layout.positions.c };
    const withD = [...agents, agent("d", "root"), agent("e", "d")];
    const relaid = autoLayout(withD);
    saved.a = relaid.positions.d;
    const placed = placeNodes(withD, relaid, saved);
    expect(placed.a).toEqual(saved.a);
    expect(placed.root).toEqual(saved.root);
    assertDisjoint(placed);
    // New cards land below their manager.
    expect(placed.d.y).toBeGreaterThan(placed.root.y);
    expect(placed.e.y).toBeGreaterThan(placed.d.y);
  });

  it("finds room even when the spot under the manager is crowded", () => {
    const agents = [agent("root", null)];
    for (let i = 0; i < 6; i++) agents.push(agent(`s${i}`, "root"));
    const layout = autoLayout(agents);
    const saved: Record<string, Point> = {};
    // Everything saved in one pile-free row right under the orchestrator.
    agents.forEach((a, i) => { if (i < 6) saved[a.id] = { x: (i - 3) * (NODE_W + 20), y: i === 0 ? 0 : 200 }; });
    const placed = placeNodes(agents, layout, saved);
    assertDisjoint(placed);
  });

  it("tidy: saving the auto-layout for every card brings back the automatic map", () => {
    const agents = tree();
    const layout = autoLayout(agents);
    expect(placeNodes(agents, layout, layout.positions)).toEqual(layout.positions);
  });
});

describe("edge turns", () => {
  it("keeps the layout's turn on the auto-layout and halves the gap for moved cards", () => {
    const edge = { id: "x", source: "a", target: "b", drop: 26 };
    expect(edgeDrop(edge, 100, 300, true)).toBe(26);
    expect(edgeDrop(edge, 100, 160, false)).toBe(30);
    expect(edgeDrop(edge, 100, 104, false)).toBe(12);
  });
});
