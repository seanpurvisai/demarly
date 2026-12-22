"use client";
import "@xyflow/react/dist/style.css";
import "./agent-map.css";

import {
  Background, ControlButton, Controls, Handle, Position, ReactFlow, getBezierPath, useReactFlow, useViewportStore,
  type Edge, type EdgeProps, type Node, type NodeProps, type OnNodesChange,
} from "@xyflow/react";
import { LayoutGrid, Maximize2, Minimize2, Scan } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/tooltip";
import { useToast } from "@/components/ui/toast";
import { useFullscreen } from "@/lib/use-fullscreen";
import { useMedia } from "@/lib/use-media";
import { useActiveHandoffs, useNow } from "@/features/handoffs/hooks";

import { useAgents } from "./hooks";
import { agentsApi } from "./api";
import { actionMessage } from "./error-notice";
import { mapCard } from "./map-card";
import { autoLayout, currentWork, departmentLayout, edgeDrop, nodeSize, placeNodes, type Point } from "./map-model";
import type { Agent } from "./types";

type AgentNode = Node<{ agent: Agent; department?: string; specialist: boolean; inlet: number; outlet: number; handoff?: string; reports: number; onOpen: (id: string) => void }, "agent">;
type ReportingEdge = Edge<{ active: boolean; drop: number }, "reporting">;

function AgentCard({ width, height, data: { agent, department, specialist, inlet, outlet, handoff, reports, onOpen }, selected }: NodeProps<AgentNode>) {
  const { getViewport, setViewport } = useReactFlow();
  // Subscribe to two thresholds, not a render for every frame of a zoom gesture.
  const detail = useViewportStore(({ transform: [, , zoom] }) => zoom < 0.52 ? "overview" : zoom < 0.75 ? "compact" : undefined);
  function reveal(card: HTMLButtonElement) {
    if (!card.matches(":focus-visible")) return;
    const canvas = card.closest(".map-canvas")?.getBoundingClientRect();
    if (!canvas) return;
    const bounds = card.getBoundingClientRect();
    const dx = bounds.left < canvas.left + 10 || bounds.right > canvas.right - 10
      ? canvas.left + (canvas.width - bounds.width) / 2 - bounds.left : 0;
    const dy = bounds.top < canvas.top + 60 || bounds.bottom > canvas.bottom - 60
      ? canvas.top + (canvas.height - bounds.height) / 2 - bounds.top : 0;
    if (dx || dy) {
      const { x, y, zoom } = getViewport();
      void setViewport({ x: x + dx, y: y + dy, zoom });
    }
  }

  const card = mapCard(agent, reports, handoff);
  return (
    <>
      {agent.reports_to && <Handle type="target" position={Position.Top} style={{ left: inlet }} isConnectable={false} />}
      <button type="button" className="map-agent-card" data-root={agent.is_orchestrator || undefined} data-active={handoff !== undefined || undefined}
        data-specialist={specialist || undefined} data-lead={!!department || undefined} data-detail={detail} onFocus={(event) => reveal(event.currentTarget)}
        style={{ ...card.style, width, height }} onClick={() => onOpen(agent.id)} aria-pressed={selected} aria-haspopup="dialog"
        aria-label={department ? `${department}. ${card.label} ${reports} subagents.` : card.label}>
        {department && <span className="map-department">{department} <span>{reports} {reports === 1 ? "subagent" : "subagents"}</span></span>}
        {card.body}
      </button>
      {reports > 0 && <Handle type="source" position={Position.Bottom} style={{ left: outlet }} isConnectable={false} />}
    </>
  );
}

/** Down from the manager, one rounded turn above the report, then down into it. */
export function reportingPath(sx: number, sy: number, tx: number, ty: number, drop: number): [string, number, number] {
  const turn = ty - drop;
  if (turn < sy + 6) {
    const [path, x, y] = getBezierPath({ sourceX: sx, sourceY: sy, targetX: tx, targetY: ty, sourcePosition: Position.Bottom, targetPosition: Position.Top });
    return [path, x, y];
  }
  const dx = tx - sx;
  if (Math.abs(dx) < 1) return [`M ${sx} ${sy} L ${tx} ${ty}`, tx, ty - drop / 2];
  const dir = Math.sign(dx);
  const r = Math.min(12, Math.abs(dx) / 2, turn - sy, drop);
  return [
    `M ${sx} ${sy} L ${sx} ${turn - r} Q ${sx} ${turn} ${sx + dir * r} ${turn} L ${tx - dir * r} ${turn} Q ${tx} ${turn} ${tx} ${turn + r} L ${tx} ${ty}`,
    tx,
    ty - drop / 2,
  ];
}

function FlowEdge(props: EdgeProps<ReportingEdge>) {
  const active = props.data?.active ?? false;
  const [path, x, y] = reportingPath(props.sourceX, props.sourceY, props.targetX, props.targetY, props.data?.drop ?? 40);
  return (
    <g className="map-link" data-active={active || undefined} aria-hidden="true">
      <path className="map-link-line" d={path} />
      {active && <>
        <circle className="map-link-marker" r={3.5} fill="var(--accent)">
          <animateMotion path={path} dur="1.8s" repeatCount="indefinite" />
        </circle>
        <g className="map-link-static" transform={`translate(${x} ${y})`}>
          <rect x="-32" y="-10" width="64" height="20" rx="10" fill="var(--surface)" stroke="var(--accent)" />
          <text textAnchor="middle" y="4" fontSize="12" fill="var(--accent)">In flight</text>
        </g>
      </>}
    </g>
  );
}

const nodeTypes = { agent: AgentCard };
const edgeTypes = { reporting: FlowEdge };

const SAVE_DELAY_MS = 700;
const MIN_ZOOM = 0.2;

/** The opening view prioritizes the root. The explicit fit action prioritizes the whole tree. */
function MapCamera({ nodes, rootId, fitRef }: { nodes: AgentNode[]; rootId: string | null; fitRef: React.RefObject<(() => void) | null> }) {
  const { setViewport } = useReactFlow();
  const width = useViewportStore((s) => s.width);
  const height = useViewportStore((s) => s.height);
  const nodesRef = useRef(nodes);
  useEffect(() => { nodesRef.current = nodes; }, [nodes]);

  const frame = useCallback((overview = false) => {
    const list = nodesRef.current;
    if (!width || !height || !list.length) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const n of list) {
      minX = Math.min(minX, n.position.x);
      minY = Math.min(minY, n.position.y);
      maxX = Math.max(maxX, n.position.x + (n.width ?? 0));
      maxY = Math.max(maxY, n.position.y + (n.height ?? 0));
    }
    // Reserve space for the floating toolbar and zoom controls outside the nodes.
    const vertical = width < 600 ? 76 : 68;
    const padding = width < 600 ? 12 : 24;
    const fit = Math.min((width - padding * 2) / (maxX - minX), (height - vertical * 2) / (maxY - minY));
    // On phones the overview keeps short names and logos, with details one tap away.
    const departmentView = list.some((n) => n.data.department);
    const minimum = departmentView ? Math.min(0.52, (width - 10) / (maxX - minX)) : width < 600 ? 0.3 : 0.5;
    const zoom = Math.max(overview ? MIN_ZOOM : minimum, Math.min(1.12, fit));
    const root = list.find((n) => n.id === rootId);
    // Horizontally: centre the whole map when it fits, otherwise the orchestrator.
    const cx = (maxX - minX) * zoom <= width - padding * 2 || !root ? (minX + maxX) / 2 : root.position.x + (root.width ?? 0) / 2;
    const x = width / 2 - cx * zoom;
    // Vertically: centre when it fits, otherwise start at the top so the orchestrator is in view.
    const y = (maxY - minY) * zoom <= height - vertical * 2 ? height / 2 - ((minY + maxY) / 2) * zoom : vertical - minY * zoom;
    const animate = overview && !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    void setViewport({ x, y, zoom }, animate ? { duration: 240 } : undefined);
  }, [width, height, rootId, setViewport]);

  useEffect(() => {
    // Reframe when the canvas resizes, including after expanding or collapsing the rail.
    if (width && height) frame();
  }, [frame, width, height]);
  useEffect(() => {
    fitRef.current = () => frame(true);
  }, [fitRef, frame]);
  return null;
}

type MapProps = { agents: Agent[]; selectedId: string | null; onOpen: (id: string) => void };

export function AgentMap(props: MapProps) {
  const { mutate } = useAgents();
  const active = useActiveHandoffs();
  const now = useNow(active.length > 0, 5000);
  const work = useMemo(() => currentWork(active, now), [active, now]);
  // A slow drag save must finish before a later tidy can clear it.
  const writes = useRef(Promise.resolve());
  const save = useCallback(async (positions: Record<string, Point> | null) => {
    const next = writes.current.then(async () => {
      if (positions) await agentsApi.savePositions(positions);
      else await agentsApi.clearPositions();
    });
    writes.current = next.catch(() => undefined);
    await next;
    await mutate();
  }, [mutate]);
  return <AgentDiagram {...props} work={work} save={save} />;
}

/** Shared renderer. A sample without a persistence callback only changes local state. */
export function AgentDiagram({ agents, selectedId, onOpen, work, save, departments }: MapProps & {
  departments?: ReadonlyMap<string, string>;
  work: ReadonlyMap<string, { title: string }>;
  save?: (positions: Record<string, Point> | null) => Promise<void>;
}) {
  const { toast } = useToast();
  const [dragged, setDragged] = useState<Record<string, Point>>({});
  const [tidying, setTidying] = useState(false);
  const { fullscreen: expanded, toggle: toggleFullscreen } = useFullscreen();
  const expandButton = useRef<HTMLButtonElement>(null);
  // The dialog and inline map use different DOM nodes. Restore focus on the new button.
  const wasExpanded = useRef(false);
  useEffect(() => {
    const restore = wasExpanded.current && !expanded;
    wasExpanded.current = expanded;
    if (restore) {
      const id = requestAnimationFrame(() => expandButton.current?.focus({ preventScroll: true }));
      return () => cancelAnimationFrame(id);
    }
  }, [expanded]);
  const toggleLabel = expanded ? "Exit full screen" : "Full screen";
  const pending = useRef<Record<string, Point>>({});
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const fitRef = useRef<(() => void) | null>(null);

  // Portrait tablets can use their height for two columns instead of shrinking four across.
  const narrow = useMedia("(max-width: 600px), (max-width: 1024px) and (max-aspect-ratio: 9/10)");
  const folded = useMedia("(max-width: 799px)");
  const columns = useMemo(() => departments ? departmentLayout(agents, departments, folded) : null, [agents, departments, folded]);
  const layout = useMemo(() => columns ?? autoLayout(agents, narrow ? 2 : 4), [agents, narrow, columns]);
  const reports = useMemo(() => {
    const counts = new Map<string, number>();
    for (const edge of layout.edges) counts.set(edge.source, (counts.get(edge.source) ?? 0) + 1);
    return counts;
  }, [layout]);

  // Dragging one card must never relocate its neighbours. Place new arrivals only
  // when the roster or the saved positions change, then overlay the live drag.
  const base = useMemo(() => {
    const saved = Object.fromEntries(agents.map((agent) => [agent.id, agent.position]));
    return placeNodes(agents, layout, saved);
  }, [agents, layout]);
  const placed = useMemo(() => ({ ...base, ...dragged }), [base, dragged]);
  // Tidy is offered whenever a card sits somewhere other than its automatic spot.
  const customised = agents.some((a) => {
    const p = placed[a.id];
    const q = layout.positions[a.id];
    return !p || !q || Math.abs(p.x - q.x) > 1 || Math.abs(p.y - q.y) > 1;
  });

  const flush = useCallback(async () => {
    timer.current = null;
    const batch = pending.current;
    pending.current = {};
    if (!Object.keys(batch).length) return;
    try {
      await save?.(batch);
    } catch (err) {
      toast({ title: "Could not save the layout", description: actionMessage(err), tone: "danger" });
    }
  }, [toast, save]);

  // Send anything still waiting when the map goes away.
  useEffect(() => () => {
    if (timer.current) {
      clearTimeout(timer.current);
      void flush();
    }
  }, [flush]);

  const tidy = useCallback(async () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    pending.current = {};
    setTidying(true);
    try {
      // Clearing the saved positions server-side makes the reset survive a reload; with none saved,
      // every card falls back to the automatic hierarchical layout.
      await save?.(null);
      setDragged({});
      requestAnimationFrame(() => fitRef.current?.());
    } catch (err) {
      toast({ title: "Could not tidy the layout", description: actionMessage(err), tone: "danger" });
    } finally {
      setTidying(false);
    }
  }, [save, toast]);

  const rootId = agents.find((a) => a.is_orchestrator)?.id ?? null;
  const nodes = useMemo<AgentNode[]>(
    () => agents.map((agent) => {
      const size = columns?.sizes.get(agent.id) ?? nodeSize(agent);
      const department = columns ? departments?.get(agent.id) : undefined;
      const specialist = !!columns && !department && !agent.is_orchestrator;
      const inlet = specialist ? 30 : size.width / 2;
      const outlet = department ? 6 : size.width / 2;
      // Ports have fixed geometry, including before the browser measures a newly mounted card.
      const handles: AgentNode["handles"] = [
        { type: "target", position: Position.Top, x: inlet - 4, y: -4, width: 8, height: 8 },
        { type: "source", position: Position.Bottom, x: outlet - 4, y: size.height - 4, width: 8, height: 8 },
      ];
      return {
        id: agent.id,
        type: "agent",
        position: placed[agent.id],
        data: { agent, department, specialist, inlet, outlet, handoff: work.get(agent.id)?.title, reports: reports.get(agent.id) ?? 0, onOpen },
        ...size,
        handles,
        measured: size,
        selected: agent.id === selectedId,
        focusable: false,
      };
    }),
    [agents, placed, selectedId, onOpen, work, reports, columns, departments],
  );

  const edges = useMemo<ReportingEdge[]>(() => {
    const byId = new Map(agents.map((a) => [a.id, a]));
    const near = (a: Point | undefined, b: Point | undefined) => !!a && !!b && Math.abs(a.x - b.x) < 1 && Math.abs(a.y - b.y) < 1;
    return layout.edges
      .map((edge): ReportingEdge => {
        const source = byId.get(edge.source)!;
        const s = placed[edge.source];
        const t = placed[edge.target];
        const onLayout = near(s, layout.positions[edge.source]) && near(t, layout.positions[edge.target]);
        const drop = edgeDrop(edge, s.y + nodeSize(source).height, t.y, onLayout);
        return { id: edge.id, source: edge.source, target: edge.target, type: "reporting", data: { active: work.has(edge.target), drop }, focusable: false };
      })
      // Live lines draw last so they sit on top of a shared trunk.
      .sort((a, b) => Number(a.data!.active) - Number(b.data!.active));
  }, [agents, layout, placed, work]);

  const onNodesChange = useCallback<OnNodesChange<AgentNode>>((changes) => {
    for (const c of changes.getByType("position")) {
      if (c.position) setDragged((d) => ({ ...d, [c.id]: c.position as Point }));
    }
  }, []);

  const onNodeDragStop = useCallback(
    (_: unknown, node: AgentNode) => {
      if (!save) return;
      pending.current[node.id] = { x: Math.round(node.position.x), y: Math.round(node.position.y) };
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => void flush(), SAVE_DELAY_MS);
    },
    [flush, save],
  );

  const diagram = (
    <section className="map-frame" aria-label="Agent reporting lines" data-expanded={expanded || undefined} data-columns={!!columns || undefined}>
      <div className="map-toolbar">
        <div className="map-legend" aria-label="Line legend">
          <span><i />Reports to</span>
          {work.size > 0 && <span><i className="map-legend-active" />Work in flight</span>}
        </div>
        <div className="glass-panel map-actions">
          {customised && (
            <Button variant="ghost" size="sm" onClick={() => void tidy()} pending={tidying}
              title="Clear your arrangement and lay the map out again">
              <LayoutGrid size={15} aria-hidden="true" /> Tidy layout
            </Button>
          )}
          <Tooltip content={toggleLabel}>
            <Button ref={expandButton} variant="ghost" size="sm" aria-label={toggleLabel}
              aria-pressed={expanded} onClick={toggleFullscreen}>
              {expanded ? <Minimize2 aria-hidden="true" /> : <Maximize2 aria-hidden="true" />}
              <span>{expanded ? <>Exit<span className="hidden sm:inline"> full screen</span></> : "Full screen"}</span>
            </Button>
          </Tooltip>
        </div>
      </div>
      <div className="map-canvas">
        <ReactFlow<AgentNode, ReportingEdge>
          key={agents.length + ((columns ? folded : narrow) ? "-narrow" : "")}
          className="agent-map-flow"
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onNodesChange={onNodesChange}
          onNodeDragStop={onNodeDragStop}
          nodesDraggable={!tidying}
          nodesConnectable={false}
          nodesFocusable={false}
          edgesFocusable={false}
          elementsSelectable={false}
          minZoom={MIN_ZOOM}
          maxZoom={1.5}
          aria-label="Agent map"
          proOptions={{ hideAttribution: false }}
        >
          <MapCamera nodes={nodes} rootId={rootId} fitRef={fitRef} />
          <Background color="var(--map-dot)" gap={26} size={1.35} />
          <Controls showInteractive={false} showFitView={false} position="bottom-left">
            <ControlButton title="Fit view" aria-label="Fit view" className="react-flow__controls-fitview"
              onClick={() => fitRef.current?.()}>
              <Scan aria-hidden="true" />
            </ControlButton>
          </Controls>
        </ReactFlow>
      </div>
      <p className="map-hint">Drag to arrange · Scroll or pinch to zoom</p>
    </section>
  );

  if (!expanded) return diagram;
  return (
    <Dialog open onOpenChange={(open) => { if (!open) toggleFullscreen(); }}>
      <DialogContent className="h-dvh max-h-dvh w-screen max-w-none rounded-none border-0 p-0" showClose={false}
        initialFocus={expandButton} finalFocus={false}>
        <DialogTitle className="sr-only">Full screen agent map</DialogTitle>
        {diagram}
      </DialogContent>
    </Dialog>
  );
}
