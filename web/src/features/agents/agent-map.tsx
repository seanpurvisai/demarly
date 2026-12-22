"use client";
import "@xyflow/react/dist/style.css";
import "./agent-map.css";
import "./spatial-map.css";

import {
  Background, ControlButton, Controls, Handle, Position, ReactFlow, getBezierPath, useReactFlow, useViewportStore,
  type Edge, type EdgeProps, type Node, type NodeProps, type OnNodesChange,
} from "@xyflow/react";
import { LayoutGrid, Maximize2, Minimize2, Scan } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Tooltip } from "@/components/ui/tooltip";
import { useToast } from "@/components/ui/toast";
import { useFullscreen } from "@/lib/use-fullscreen";
import { useMedia } from "@/lib/use-media";
import { useActiveHandoffs, useNow } from "@/features/handoffs/hooks";

import { useAgents } from "./hooks";
import { agentsApi } from "./api";
import { actionMessage } from "./error-notice";
import { agentToneStyle } from "./agent-logo";
import { mapCard } from "./map-card";
import { OrbitControls, OrbitFloor, useOrbit } from "./map-orbit";
import { spatialBeam, spatialLayout, type Obstacle } from "./spatial-map";
import { autoLayout, currentWork, departmentLayout, edgeDrop, nodeSize, placeNodes, type Point } from "./map-model";
import type { Agent } from "./types";

type AgentNode = Node<{
  agent: Agent;
  department?: string;
  specialist: boolean;
  inlet: number;
  outlet: number;
  diameter?: number;
  handoff?: string;
  reports: number;
  onOpen: (id: string) => void;
  inspect?: (id: string | null) => void;
}, "agent">;
type Beam = { from: number; to: number; tone: React.CSSProperties; obstacles: Obstacle[]; highlighted?: boolean };
type ReportingEdge = Edge<{ active: boolean; drop: number; beam?: Beam }, "reporting">;

function AgentCard({ width, height, data: { agent, department, specialist, inlet, outlet, diameter, handoff, reports, onOpen, inspect }, selected }: NodeProps<AgentNode>) {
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

  const card = mapCard(agent, reports, handoff, diameter ? { diameter, department } : undefined);
  const port = diameter ? { top: diameter / 2, left: inlet, bottom: "auto", transform: "translate(-50%, -50%)" } : undefined;
  return (
    <>
      {agent.reports_to && <Handle type="target" position={Position.Top} style={port ?? { left: inlet }} isConnectable={false} />}
      <button type="button" className="map-agent-card" data-spatial={!!diameter || undefined} data-root={agent.is_orchestrator || undefined} data-active={handoff !== undefined || undefined}
        data-specialist={specialist || undefined} data-lead={!!department || undefined} data-detail={detail}
        onFocus={(event) => { reveal(event.currentTarget); inspect?.(agent.id); }}
        onBlur={() => inspect?.(null)}
        onMouseEnter={() => inspect?.(agent.id)}
        onMouseLeave={() => inspect?.(null)}
        style={{ ...card.style, width, height }} onClick={() => onOpen(agent.id)} aria-pressed={selected} aria-haspopup="dialog"
        aria-label={department ? `${department}. ${card.label} ${reports} subagents.` : card.label}>
        {!diameter && department && <span className="map-department">{department} <span>{reports} {reports === 1 ? "subagent" : "subagents"}</span></span>}
        {card.body}
      </button>
      {reports > 0 && <Handle type="source" position={Position.Bottom} style={port ?? { left: outlet }} isConnectable={false} />}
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
  const beam = props.data?.beam;
  const [path, x, y] = beam
    ? spatialBeam(props.sourceX, props.sourceY, props.targetX, props.targetY, beam.from, beam.to, beam.obstacles)
    : reportingPath(props.sourceX, props.sourceY, props.targetX, props.targetY, props.data?.drop ?? 40);
  return (
    <g className="map-link" data-active={active || undefined} data-highlighted={beam?.highlighted} style={beam?.tone} aria-hidden="true">
      {beam && <path className="map-link-glow" d={path} />}
      <path className="map-link-line" d={path} />
      {active && <>
        <circle className="map-link-marker" r={3.5} fill="var(--accent)">
          <animateMotion path={path} dur="1.8s" repeatCount="indefinite" />
        </circle>
        <g className="map-link-static" transform={`translate(${x} ${y})`}>
          {beam ? <circle r={5} fill="var(--accent)" stroke="var(--map-floor)" strokeWidth={2} /> : <>
            <rect x="-32" y="-10" width="64" height="20" rx="10" fill="var(--surface)" stroke="var(--accent)" />
            <text textAnchor="middle" y="4" fontSize="12" fill="var(--accent)">In flight</text>
          </>}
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
function MapCamera({ nodes, rootId, fitRef, restingAngle }: {
  nodes: AgentNode[];
  rootId: string | null;
  fitRef: React.RefObject<(() => void) | null>;
  restingAngle?: number;
}) {
  const { getViewport, setViewport } = useReactFlow();
  const lastFit = useRef<ReturnType<typeof getViewport> | null>(null);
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
    const spatial = !!list[0]?.data.diameter;
    const vertical = spatial ? (width < 600 ? 64 : 60) : width < 600 ? 76 : 68;
    const padding = width < 600 ? 12 : 24;
    const fit = Math.min((width - padding * 2) / (maxX - minX), (height - vertical * 2) / (maxY - minY));
    // On phones the overview keeps short names and logos, with details one tap away.
    const departmentView = list.some((n) => n.data.department);
    const minimum = spatial ? MIN_ZOOM : departmentView ? Math.min(0.52, (width - 10) / (maxX - minX)) : width < 600 ? 0.3 : 0.5;
    const zoom = Math.max(overview ? MIN_ZOOM : minimum, Math.min(spatial ? 1.23 : 1.12, fit));
    const root = list.find((n) => n.id === rootId);
    // Horizontally: centre the whole map when it fits, otherwise the orchestrator.
    const cx = (maxX - minX) * zoom <= width - padding * 2 || !root ? (minX + maxX) / 2 : root.position.x + (root.width ?? 0) / 2;
    const x = width / 2 - cx * zoom;
    // Vertically: centre when it fits, otherwise start at the top so the orchestrator is in view.
    const y = (maxY - minY) * zoom <= height - vertical * 2 ? height / 2 - ((minY + maxY) / 2) * zoom : vertical - minY * zoom;
    const animate = overview && !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    lastFit.current = { x, y, zoom };
    void setViewport(lastFit.current, animate ? { duration: 240 } : undefined);
  }, [width, height, rootId, setViewport]);

  useEffect(() => {
    // Reframe when the canvas resizes, including after expanding or collapsing the rail.
    if (width && height) frame();
  }, [frame, width, height]);
  useEffect(() => {
    // Follow the silhouette at the end of a turn only while the map is fitted.
    // A manually zoomed or panned viewport stays where the user left it.
    const last = lastFit.current;
    if (restingAngle === undefined || !last) return;
    const { x, y, zoom } = getViewport();
    if (Math.abs(x - last.x) < 1 && Math.abs(y - last.y) < 1 && Math.abs(zoom - last.zoom) < 0.001) frame();
  }, [restingAngle, getViewport, frame]);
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
  const [dimension, setDimension] = useState<"2D" | "3D">("3D");
  const orbit = useOrbit();
  const [inspected, setInspected] = useState<string | null>(null);
  const [offsets, setOffsets] = useState<Record<string, Point>>({});
  const [dragged, setDragged] = useState<Record<string, Point>>({});
  const [tidying, setTidying] = useState(false);
  const { fullscreen: expanded, toggle: toggleFullscreen } = useFullscreen();
  const expandButton = useRef<HTMLButtonElement>(null);
  // The dialog and inline map use different DOM nodes. Restore focus on the new button.
  const wasExpanded = useRef(false);
  useEffect(() => {
    if (expanded) wasExpanded.current = true;
    // Some browsers leave native full screen before the agent sheet sees
    // Escape. Let the sheet retain keyboard focus until it closes.
    if (expanded || selectedId || !wasExpanded.current) return;
    const id = requestAnimationFrame(() => {
      wasExpanded.current = false;
      expandButton.current?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(id);
  }, [expanded, selectedId]);
  const toggleLabel = expanded ? "Exit full screen" : "Full screen";
  const pending = useRef<Record<string, Point>>({});
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const fitRef = useRef<(() => void) | null>(null);

  // Portrait tablets can use their height for two columns instead of shrinking four across.
  const narrow = useMedia("(max-width: 600px), (max-width: 1024px) and (max-aspect-ratio: 9/10)");
  const folded = useMedia("(max-width: 799px)");
  const columns = useMemo(() => departments ? departmentLayout(agents, departments, folded) : null, [agents, departments, folded]);
  const layout = useMemo(() => columns ?? autoLayout(agents, narrow ? 2 : 4), [agents, narrow, columns]);
  const portrait = folded || narrow;
  const scene = useMemo(() => dimension === "3D" ? spatialLayout(agents, layout.edges, orbit.angle, portrait) : null,
    [agents, layout, dimension, orbit.angle, portrait]);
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
  const customised = scene ? agents.some((a) => offsets[a.id]) : agents.some((a) => {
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

  const tidy = async () => {
    if (scene) {
      setOffsets({});
      requestAnimationFrame(() => fitRef.current?.());
      return;
    }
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
  };

  // A 3D drag is a temporary offset from the projected site. Only the 2D
  // editor owns saved positions, so trying an angle or a layout cannot clear them.
  const rootId = agents.find((a) => a.is_orchestrator)?.id ?? null;
  const nodes = useMemo<AgentNode[]>(
    () => agents.map((agent) => {
      const site = scene?.sites.get(agent.id);
      const offset = offsets[agent.id];
      const { width, height } = site ?? columns?.sizes.get(agent.id) ?? nodeSize(agent);
      const size = { width, height };
      const department = columns ? departments?.get(agent.id) : undefined;
      const specialist = !!columns && !department && !agent.is_orchestrator;
      const inlet = !site && specialist ? 30 : width / 2;
      const outlet = !site && department ? 6 : width / 2;
      const anchor = site && site.diameter / 2;
      // Ports have fixed geometry, including before the browser measures a newly mounted card.
      const handles: AgentNode["handles"] = [
        { type: "target", position: Position.Top, x: inlet - 4, y: (anchor ?? 0) - 4, width: 8, height: 8 },
        { type: "source", position: Position.Bottom, x: outlet - 4, y: (anchor ?? height) - 4, width: 8, height: 8 },
      ];
      return {
        id: agent.id,
        type: "agent",
        position: site ? { x: site.x + (offset?.x ?? 0), y: site.y + (offset?.y ?? 0) } : placed[agent.id],
        zIndex: site ? Math.round(site.depth) + 10000 : undefined,
        data: {
          agent, department, specialist, inlet, outlet, diameter: site?.diameter, handoff: work.get(agent.id)?.title,
          reports: reports.get(agent.id) ?? 0, onOpen, inspect: site ? setInspected : undefined,
        },
        ...size,
        handles,
        measured: size,
        selected: agent.id === selectedId,
        focusable: false,
      };
    }),
    [agents, placed, selectedId, onOpen, work, reports, columns, departments, scene, offsets],
  );

  const edges = useMemo<ReportingEdge[]>(() => {
    const byId = new Map(agents.map((a) => [a.id, a]));
    const obstacles = scene ? nodes.flatMap((n) => {
      const x = n.position.x + n.width! / 2;
      const radius = n.data.diameter! / 2;
      return [
        { id: n.id, x, y: n.position.y + radius, radius: radius + 12 },
        { id: null, x, y: n.position.y + n.height! - 22, radius: 42 },
      ];
    }) : [];
    const near = (a: Point | undefined, b: Point | undefined) => !!a && !!b && Math.abs(a.x - b.x) < 1 && Math.abs(a.y - b.y) < 1;
    return layout.edges
      .map((edge): ReportingEdge => {
        const source = byId.get(edge.source)!;
        const s = placed[edge.source];
        const t = placed[edge.target];
        const onLayout = near(s, layout.positions[edge.source]) && near(t, layout.positions[edge.target]);
        const drop = edgeDrop(edge, s.y + nodeSize(source).height, t.y, onLayout);
        const beam = scene ? {
          from: scene.sites.get(edge.source)!.diameter / 2,
          to: scene.sites.get(edge.target)!.diameter / 2,
          tone: agentToneStyle(source.is_orchestrator ? byId.get(edge.target)! : source),
          obstacles: obstacles.filter((p) => p.id !== edge.target && p.id !== edge.source),
          highlighted: inspected ? edge.source === inspected || edge.target === inspected : undefined,
        } : undefined;
        return { id: edge.id, source: edge.source, target: edge.target, type: "reporting", data: { active: work.has(edge.target), drop, beam }, focusable: false };
      })
      // Live lines draw last so they sit on top of a shared trunk.
      .sort((a, b) => Number(a.data!.active) - Number(b.data!.active));
  }, [agents, layout, placed, work, scene, nodes, inspected]);

  const onNodesChange = useCallback<OnNodesChange<AgentNode>>((changes) => {
    for (const c of changes.getByType("position")) {
      const position = c.position;
      if (!position) continue;
      const site = scene?.sites.get(c.id);
      if (site) {
        const offset = { x: position.x - site.x, y: position.y - site.y };
        setOffsets((d) => ({ ...d, [c.id]: offset }));
      } else setDragged((d) => ({ ...d, [c.id]: position }));
    }
  }, [scene]);

  const onNodeDragStop = useCallback(
    (_: unknown, node: AgentNode) => {
      if (!save || scene) return;
      const p = node.position;
      pending.current[node.id] = { x: Math.round(p.x), y: Math.round(p.y) };
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => void flush(), SAVE_DELAY_MS);
    },
    [flush, save, scene],
  );

  const focused = scene && agents.find((a) => a.id === inspected);
  const manager = focused && agents.find((a) => a.id === focused.reports_to);
  const hint = focused
    ? [focused.name, work.get(focused.id)?.title || focused.title, manager && `Reports to ${manager.name}`].filter(Boolean).join(" · ")
    : scene && customised && save ? "3D moves are temporary · Switch to 2D to save a layout"
    : scene ? "Drag to rotate · Shift + drag to pan · Scroll to zoom" : "Drag to arrange · Scroll or pinch to zoom";
  const diagram = (
    <section className="map-frame" aria-label="Agent reporting lines" data-expanded={expanded || undefined} data-columns={!!columns || undefined} data-spatial={!!scene || undefined} data-portrait={(!!scene && portrait) || undefined}>
      <div className="map-toolbar">
        <div className="map-legend" aria-label="Line legend">
          <span><i />Reports to</span>
          {work.size > 0 && <span><i className="map-legend-active" />Work in flight</span>}
        </div>
        <div className="map-tools">
          <SegmentedControl<"2D" | "3D"> aria-label="Map dimension" size="sm" variant="tray"
            value={dimension} onChange={(next) => { setInspected(null); setDimension(next); }} options={[{ value: "3D", label: "3D" }, { value: "2D", label: "2D" }]} />
          <div className="glass-panel map-actions">
            {customised && (
              <Button variant="ghost" size="sm" onClick={() => void tidy()} pending={tidying}
                title={scene ? "Reset the temporary 3D arrangement" : "Clear your arrangement and lay the map out again"} aria-label="Tidy layout">
                <LayoutGrid size={15} aria-hidden="true" /><span>Tidy layout</span>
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
      </div>
      <div className="map-canvas" {...(scene && orbit.events)}>
        <ReactFlow<AgentNode, ReportingEdge>
          key={dimension + agents.length + ((scene ? portrait : columns ? folded : narrow) ? "-narrow" : "")}
          className="agent-map-flow"
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onNodesChange={onNodesChange}
          onNodeDragStop={onNodeDragStop}
          nodesDraggable={!tidying}
          selectionKeyCode={scene ? null : "Shift"}
          nodesConnectable={false}
          nodesFocusable={false}
          edgesFocusable={false}
          elementsSelectable={false}
          minZoom={MIN_ZOOM}
          maxZoom={1.5}
          aria-label="Agent map"
          proOptions={{ hideAttribution: false }}
        >
          <MapCamera nodes={nodes} rootId={rootId} fitRef={fitRef} restingAngle={scene ? orbit.restingAngle : undefined} />
          {scene ? <OrbitFloor tracks={scene.tracks} /> : <Background color="var(--map-dot)" gap={26} size={1.35} />}
          <Controls showInteractive={false} showFitView={false} position="bottom-left">
            <ControlButton title="Fit view" aria-label="Fit view" className="react-flow__controls-fitview"
              onClick={() => fitRef.current?.()}>
              <Scan aria-hidden="true" />
            </ControlButton>
          </Controls>
        </ReactFlow>
      </div>
      {scene && <OrbitControls {...orbit} />}
      <p className="map-hint">{hint}</p>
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
