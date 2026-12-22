import { describe, expect, it } from "vitest";

import { agents, departments, productTeam } from "../sample/team";
import { autoLayout, departmentLayout } from "./map-model";
import { spatialBeam, spatialLayout, type Site } from "./spatial-map";

function overlap(a: Site, b: Site) {
  return a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y;
}

describe("3D agent map", () => {
  it("keeps the hub in place and gives the front half larger marks than the back", () => {
    const { edges } = departmentLayout(agents, departments)!;
    const home = spatialLayout(agents, edges, 0, false);
    const turned = spatialLayout(agents, edges, Math.PI, false);
    expect(home.sites.get("demarly")).toEqual(turned.sites.get("demarly"));
    expect(home.sites.get("demarly")!.layer).toBe(0);
    expect(home.sites.get("muse")!.layer).toBe(1);
    expect(home.sites.get("trends")!.layer).toBe(2);
    expect(home.tracks).toHaveLength(2);
    const far = home.sites.get("muse")!;
    const close = turned.sites.get("muse")!;
    expect(close.depth).toBeGreaterThan(far.depth);
    expect(close.diameter).toBeGreaterThan(far.diameter);
  });

  it.each([false, true])("keeps both sample teams separate through a full turn (portrait %s)", (portrait) => {
    for (const team of [agents, productTeam]) {
      const layout = team === agents ? departmentLayout(team, departments, portrait)! : autoLayout(team, portrait ? 2 : 4);
      for (let i = 0; i < 24; i++) {
        const { sites } = spatialLayout(team, layout.edges, i * Math.PI / 12, portrait);
        expect(sites.size).toBe(team.length);
        const all = [...sites.values()];
        expect(all.every((n) => [n.x, n.y, n.depth, n.diameter].every(Number.isFinite))).toBe(true);
        expect(all.some((a, j) => all.slice(j + 1).some((b) => overlap(a, b)))).toBe(false);
      }
    }
  });

  it("keeps lead names clear of the hub across different team sizes", () => {
    const hub = agents[0];
    for (const count of [1, 2, 3, 4, 5, 6, 7, 8, 16, 30]) {
      const team = [hub, ...Array.from({ length: count }, (_, i) => ({
        ...agents[1], id: `lead-${i}`, name: `Department ${i}`, reports_to: hub.id,
      }))];
      for (const portrait of [false, true]) {
        const { sites } = spatialLayout(team, autoLayout(team).edges, 0, portrait);
        expect(sites.size).toBe(team.length);
        const all = [...sites.values()];
        expect(all.some((a, j) => all.slice(j + 1).some((b) => overlap(a, b))), `${count} leads, portrait=${portrait}`).toBe(false);
      }
    }
  });

  it("does not move saved positions or make up a manager for independent agents", () => {
    const team = productTeam.slice(1, 5).map((a) => ({ ...a, reports_to: null, position: { x: 7, y: 42 } }));
    const { sites, tracks } = spatialLayout(team, [], Math.PI, false);
    expect(tracks).toHaveLength(1);
    expect([...sites.values()].every((p) => p.layer === 1)).toBe(true);
    expect(team.every((a) => a.position.x === 7 && a.position.y === 42)).toBe(true);
    expect(spatialLayout([], [], 0, true).sites.size).toBe(0);
  });

  it("bends a link around a nearby mark and stays finite with coincident ends", () => {
    const [, x, y] = spatialBeam(0, 0, 300, 0, 30, 30);
    const [path, u, v] = spatialBeam(0, 0, 300, 0, 30, 30, [{ x, y, radius: 42 }]);
    expect(Math.hypot(u - x, v - y)).toBeGreaterThan(42);
    expect(path).toContain(" Q ");
    expect(path).not.toMatch(/\.\d{3}/);
    expect(spatialBeam(10, 10, 10, 10, 11, 22).join(" ")).not.toMatch(/NaN|Infinity/);
  });
});
