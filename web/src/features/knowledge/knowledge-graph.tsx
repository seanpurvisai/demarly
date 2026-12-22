"use client";

import { ArrowUpRight, Circle, Diamond, FileText, Focus, Maximize2, Minimize2, Minus, Plus, RotateCcw, RotateCw, Square, X } from "lucide-react";
import Link from "@/lib/workspace";
import { useEffect, useMemo, useRef, type ReactNode } from "react";

import { Button, buttonVariants } from "@/components/ui/button";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Working } from "@/components/ui/working";
import { formatCount } from "@/lib/format";
import { useFullscreen } from "@/lib/use-fullscreen";
import { pageHref } from "./api";
import { ErrorNotice } from "./error-notice";
import { edgeLabels, visibleEdges, type EdgeKind, type GraphData, type GraphNode } from "./graph-model";
import { GRAPH_COLOR_VARS } from "./graph-drawing";
import { GraphViewport, type GraphView } from "./graph-viewport";
import { useThemeColors } from "@/components/theme";
import { useWorkspace } from "./workspace-state";
import { usePage } from "./hooks";

const views: { value: GraphView; label: string; ariaLabel: string }[] = [
  { value: "3d", label: "3D", ariaLabel: "3D scene" },
  { value: "2d", label: "2D", ariaLabel: "2D map" },
];

const kinds = Object.keys(edgeLabels) as EdgeKind[];

function GraphPlaceholder() {
  return (
    <div className="kb-empty">
      <svg width="206" height="100" viewBox="0 0 206 100" fill="none" aria-hidden="true">
        <g stroke="var(--control)" strokeLinecap="round">
          <path d="m34 60 55-24 31 36 52-33M89 36l83 3" strokeDasharray="2 4" />
          <path d="m34 60 86 12" />
        </g>
        <g stroke="var(--accent)" fill="var(--selected)" strokeWidth="1.5">
          <rect x="75" y="22" width="28" height="28" rx="7" />
          <circle cx="34" cy="60" r="8" />
          <circle cx="120" cy="72" r="11" />
        </g>
        <path d="M83 32h12m-12 6h8" stroke="var(--accent)" strokeWidth="2" />
        <path d="m172 29 10 10-10 10-10-10Z" fill="var(--surface)" stroke="var(--muted-foreground)" />
      </svg>
      <h3>Your graph starts with a source</h3>
      <p>Drop a file here or add a page in the explorer.</p>
    </div>
  );
}

function NodeDetail({
  node,
  data,
  onSelect,
  onClose,
}: {
  node: GraphNode;
  data: GraphData;
  onSelect: (id: string) => void;
  onClose: () => void;
}) {
  const page = usePage(node.id);
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    panel.current?.focus({ preventScroll: true });
    if (window.matchMedia("(max-width: 720px)").matches) panel.current?.scrollIntoView({ block: "nearest" });
  }, [node.id]);
  const neighbors = useMemo(() => {
    const byId = new Map(data.nodes.map((n) => [n.id, n]));
    return data.edges
      .filter((e) => e.source === node.id || e.target === node.id)
      .map((e) => {
        const outgoing = e.source === node.id;
        const relation =
          e.kind === "link"
            ? outgoing
              ? "Links to"
              : "Linked from"
            : e.kind === "contains"
              ? outgoing
                ? "Contains"
                : "Parent"
              : edgeLabels[e.kind];
        return { target: byId.get(outgoing ? e.target : e.source)!, relation };
      })
      .sort((a, b) => a.relation.localeCompare(b.relation) || a.target.title.localeCompare(b.target.title));
  }, [data, node.id]);
  const excerpt = page.data?.body_md
    .split(/\r?\n/)
    .map((s) => s.trim().replace(/^(?:>|[-*+]|\d+\.)\s+/, ""))
    .filter((s) => s && !/^#{1,6}\s/.test(s))
    .join(" ")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/\[\[([^\]]+)\]\]/g, "$1")
    .slice(0, 300);
  return (
    <aside
      ref={panel}
      tabIndex={-1}
      className="kb-detail"
      aria-label="Selected page"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onClose();
        }
      }}
    >
      <div className="flex items-center justify-between">
        <span className="kb-kind">
          <FileText size={14} />
          {node.kind}
        </span>
        <Button size="icon-sm" variant="ghost" aria-label="Close page details" onClick={onClose}>
          <X />
        </Button>
      </div>
      <h3>{node.title}</h3>
      <p className="text-caption text-muted-foreground">{formatCount(node.record_count, "record")}</p>
      {page.error ? (
        <ErrorNotice error={page.error} onRetry={() => void page.mutate()} />
      ) : !page.data ? (
        <Working label="Loading page" />
      ) : (
        <p className="kb-excerpt">{excerpt || "This page has no body text yet."}</p>
      )}
      <Link className={buttonVariants({ size: "sm" })} href={pageHref(node.id)}>
        Open page <ArrowUpRight aria-hidden="true" />
      </Link>
      <h4>
        Connections <span>{neighbors.length}</span>
      </h4>
      {neighbors.length ? (
        <ul>
          {neighbors.map(({ target, relation }) => (
            <li key={relation + target.id}>
              <button onClick={() => onSelect(target.id)}>
                <span>{target.title}</span>
                <small>{relation}</small>
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-small text-muted-foreground">No connections yet.</p>
      )}
    </aside>
  );
}

export function KnowledgeGraph({
  data,
  selection,
  onSelect,
  matches,
  children,
}: {
  data: GraphData;
  selection: { id: string } | null;
  onSelect: (id: string | null) => void;
  matches: ReadonlySet<string>;
  /** Shown in the graph header, between the title and "Locate a node". */
  children?: ReactNode;
}) {
  const { fullscreen, panel, toggle } = useFullscreen<HTMLElement>();
  const expandLabel = fullscreen ? "Exit full screen knowledge graph" : "Full screen knowledge graph";
  const canvas = useRef<HTMLCanvasElement>(null);
  const viewport = useRef<GraphViewport | null>(null);
  const { enabled, setEnabled, view, setView } = useWorkspace();
  const mode = useRef(view);
  const edges = useMemo(() => visibleEdges(data.edges, enabled), [data, enabled]);
  const hasNodes = data.nodes.length > 0;
  const selectedNode = data.nodes.find((n) => n.id === selection?.id);
  const options = useMemo(() => [...data.nodes].sort((a, b) => a.title.localeCompare(b.title)), [data.nodes]);
  useEffect(() => {
    if (!canvas.current) return;
    const graph = new GraphViewport(canvas.current, onSelect, mode.current);
    viewport.current = graph;
    return () => {
      graph.destroy();
      viewport.current = null;
    };
  }, [hasNodes, onSelect]);
  useEffect(() => {
    mode.current = view;
    viewport.current?.setView(view);
  }, [view]);
  const colors = useThemeColors(GRAPH_COLOR_VARS);
  useEffect(() => {
    viewport.current?.setColors(colors);
  }, [colors, hasNodes, onSelect]);
  useEffect(() => {
    viewport.current?.layout(data);
  }, [data]);
  useEffect(() => {
    viewport.current?.state(edges, selection?.id ?? null, matches);
  }, [edges, selection, matches]);
  useEffect(() => {
    if (selection) viewport.current?.focus(selection.id);
    else viewport.current?.overview(); // closing the details brings the whole map back
  }, [selection]);
  const toggleEdge = (kind: EdgeKind) =>
    setEnabled((prev) => {
      const next = new Set(prev);
      if (!next.delete(kind)) next.add(kind);
      return next;
    });
  return (
    <section ref={panel} className="kb-graph" data-expanded={fullscreen || undefined} aria-labelledby="graph-title">
      <header className="kb-graph-head">
        <div className="flex items-center gap-3">
          <div>
            <h2 id="graph-title">Knowledge graph</h2>
            <p aria-live="polite">
              {formatCount(data.nodes.length, "node")} · {formatCount(edges.length, "connection")}
              {matches.size > 0 && " · " + formatCount(matches.size, "matched page")}
            </p>
          </div>
        </div>
        {children}
        <div className="kb-graph-actions">
          {hasNodes && (
            <label className="kb-locate">
              <span className="sr-only">Locate a node</span>
              <select value={selectedNode?.id ?? ""} onChange={(e) => onSelect(e.target.value || null)}>
                <option value="">Locate…</option>
                {options.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.title}
                  </option>
                ))}
              </select>
            </label>
          )}
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={expandLabel}
            title={expandLabel}
            aria-pressed={fullscreen}
            onClick={toggle}
          >
            {fullscreen ? <Minimize2 /> : <Maximize2 />}
          </Button>
        </div>
      </header>
      <div className={"kb-stage" + (selectedNode ? " kb-inspecting" : "")}>
        <div className="kb-map" data-spatial={view === "3d" || undefined}>
          {hasNodes ? (
            <>
              <canvas
                ref={canvas}
                role="application"
                tabIndex={0}
                aria-label="Interactive knowledge graph. Use Locate a node to explore by keyboard."
                aria-describedby="graph-keys"
              />
              <p id="graph-keys" className="sr-only">
                {view === "3d"
                  ? "Arrow keys turn the scene. Shift and arrow keys move it."
                  : "Arrow keys move the map."}{" "}
                Plus and minus zoom. Zero fits the graph to the view.
              </p>
              {view === "3d" && (
                <span className="kb-turn-hint" aria-hidden="true">Drag to rotate · Shift + drag to pan</span>
              )}
              <div className="kb-camera glass-panel" role="group" aria-label="Graph view">
                <SegmentedControl
                  aria-label="Graph dimensions"
                  size="sm"
                  variant="tray"
                  options={views}
                  value={view}
                  onChange={setView}
                />
                {view === "3d" && (
                  <>
                    <Button size="icon-sm" variant="ghost" title="Rotate left" aria-label="Rotate left"
                      onClick={() => viewport.current?.turn(-1)}>
                      <RotateCcw />
                    </Button>
                    <Button size="icon-sm" variant="ghost" title="Rotate right" aria-label="Rotate right"
                      onClick={() => viewport.current?.turn(1)}>
                      <RotateCw />
                    </Button>
                  </>
                )}
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label="Zoom out"
                  title="Zoom out"
                  onClick={() => viewport.current?.zoom(1 / 1.25)}
                >
                  <Minus />
                </Button>
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label="Zoom in"
                  title="Zoom in"
                  onClick={() => viewport.current?.zoom(1.25)}
                >
                  <Plus />
                </Button>
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label="Fit to view"
                  title="Fit to view"
                  onClick={() => viewport.current?.home()}
                >
                  <Focus />
                </Button>
              </div>
            </>
          ) : (
            <GraphPlaceholder />
          )}
        </div>
        {selectedNode && (
          <NodeDetail
            node={selectedNode}
            data={data}
            onSelect={onSelect}
            onClose={() => {
              onSelect(null);
              canvas.current?.closest("section")?.querySelector("select")?.focus();
            }}
          />
        )}
      </div>
      <footer className="kb-legend">
        <div className="kb-symbols" aria-label="Node kinds">
          <span>
            <Square />
            Source
          </span>
          <span>
            <Circle />
            Page
          </span>
          <span>
            <Diamond />
            Index
          </span>
        </div>
        <div className="kb-edge-filters" role="group" aria-label="Visible connection types">
          {kinds
            .filter((k) => k !== "derived" || data.edges.some((e) => e.kind === k))
            .map((k) => (
              <button
                key={k}
                aria-pressed={enabled.has(k)}
                onClick={() => toggleEdge(k)}
                title={k === "related" ? "Pages sharing at least three indexed terms" : edgeLabels[k]}
              >
                <i data-kind={k} />
                {edgeLabels[k]}
              </button>
            ))}
        </div>
      </footer>
    </section>
  );
}
