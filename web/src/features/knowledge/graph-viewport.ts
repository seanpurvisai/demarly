import { graphPalette, paintGraph, type Camera, type GraphColors, type Rect } from "./graph-drawing";
import {
  layoutSimulation,
  nodeRadius,
  seedLayout,
  type GraphData,
  type GraphEdge,
  type LayoutNode,
  type Point,
} from "./graph-model";

const midpoint = (a: Point, b: Point) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);

export class GraphViewport {
  /** New theme colours (from useThemeColors). Drawing waits until the first set arrives. */
  setColors(colors: GraphColors) {
    if (!colors["--foreground"]) return;
    this.palette = graphPalette(colors, this.font);
    this.draw();
  }

  private width = 1;
  private height = 1;
  private camera: Camera = { x: 0, y: 0, zoom: 1 };
  private autoFit = true;
  private nodes: LayoutNode[] = [];
  private edges: GraphEdge[] = [];
  private selected: string | null = null;
  private hovered: string | null = null;
  private matches: ReadonlySet<string> = new Set();
  private pointers = new Map<number, Point>();
  private drag: { id?: string; start: Point; moved: boolean } | null = null;
  private boxes = new Map<string, Rect>();
  private drawFrame = 0;
  private layoutFrame = 0;
  private resize: ResizeObserver;
  private palette: ReturnType<typeof graphPalette> | null = null;
  private font: string;
  private listeners = new AbortController();

  constructor(
    private canvas: HTMLCanvasElement,
    onSelect: (id: string) => void,
  ) {
    this.font = getComputedStyle(canvas).fontFamily;
    this.resize = new ResizeObserver(() => {
      const bounds = canvas.getBoundingClientRect();
      this.width = bounds.width;
      this.height = bounds.height;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(this.width * dpr);
      canvas.height = Math.round(this.height * dpr);
      if (this.autoFit) this.fit();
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
        if (e.button !== 0) return;
        const p = point(e);
        this.pointers.set(e.pointerId, p);
        canvas.setPointerCapture(e.pointerId);
        this.drag = { start: p, id: this.pointers.size === 1 ? this.hit(p) : undefined, moved: this.pointers.size > 1 };
        canvas.style.cursor = "grabbing";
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
            node.x += (p.x - from.x) / this.camera.zoom;
            node.y += (p.y - from.y) / this.camera.zoom;
            this.autoFit = false;
          } else this.pan(from, p);
        }
        this.draw();
      },
      { signal },
    );
    const end = (e: PointerEvent) => {
      if (!this.pointers.delete(e.pointerId)) return;
      if (e.type === "pointerup" && !this.drag?.moved && this.drag?.id) onSelect(this.drag.id);
      const remaining = [...this.pointers.values()][0];
      this.drag = remaining ? { start: remaining, moved: true } : null;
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
    document.fonts.ready.then(() => {
      if (!signal.aborted) this.draw();
    });
  }

  layout(data: GraphData) {
    cancelAnimationFrame(this.layoutFrame);
    const previous = new Map(this.nodes.map((n) => [n.id, { x: n.x, y: n.y }]));
    const nodes = seedLayout(data.nodes, previous);
    const simulation = layoutSimulation(nodes, data.edges);
    // Compute in frame-sized batches. Publish only the settled positions, including in reduced motion.
    let ticks = 0;
    const step = () => {
      const start = performance.now();
      do {
        simulation.tick();
        ticks++;
      } while (ticks < 78 && performance.now() - start < 7);
      if (ticks < 78) {
        this.layoutFrame = requestAnimationFrame(step);
        return;
      }
      this.nodes = nodes;
      this.boxes.clear();
      if (this.autoFit) this.fit();
      if (this.selected) this.focus(this.selected);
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

  focus(id: string) {
    const node = this.nodes.find((n) => n.id === id);
    if (!node) return;
    this.autoFit = false;
    this.camera = { x: node.x, y: node.y, zoom: Math.max(this.camera.zoom, 1) };
    this.draw();
  }

  fit() {
    this.autoFit = true;
    if (!this.nodes.length) return;
    const xs = this.nodes.map((n) => n.x),
      ys = this.nodes.map((n) => n.y);
    const left = Math.min(...xs),
      right = Math.max(...xs),
      top = Math.min(...ys),
      bottom = Math.max(...ys);
    // Refit both portrait and landscape canvases, including after a resize.
    // Keep the scale of node glyphs circular by stretching positions only.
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
    const zoom = Math.max(
      0.06,
      Math.min(
        1.65,
        (this.width - 96) / Math.max(64, right - left + 48),
        (this.height - 88) / Math.max(64, spanY + 40),
      ),
    );
    this.camera = { x: (left + right) / 2, y: (top + bottom) / 2, zoom };
    this.draw();
  }

  zoom(factor: number, center: Point = { x: this.width / 2, y: this.height / 2 }) {
    const old = this.camera.zoom;
    const zoom = Math.max(0.06, Math.min(4.5, old * factor));
    this.camera.x += (center.x - this.width / 2) * (1 / old - 1 / zoom);
    this.camera.y += (center.y - this.height / 2) * (1 / old - 1 / zoom);
    this.camera.zoom = zoom;
    this.autoFit = false;
    this.draw();
  }

  private pan(from: Point, to: Point) {
    this.camera.x -= (to.x - from.x) / this.camera.zoom;
    this.camera.y -= (to.y - from.y) / this.camera.zoom;
    this.autoFit = false;
  }

  private hit(p: Point) {
    for (const n of this.nodes) {
      const x = (n.x - this.camera.x) * this.camera.zoom + this.width / 2,
        y = (n.y - this.camera.y) * this.camera.zoom + this.height / 2;
      if (Math.hypot(x - p.x, y - p.y) <= Math.max(8, Math.min(35, nodeRadius(n) * this.camera.zoom)) + 3) return n.id;
    }
    for (const [id, b] of this.boxes) {
      if (p.x >= b.x && p.y >= b.y && p.x <= b.x + b.w && p.y <= b.y + b.h) return id;
    }
  }

  private draw() {
    if (this.drawFrame) return;
    this.drawFrame = requestAnimationFrame(() => {
      this.drawFrame = 0;
      const ctx = this.canvas.getContext("2d");
      const palette = this.palette;
      if (!ctx || !palette || !this.width || !this.height) return;
      ctx.setTransform(this.canvas.width / this.width, 0, 0, this.canvas.height / this.height, 0, 0);
      this.boxes = paintGraph(ctx, {
        width: this.width,
        height: this.height,
        camera: this.camera,
        nodes: this.nodes,
        edges: this.edges,
        selected: this.selected,
        hovered: this.hovered,
        matches: this.matches,
        palette,
      });
    });
  }

  destroy() {
    this.listeners.abort();
    this.resize.disconnect();
    cancelAnimationFrame(this.drawFrame);
    cancelAnimationFrame(this.layoutFrame);
  }
}
