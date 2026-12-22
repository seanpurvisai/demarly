import { MAX_ZOOM, MIN_ZOOM, between, frame, homeAngle, orbit, unproject, type Camera } from "./graph-camera";
import { graphPalette, paintGraph, type GraphColors, type Palette, type Rect } from "./graph-drawing";
import {
  depthSimulation,
  layoutSimulation,
  nodeRadius,
  seedLayout,
  type GraphData,
  type GraphEdge,
  type LayoutNode,
  type Point,
} from "./graph-model";
import { bodyRadius, paintScene, pickNode, placeNodes } from "./graph-scene";

export type GraphView = "3d" | "2d";

const midpoint = (a: Point, b: Point) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);
const PLANE_TICKS = 78;
const DEPTH_TICKS = 54;
const GLIDE_MS = 420;

export class GraphViewport {
  /** New theme colours (from useThemeColors). Drawing waits until the first set arrives. */
  setColors(colors: GraphColors) {
    if (!colors["--foreground"]) return;
    this.palette = graphPalette(colors, this.font);
    this.draw();
  }

  private width = 1;
  private height = 1;
  private camera: Camera;
  private autoFit = true;
  private nodes: LayoutNode[] = [];
  private edges: GraphEdge[] = [];
  private selected: string | null = null;
  private hovered: string | null = null;
  private matches: ReadonlySet<string> = new Set();
  private pointers = new Map<number, Point>();
  private drag: { id?: string; start: Point; moved: boolean; pan: boolean } | null = null;
  private boxes = new Map<string, Rect>();
  private sides = new Map<string, number>();
  private drawFrame = 0;
  private layoutFrame = 0;
  private glide: { from: Camera; to: Camera; start: number } | null = null;
  private resize: ResizeObserver;
  private palette: Palette | null = null;
  private font: string;
  private listeners = new AbortController();

  constructor(
    private canvas: HTMLCanvasElement,
    onSelect: (id: string) => void,
    private view: GraphView = "3d",
  ) {
    this.camera = { x: 0, y: 0, z: 0, zoom: 1, ...homeAngle([]), depth: this.flat ? 0 : 1 };
    this.font = getComputedStyle(canvas).fontFamily;
    this.resize = new ResizeObserver(() => {
      const bounds = canvas.getBoundingClientRect();
      this.width = bounds.width;
      this.height = bounds.height;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(this.width * dpr);
      canvas.height = Math.round(this.height * dpr);
      if (this.autoFit) {
        // Opening or closing the details resizes the canvas mid-journey: change where it is heading.
        const glide = this.glide;
        this.settle();
        this.fit();
        if (glide) {
          this.glide = { ...glide, to: this.camera };
          this.camera = glide.from;
        }
      }
      this.draw();
    });
    this.resize.observe(canvas);
    const { signal } = this.listeners;
    const point = (e: MouseEvent) => {
      const bounds = canvas.getBoundingClientRect();
      return { x: e.clientX - bounds.left, y: e.clientY - bounds.top };
    };
    canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        this.zoom(Math.exp(-Math.max(-160, Math.min(160, e.deltaY * (e.deltaMode === 1 ? 16 : 1))) * 0.0025), point(e));
      },
      { passive: false, signal },
    );
    canvas.addEventListener(
      "pointerdown",
      (e) => {
        // In 3D a plain drag turns the scene, so the right button or Shift moves it sideways.
        const pan = !this.flat && (e.button === 2 || (e.button === 0 && e.shiftKey));
        if (e.button !== 0 && !pan) return;
        this.halt();
        const p = point(e);
        this.pointers.set(e.pointerId, p);
        canvas.setPointerCapture(e.pointerId);
        const single = this.pointers.size === 1;
        this.drag = { start: p, id: single && !pan ? this.hit(p) : undefined, moved: !single, pan };
        canvas.style.cursor = "grabbing";
      },
      { signal },
    );
    canvas.addEventListener(
      "contextmenu",
      (e) => {
        if (!this.flat) e.preventDefault();
      },
      { signal },
    );
    canvas.addEventListener(
      "pointermove",
      (e) => {
        const p = point(e);
        const old = this.pointers.get(e.pointerId);
        if (!old || !this.drag) {
          const hovered = this.hit(p) ?? null;
          if (this.hovered !== hovered) {
            this.hovered = hovered;
            this.draw();
          }
          canvas.style.cursor = hovered ? "pointer" : "grab";
          return;
        }
        const other = [...this.pointers].find(([id]) => id !== e.pointerId)?.[1];
        this.pointers.set(e.pointerId, p);
        if (other) {
          const before = midpoint(old, other),
            after = midpoint(p, other);
          this.zoom(distance(p, other) / Math.max(1, distance(old, other)), before);
          this.pan(before, after);
        } else if (this.drag.moved || distance(this.drag.start, p) > 3) {
          const from = this.drag.moved ? old : this.drag.start;
          this.drag.moved = true;
          const node = this.nodes.find((n) => n.id === this.drag?.id);
          if (node) {
            // Keep the note under the pointer: a far one moves more of the layout per pixel.
            const scale = this.place([node])[0].scale;
            const by = unproject(this.camera, p.x - from.x, p.y - from.y, scale);
            node.x += by.x;
            node.y += by.y;
            node.z += by.z;
            this.autoFit = false;
          } else if (this.flat || this.drag.pan) this.pan(from, p);
          else this.rotate(p.x - from.x, p.y - from.y);
        }
        this.draw();
      },
      { signal },
    );
    const end = (e: PointerEvent) => {
      if (!this.pointers.delete(e.pointerId)) return;
      if (e.type === "pointerup" && !this.drag?.moved && this.drag?.id) onSelect(this.drag.id);
      const remaining = [...this.pointers.values()][0];
      this.drag = remaining ? { start: remaining, moved: true, pan: false } : null;
      this.hovered = null;
      canvas.style.cursor = "grab";
      this.draw();
    };
    for (const event of ["pointerup", "pointercancel", "lostpointercapture"] as const)
      canvas.addEventListener(event, end, { signal });
    canvas.addEventListener(
      "pointerleave",
      () => {
        this.hovered = null;
        this.draw();
      },
      { signal },
    );
    canvas.addEventListener(
      "keydown",
      (e) => {
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        const arrow = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
        if (arrow) {
          this.halt();
          const [x, y] = arrow;
          if (this.flat || e.shiftKey) this.pan({ x: x * 48, y: y * 48 }, { x: 0, y: 0 });
          else this.rotate(x * 24, y * 24);
          this.draw();
        } else if (e.key === "+" || e.key === "=") this.zoom(1.25);
        else if (e.key === "-") this.zoom(1 / 1.25);
        else if (e.key === "0" || e.key === "Home") this.home();
        else return;
        e.preventDefault();
      },
      { signal },
    );
    document.fonts.ready.then(() => {
      if (!signal.aborted) this.draw();
    });
  }

  private get flat() {
    return this.view === "2d";
  }

  /** Change between the glass scene and the flat map. Notes keep their places on the map. */
  setView(view: GraphView) {
    if (view === this.view) return;
    const from = this.camera;
    this.settle();
    this.view = view;
    this.sides.clear();
    this.camera = { ...this.camera, depth: this.flat ? 0 : 1 };
    if (this.autoFit || !this.selected) this.fit();
    else this.aim(this.selected);
    this.glideFrom(from);
  }

  layout(data: GraphData) {
    cancelAnimationFrame(this.layoutFrame);
    const previous = new Map(this.nodes.map((n) => [n.id, { x: n.x, y: n.y, z: n.z }]));
    const nodes = seedLayout(data.nodes, previous);
    const simulation = layoutSimulation(nodes, data.edges);
    let depth: ReturnType<typeof depthSimulation> | null = null;
    // Compute in frame-sized batches. Publish only the settled positions, including in reduced motion.
    let ticks = 0;
    const step = () => {
      const start = performance.now();
      do {
        if (ticks < PLANE_TICKS) simulation.tick();
        else (depth ??= depthSimulation(nodes, data.edges)).tick();
        ticks++;
      } while (ticks < PLANE_TICKS + DEPTH_TICKS && performance.now() - start < 7);
      if (ticks < PLANE_TICKS + DEPTH_TICKS) {
        this.layoutFrame = requestAnimationFrame(step);
        return;
      }
      depth?.apply();
      this.settle();
      this.nodes = nodes;
      this.boxes.clear();
      // Later changes to the notes keep whatever angle the reader has turned to.
      if (this.autoFit) this.fit(!previous.size);
      if (this.selected) this.aim(this.selected);
      this.draw();
    };
    this.layoutFrame = requestAnimationFrame(step);
  }

  state(edges: GraphEdge[], selected: string | null, matches: ReadonlySet<string>) {
    this.edges = edges;
    this.matches = matches;
    this.selected = selected;
    this.draw();
  }

  /** Bring one note to the middle, keeping the angle. */
  focus(id: string) {
    const from = this.camera;
    this.settle();
    this.aim(id);
    this.glideFrom(from);
  }

  private aim(id: string) {
    const node = this.nodes.find((n) => n.id === id);
    if (!node) return;
    this.autoFit = false;
    this.camera = { ...this.camera, x: node.x, y: node.y, z: node.z, zoom: Math.max(this.camera.zoom, 1) };
    this.draw();
  }

  /** Show the whole graph from the current angle. */
  overview() {
    const from = this.camera;
    this.settle();
    this.fit();
    this.glideFrom(from);
  }

  /** Show the whole graph from the angle it opened at: the way back after turning it. */
  home() {
    this.sides.clear();
    const from = this.camera;
    this.settle();
    this.fit(true);
    this.glideFrom(from);
  }

  /** A step has a button for users who prefer not to drag. */
  turn(direction: -1 | 1) {
    const from = this.camera;
    this.settle();
    this.camera = { ...this.camera, yaw: this.camera.yaw + direction * Math.PI / 6 };
    if (this.autoFit) this.fit();
    else this.draw();
    this.glideFrom(from);
  }

  private fit(home = false) {
    this.autoFit = true;
    if (!this.nodes.length) return;
    const xs = this.nodes.map((n) => n.x),
      ys = this.nodes.map((n) => n.y);
    const left = Math.min(...xs),
      right = Math.max(...xs),
      top = Math.min(...ys),
      bottom = Math.max(...ys);
    // Let the layout use the available height on portrait screens before
    // choosing the opening angle. The two views share this arrangement.
    const spanX = right - left;
    let spanY = bottom - top;
    if (this.nodes.length > 8 && spanX > 0 && spanY > 0 && this.width > 120 && this.height > 120) {
      const ratio = ((this.width - 86) * spanY) / ((this.height - 90) * spanX);
      const center = (top + bottom) / 2;
      if (Math.abs(ratio - 1) > 0.01) {
        for (const n of this.nodes) n.y = center + (n.y - center) / ratio;
        spanY /= ratio;
      }
    }
    if (home) this.camera = { ...this.camera, ...homeAngle(this.solids()) };
    if (this.flat) {
      const zoom = Math.max(
        MIN_ZOOM,
        Math.min(
          1.65,
          (this.width - 96) / Math.max(64, right - left + 48),
          (this.height - 88) / Math.max(64, spanY + 40),
        ),
      );
      this.camera = { ...this.camera, x: (left + right) / 2, y: (top + bottom) / 2, zoom };
    } else {
      this.camera = frame(this.camera, this.size, this.solids(), { x: this.width < 540 ? 30 : 44, y: this.height < 280 ? 32 : 48 }, 1.65);
    }
    this.draw();
  }

  zoom(factor: number, center: Point = { x: this.width / 2, y: this.height / 2 }) {
    this.halt();
    const old = this.camera.zoom;
    const zoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, old * factor));
    const by = 1 / old - 1 / zoom;
    this.shift(unproject(this.camera, (center.x - this.width / 2) * by, (center.y - this.height / 2) * by, 1));
    this.camera.zoom = zoom;
  }

  private pan(from: Point, to: Point) {
    this.shift(unproject(this.camera, from.x - to.x, from.y - to.y));
  }

  private shift(by: { x: number; y: number; z: number }) {
    const { x, y, z } = this.camera;
    this.camera = { ...this.camera, x: x + by.x, y: y + by.y, z: z + by.z };
    this.autoFit = false;
    this.draw();
  }

  private rotate(dx: number, dy: number) {
    this.camera = orbit(this.camera, dx, dy);
  }

  /** Travel to the current camera from an earlier one, or be there at once with reduced motion. */
  private glideFrom(from: Camera) {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches || !this.nodes.length) return;
    this.glide = { from, to: this.camera, start: performance.now() };
    this.camera = from;
    this.draw();
  }

  /** End any travel at its destination, so what follows starts from a whole view. */
  private settle() {
    if (this.glide) this.camera = this.glide.to;
    this.glide = null;
  }

  /** Stop where it is, unless it is between the flat map and the scene. */
  private halt() {
    if (this.glide && this.glide.from.depth === this.glide.to.depth) this.glide = null;
    else this.settle();
  }

  private get size() {
    return { width: this.width, height: this.height };
  }

  private solids() {
    return this.nodes.map((n) => ({ x: n.x, y: n.y, z: n.z, r: bodyRadius(n) }));
  }

  private place(nodes: LayoutNode[]) {
    return placeNodes(nodes, this.camera, this.size);
  }

  private hit(p: Point) {
    if (this.flat) {
      for (const n of this.nodes) {
        const x = (n.x - this.camera.x) * this.camera.zoom + this.width / 2,
          y = (n.y - this.camera.y) * this.camera.zoom + this.height / 2;
        if (Math.hypot(x - p.x, y - p.y) <= Math.max(8, Math.min(35, nodeRadius(n) * this.camera.zoom)) + 3) return n.id;
      }
    } else {
      const id = pickNode(this.place(this.nodes), p.x, p.y);
      if (id) return id;
    }
    for (const [id, b] of this.boxes) {
      if (p.x >= b.x && p.y >= b.y && p.x <= b.x + b.w && p.y <= b.y + b.h) return id;
    }
  }

  private draw() {
    if (this.drawFrame) return;
    this.drawFrame = requestAnimationFrame(() => {
      this.drawFrame = 0;
      if (this.glide) {
        const { from, to, start } = this.glide;
        const t = Math.max(0, Math.min(1, (performance.now() - start) / GLIDE_MS));
        if (t < 1) {
          this.camera = between(from, to, 1 - (1 - t) ** 3);
          this.draw();
        } else this.settle();
      }
      const ctx = this.canvas.getContext("2d");
      const palette = this.palette;
      if (!ctx || !palette || !this.width || !this.height) return;
      const dpr = this.canvas.width / this.width;
      ctx.setTransform(dpr, 0, 0, this.canvas.height / this.height, 0, 0);
      const picture = {
        width: this.width,
        height: this.height,
        camera: this.camera,
        nodes: this.nodes,
        edges: this.edges,
        selected: this.selected,
        hovered: this.hovered,
        matches: this.matches,
        palette,
      };
      // On its way flat the scene stays glass until it lies in the plane.
      this.boxes = this.camera.depth ? paintScene(ctx, picture, this.sides, dpr) : paintGraph(ctx, picture);
    });
  }

  destroy() {
    this.listeners.abort();
    this.resize.disconnect();
    cancelAnimationFrame(this.drawFrame);
    cancelAnimationFrame(this.layoutFrame);
  }
}
