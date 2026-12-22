import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { SWRConfig } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { between, frame, homeAngle, orbit, projector, unproject, type Camera } from "./graph-camera";
import { buildGraph, depthSimulation, layoutSimulation, seedLayout, type GraphData, type LayoutNode } from "./graph-model";
import { bodyRadius, pickNode, placeNodes } from "./graph-scene";
import { GraphViewport } from "./graph-viewport";
import { KnowledgeGraph } from "./knowledge-graph";
import { WorkspaceContext, useWorkspaceState } from "./workspace-state";

const size = { width: 900, height: 600 };
const camera: Camera = { x: 0, y: 0, z: 0, zoom: 1, yaw: 0, pitch: 0, depth: 1 };

const data: GraphData = buildGraph({
  nodes: ["product", "customers", "engineering"].flatMap((root) =>
    [root, ...[1, 2, 3, 4].map((n) => root + n)].map((id) => ({
      id,
      slug: id,
      title: id,
      parent_id: id === root ? null : root,
      updated_at: "",
      kind: "page" as const,
      record_count: 0,
      degree: 0,
    })),
  ),
  edges: ["product", "customers", "engineering"].flatMap((root) =>
    [1, 2, 3, 4].map((n) => ({ source: root, target: root + n, kind: "contains" as const, weight: 1 })),
  ),
});

function settled(nodes = data.nodes): LayoutNode[] {
  const placed = seedLayout(nodes);
  layoutSimulation(placed, data.edges).tick(78);
  const depth = depthSimulation(placed, data.edges);
  depth.tick(54);
  depth.apply();
  return placed;
}

describe("depth", () => {
  it("settles the same way in any order, and leaves the flat map as it was", () => {
    const flat = seedLayout(data.nodes);
    layoutSimulation(flat, data.edges).tick(78);
    const placed = settled();
    expect(settled([...data.nodes].reverse())).toEqual(placed);
    expect(placed.map((n) => [n.x, n.y])).toEqual(flat.map((n) => [n.x, n.y]));
  });

  it("gives the graph real depth, with sections apart front to back", () => {
    const placed = settled();
    const span = (key: "x" | "z") => Math.max(...placed.map((n) => n[key])) - Math.min(...placed.map((n) => n[key]));
    expect(span("z")).toBeGreaterThan(span("x") * 0.3);
    const middles = ["product", "customers", "engineering"].map((root) => {
      const group = placed.filter((n) => n.id.startsWith(root));
      return group.reduce((sum, n) => sum + n.z, 0) / group.length;
    });
    middles.sort((a, b) => a - b);
    expect(middles[1] - middles[0]).toBeGreaterThan(40);
    expect(middles[2] - middles[1]).toBeGreaterThan(40);
  });
});

describe("camera", () => {
  it("is the flat map when depth is off, whatever the angle", () => {
    const flat = { ...camera, x: 20, y: -10, zoom: 1.5, yaw: 0.6, pitch: 0.4, depth: 0 };
    const p = projector(flat, size)({ x: 100, y: 50, z: 300 });
    expect(p.x).toBeCloseTo((100 - 20) * 1.5 + 450, 2);
    expect(p.y).toBeCloseTo((50 + 10) * 1.5 + 300, 2);
    expect(p.scale).toBeCloseTo(1.5, 4);
  });

  it("makes near notes larger, and turns the near side with the pointer", () => {
    const near = { x: 0, y: 0, z: 200 };
    const project = projector(camera, size);
    expect(project(near).scale).toBeGreaterThan(project({ ...near, z: -200 }).scale);
    const turned = projector(orbit(camera, 60, 40), size)(near);
    expect(turned.x).toBeGreaterThan(450);
    expect(turned.y).toBeGreaterThan(300);
    expect(orbit(camera, 0, 1e6).pitch).toBeLessThan(Math.PI / 2);
  });

  it("moves a note by exactly the pixels it was dragged", () => {
    const view = { ...camera, zoom: 1.2, yaw: 0.7, pitch: -0.4 };
    const note = { x: 80, y: -40, z: 120 };
    const before = projector(view, size)(note);
    const by = unproject(view, 35, -22, before.scale);
    const after = projector(view, size)({ x: note.x + by.x, y: note.y + by.y, z: note.z + by.z });
    expect(after.x - before.x).toBeCloseTo(35, 2);
    expect(after.y - before.y).toBeCloseTo(-22, 2);
  });

  it.each([size, { width: 360, height: 520 }])("fits every note at any angle in %o", (canvas) => {
    const placed = settled().map((n) => ({ ...n, r: bodyRadius(n) }));
    for (const yaw of [homeAngle(placed).yaw, 1.4, 3, -2.2]) {
      const view = frame({ ...camera, yaw, pitch: 0.3 }, canvas, placed, { x: 40, y: 40 }, 5);
      const seen = placeNodes(placed, view, canvas);
      const left = Math.min(...seen.map((p) => p.x - p.r));
      const right = Math.max(...seen.map((p) => p.x + p.r));
      const top = Math.min(...seen.map((p) => p.y - p.r));
      const bottom = Math.max(...seen.map((p) => p.y + p.r));
      expect(left).toBeGreaterThan(38);
      expect(right).toBeLessThan(canvas.width - 38);
      expect(top).toBeGreaterThan(38);
      expect(bottom).toBeLessThan(canvas.height - 38);
      // Close enough to touch the margins in one direction.
      expect(Math.min(left, canvas.width - right, top, canvas.height - bottom)).toBeLessThan(48);
    }
  });

  it("travels the short way round", () => {
    const half = between({ ...camera, yaw: 3 }, { ...camera, yaw: -3 }, 0.5);
    expect(Math.abs(Math.cos(half.yaw) + 1)).toBeLessThan(0.01);
  });

  it("picks the note in front, and ignores one behind the camera", () => {
    const [a, b] = seedLayout(data.nodes);
    const at = (n: LayoutNode, z: number) => ({ ...n, x: 0, y: 0, z });
    expect(pickNode(placeNodes([at(a, -80), at(b, 80)], camera, size), 450, 300)).toBe(b.id);
    expect(pickNode(placeNodes([at(a, 80), at(b, -80)], camera, size), 450, 300)).toBe(a.id);
    expect(pickNode(placeNodes([at(a, 5000), at(b, 0)], camera, size), 450, 300)).toBe(b.id);
    expect(pickNode(placeNodes([at(a, 0)], camera, size), 20, 20)).toBeUndefined();
  });
});

describe("graph view", () => {
  let reduced = false;
  beforeEach(() => {
    reduced = false;
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => undefined)));
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: reduced && query.includes("reduced-motion"),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(private changed: () => void) {}
        observe() {
          this.changed();
        }
        disconnect() {}
      },
    );
    Object.defineProperty(document, "fonts", { configurable: true, value: { ready: Promise.resolve() } });
    HTMLCanvasElement.prototype.getContext = vi.fn(() => null) as never;
    HTMLCanvasElement.prototype.setPointerCapture = vi.fn();
    HTMLCanvasElement.prototype.getBoundingClientRect = () => new DOMRect(0, 0, size.width, size.height);
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    Reflect.deleteProperty(document, "fonts");
    for (const key of ["getContext", "setPointerCapture", "getBoundingClientRect"])
      Reflect.deleteProperty(HTMLCanvasElement.prototype, key);
  });

  /** What the tests look at inside a viewport. */
  type Inside = { nodes: LayoutNode[]; camera: Camera };

  async function open(onSelect = vi.fn()) {
    const canvas = document.createElement("canvas");
    const viewport = new GraphViewport(canvas, onSelect);
    viewport.layout(data);
    const inside = viewport as unknown as Inside;
    await vi.waitFor(() => expect(inside.nodes.length).toBe(data.nodes.length));
    const spot = (id: string) => placeNodes(inside.nodes, inside.camera, size).find((p) => p.node.id === id)!;
    const press = (type: string, x: number, y: number, init: PointerEventInit = {}) =>
      fireEvent(canvas, new PointerEvent(type, { pointerId: 1, clientX: x, clientY: y, bubbles: true, cancelable: true, ...init }));
    return { canvas, viewport, inside, spot, press, onSelect };
  }

  it("selects on click, moves a dragged note, and turns or slides on an empty drag", async () => {
    const { inside, spot, press, onSelect, viewport } = await open();
    const start = spot("product");
    press("pointerdown", start.x, start.y);
    press("pointerup", start.x, start.y);
    expect(onSelect).toHaveBeenCalledExactlyOnceWith("product");

    press("pointerdown", start.x, start.y);
    press("pointermove", start.x + 40, start.y + 25);
    press("pointerup", start.x + 40, start.y + 25);
    expect(spot("product").x).toBeCloseTo(start.x + 40, 1);
    expect(spot("product").y).toBeCloseTo(start.y + 25, 1);
    expect(onSelect).toHaveBeenCalledTimes(1);

    const before = inside.camera;
    press("pointerdown", 4, 4);
    press("pointermove", 64, 4);
    press("pointerup", 64, 4);
    expect(inside.camera.yaw).toBeGreaterThan(before.yaw);
    expect(inside.camera.x).toBe(before.x);

    const turned = inside.camera;
    press("pointerdown", 4, 4, { shiftKey: true });
    press("pointermove", 64, 4, { shiftKey: true });
    press("pointerup", 64, 4);
    expect(inside.camera.yaw).toBe(turned.yaw);
    expect(inside.camera.x).not.toBe(turned.x);
    viewport.destroy();
  });

  it("turns with the arrow keys and returns home", async () => {
    reduced = true;
    const { canvas, inside, viewport } = await open();
    const home = inside.camera;
    viewport.turn(1);
    expect(inside.camera.yaw).toBeCloseTo(home.yaw + Math.PI / 6);
    viewport.turn(-1);
    expect(inside.camera.yaw).toBeCloseTo(home.yaw);
    fireEvent.keyDown(canvas, { key: "ArrowRight" });
    fireEvent.keyDown(canvas, { key: "+" });
    expect(inside.camera.yaw).toBeGreaterThan(home.yaw);
    expect(inside.camera.zoom).toBeGreaterThan(home.zoom);
    fireEvent.keyDown(canvas, { key: "0" });
    expect(inside.camera.yaw).toBeCloseTo(home.yaw);
    expect(inside.camera.zoom).toBeCloseTo(home.zoom);
    viewport.destroy();
  });

  it("changes views at once with reduced motion, and glides without it", async () => {
    const { inside, viewport } = await open();
    viewport.setView("2d");
    expect(inside.camera.depth).toBe(1);
    await vi.waitFor(() => expect(inside.camera.depth).toBe(0), { timeout: 2000 });
    reduced = true;
    viewport.setView("3d");
    expect(inside.camera.depth).toBe(1);
    viewport.destroy();
  });

  function Harness({ shown }: { shown: boolean }) {
    const state = useWorkspaceState();
    const [selection, select] = useState<{ id: string } | null>(null);
    return (
      <SWRConfig value={{ provider: () => new Map() }}>
        <WorkspaceContext.Provider value={state}>
          {shown && (
            <KnowledgeGraph
              data={data}
              selection={selection}
              onSelect={(id) => select(id ? { id } : null)}
              matches={new Set()}
            />
          )}
        </WorkspaceContext.Provider>
      </SWRConfig>
    );
  }

  it("opens in 3D and remembers 2D while another tab is open", async () => {
    const { rerender } = render(<Harness shown />);
    const option = (name: string) =>
      within(screen.getByRole("radiogroup", { name: "Graph dimensions" })).getByRole("radio", { name });
    expect(option("3D scene").getAttribute("aria-checked")).toBe("true");
    await act(async () => void fireEvent.click(option("2D map")));
    expect(option("2D map").getAttribute("aria-checked")).toBe("true");
    rerender(<Harness shown={false} />);
    rerender(<Harness shown />);
    expect(option("2D map").getAttribute("aria-checked")).toBe("true");
  });

  it("keeps the graph mounted in full screen and releases covered controls on Escape", () => {
    render(<div><button>Outside</button><Harness shown /></div>);
    const canvas = screen.getByRole("application");
    const outside = screen.getByText("Outside");
    fireEvent.click(screen.getByRole("button", { name: "Full screen knowledge graph" }));
    expect(outside.closest("[inert]")).not.toBeNull();
    expect(screen.getByRole("application")).toBe(canvas);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(outside.closest("[inert]")).toBeNull();
    expect(screen.getByRole("application")).toBe(canvas);
    expect(screen.getByRole("button", { name: "Full screen knowledge graph" })).toBeDefined();
  });

  it("opens the real page of a note chosen from the list", async () => {
    render(<Harness shown />);
    await act(async () => void fireEvent.change(screen.getByLabelText("Locate a node"), { target: { value: "customers" } }));
    const detail = within(screen.getByRole("complementary", { name: "Selected page" }));
    expect(detail.getByRole("link", { name: /Open page/ }).getAttribute("href")).toBe("/knowledge/customers");
  });
});
