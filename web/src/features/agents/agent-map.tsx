"use client";
import "@xyflow/react/dist/style.css";
import "./agent-map.css";

import {
  Background, Controls, Handle, Position, ReactFlow, getBezierPath, useReactFlow, useViewportStore,
  type Edge, type EdgeProps, type Node, type NodeProps, type OnNodesChange,
} from "@xyflow/react";
import { LayoutGrid } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { StatusPill } from "@/components/ui/status-pill";
import { useToast } from "@/components/ui/toast";
import { useActiveHandoffs, useNow } from "@/features/handoffs/hooks";

import { AgentLogo } from "./agent-logo";
import { useAgents } from "./hooks";
import { agentsApi } from "./api";
import { CHECKS_WHEN_ASKED_LABEL } from "./contract";
import { agentLocation } from "./team";
import { actionMessage } from "./error-notice";
import { isManaged, managedPill } from "./managed-model";
import { autoLayout, currentWork, edgeDrop, nodeSize, placeNodes, type Point } from "./map-model";
import { products, resolveProduct } from "./products";
import type { Agent } from "./types";

type AgentNode = Node<{ agent: Agent; handoff?: string; reports: number; onOpen: (id: string) => void }, "agent">;
type ReportingEdge = Edge<{ active: boolean; drop: number }, "reporting">;

function AgentCard({ data: { agent, handoff, reports, onOpen }, selected }: NodeProps<AgentNode>) {
  const root = agent.is_orchestrator;
  const product = products[resolveProduct(agent)].label;
  const location = root ? `${reports} direct ${reports === 1 ? "report" : "reports"}` : agentLocation(agent);
  const role = root ? "Orchestrator" : agent.title || product;
  const delivery = agent.delivery_mode === "checks_when_asked" ? CHECKS_WHEN_ASKED_LABEL : null;
  // Setup and computer state (Setting up, Stopped, Setup failed) outrank work status.
  const setup = isManaged(agent) ? managedPill(agent.managed) : null;
  const workStatus = !handoff && agent.status === "working" ? "ready" : agent.status;
  const status = setup?.status ?? workStatus;
  const statusWord = setup?.label ?? status.replace("_", " ");
  return (
    <>
      {agent.reports_to && <Handle type="target" position={Position.Top} isConnectable={false} />}
      <button type="button" className="map-agent-card" data-root={root || undefined} data-active={handoff !== undefined || undefined}
        style={nodeSize(agent)} onClick={() => onOpen(agent.id)} aria-pressed={selected}
        aria-label={`${agent.name}, ${product}, ${role}, ${statusWord}. ${location}. ${delivery ? `${delivery}. ` : ""}${handoff ? `In flight: ${handoff}. ` : ""}Open details.`}>
        <span className="flex w-full min-w-0 items-center gap-3">
          <AgentLogo {...agent} size={root ? 52 : 44} working={status === "working"} />
          <span className="min-w-0 flex-1">
            <span className="map-agent-name block truncate" title={agent.name}>{agent.name}</span>
            <span className="block truncate text-small text-muted-foreground" title={handoff ?? delivery ?? role}>
              {root ? "Demarly orchestrator" : handoff || delivery || role}
            </span>
          </span>
        </span>
        <span className="map-agent-footer">
          <StatusPill status={status} label={setup?.label} />
          <span className="truncate text-caption text-subtle-foreground">
            {location}
          </span>
        </span>
      </button>
      {reports > 0 && <Handle type="source" position={Position.Bottom} isConnectable={false} />}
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
/** Keep cards readable on first open. The fit control can zoom out to show the whole team. */
const MIN_OPEN_ZOOM = 0.8;
const MIN_ZOOM = 0.3;
const FIT_PADDING = 40;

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
    const fit = Math.min((width - FIT_PADDING * 2) / (maxX - minX), (height - FIT_PADDING * 2) / (maxY - minY));
    const zoom = Math.max(overview ? MIN_ZOOM : MIN_OPEN_ZOOM, Math.min(1, fit));
    const root = list.find((n) => n.id === rootId);
    // Horizontally: centre the whole map when it fits, otherwise the orchestrator.
    const cx = (maxX - minX) * zoom <= width - FIT_PADDING * 2 || !root ? (minX + maxX) / 2 : root.position.x + (root.width ?? 0) / 2;
    const x = width / 2 - cx * zoom;
    // Vertically: centre when it fits, otherwise start at the top so the orchestrator is in view.
    const y = (maxY - minY) * zoom <= height - FIT_PADDING * 2 ? height / 2 - ((minY + maxY) / 2) * zoom : FIT_PADDING - minY * zoom;
    const animate = overview && !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    void setViewport({ x, y, zoom }, animate ? { duration: 240 } : undefined);
  }, [width, height, rootId, setViewport]);

  const framed = useRef(false);
  useEffect(() => {
    if (framed.current || !width || !height) return;
    framed.current = true;
    frame();
  }, [frame, width, height]);
  useEffect(() => {
    fitRef.current = () => frame(true);
  }, [fitRef, frame]);
  return null;
}

export function AgentMap({ agents, selectedId, onOpen }: { agents: Agent[]; selectedId: string | null; onOpen: (id: string) => void }) {
  const { toast } = useToast();
  const { mutate } = useAgents();
  const [dragged, setDragged] = useState<Record<string, Point>>({});
  const [tidying, setTidying] = useState(false);
  const pending = useRef<Record<string, Point>>({});
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const fitRef = useRef<(() => void) | null>(null);

  const layout = useMemo(() => autoLayout(agents), [agents]);
  const active = useActiveHandoffs();
  const now = useNow(active.length > 0, 5000);
  const work = useMemo(() => currentWork(active, now), [active, now]);
  const reports = useMemo(() => {
    const counts = new Map<string, number>();
    for (const edge of layout.edges) counts.set(edge.source, (counts.get(edge.source) ?? 0) + 1);
    return counts;
  }, [layout]);

  const placed = useMemo(() => {
    const saved: Record<string, Point | null> = {};
    for (const agent of agents) saved[agent.id] = dragged[agent.id] ?? agent.position;
    return placeNodes(agents, layout, saved);
  }, [agents, dragged, layout]);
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
      await agentsApi.savePositions(batch);
      await mutate();
    } catch (err) {
      toast({ title: "Could not save the layout", description: actionMessage(err), tone: "danger" });
    }
  }, [toast, mutate]);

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
      await agentsApi.clearPositions();
      setDragged({});
      await mutate();
      requestAnimationFrame(() => fitRef.current?.());
    } catch (err) {
      toast({ title: "Could not tidy the layout", description: actionMessage(err), tone: "danger" });
    } finally {
      setTidying(false);
    }
  }, [mutate, toast]);

  const rootId = agents.find((a) => a.is_orchestrator)?.id ?? null;
  const nodes = useMemo<AgentNode[]>(
    () => agents.map((agent) => {
      const size = nodeSize(agent);
      // Ports have fixed geometry, including before the browser measures a newly mounted card.
      const handles: AgentNode["handles"] = [
        { type: "target", position: Position.Top, x: size.width / 2 - 4, y: -4, width: 8, height: 8 },
        { type: "source", position: Position.Bottom, x: size.width / 2 - 4, y: size.height - 4, width: 8, height: 8 },
      ];
      return {
        id: agent.id,
        type: "agent",
        position: placed[agent.id],
        data: { agent, handoff: work.get(agent.id)?.title, reports: reports.get(agent.id) ?? 0, onOpen },
        ...size,
        handles,
        measured: size,
        selected: agent.id === selectedId,
        focusable: false,
      };
    }),
    [agents, placed, selectedId, onOpen, work, reports],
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
      pending.current[node.id] = { x: Math.round(node.position.x), y: Math.round(node.position.y) };
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => void flush(), SAVE_DELAY_MS);
    },
    [flush],
  );

  return (
    <section className="map-frame" aria-label="Agent reporting lines">
      <div className="map-toolbar">
        <div className="map-legend" aria-label="Line legend">
          <span><i />Reports to</span><span><i className="map-legend-active" />Work in flight</span>
        </div>
        <Button variant="ghost" size="sm" onClick={() => void tidy()} pending={tidying} disabled={!customised}
          title={customised ? "Clear your arrangement and lay the map out again" : "The map already uses the automatic layout"}>
          <LayoutGrid size={15} aria-hidden="true" /> Tidy layout
        </Button>
      </div>
      <div className="map-canvas">
        <ReactFlow<AgentNode, ReportingEdge>
          key={agents.length}
          className="agent-map-flow"
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onNodesChange={onNodesChange}
          onNodeDragStop={onNodeDragStop}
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
          <Background color="var(--rule-strong)" gap={22} size={1.2} />
          <Controls showInteractive={false} position="bottom-left" onFitView={() => fitRef.current?.()} />
        </ReactFlow>
      </div>
      <div className="map-footnote">
        <span>Drag to arrange · Scroll or pinch to zoom · Fit view to see the whole team</span>
      </div>
    </section>
  );
}
