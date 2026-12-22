"use client";
import { List, Network } from "lucide-react";

import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusPill } from "@/components/ui/status-pill";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatRelative } from "@/lib/format";

import { AgentName } from "./agent-name";
import { AgentLogo } from "./agent-logo";
import { isManaged, managedPill } from "./managed-model";
import { products, resolveProduct } from "./products";
import { agentLocation } from "./team";
import type { Agent } from "./types";

export type AgentView = "map" | "list";

export function AgentViewSwitch({ value, onChange }: { value: AgentView; onChange: (view: AgentView) => void }) {
  return (
    <SegmentedControl<AgentView>
      aria-label="Agent view"
      variant="tray"
      value={value}
      onChange={onChange}
      options={[
        { value: "map", icon: <Network size={15} />, label: "Map" },
        { value: "list", icon: <List size={15} />, label: "List" },
      ]}
    />
  );
}

/** The map as a table: the default below 840 px and the plain alternative at any width. */
export function AgentList({ agents, selectedId, onOpen }: { agents: Agent[]; selectedId: string | null; onOpen: (id: string) => void }) {
  const roster = new Map(agents.map((a) => [a.id, a]));
  return (
    <Table aria-label="Agents" className="table-fixed sm:table-auto">
      <TableHeader>
        <TableRow>
          <TableHead className="pl-1 sm:pl-3">Agent</TableHead>
          <TableHead className="w-28 text-right sm:w-auto sm:text-left">Status</TableHead>
          <TableHead className="hidden sm:table-cell">Location</TableHead>
          <TableHead className="hidden lg:table-cell">Reports to</TableHead>
          <TableHead className="hidden sm:table-cell">Last seen</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {agents.map((a) => {
          const location = agentLocation(a);
          const lastSeen = a.last_seen_at ? formatRelative(a.last_seen_at) : "Not seen yet";
          const parent = a.reports_to && roster.get(a.reports_to);
          const setup = isManaged(a) ? managedPill(a.managed) : null;
          return (
            <TableRow key={a.id} selected={a.id === selectedId} interactive onClick={() => onOpen(a.id)}>
              <TableCell className="py-3 pr-1 pl-1 sm:px-3">
                <button type="button" aria-haspopup="dialog" onClick={(e) => { e.stopPropagation(); onOpen(a.id); }} className="flex w-full min-w-0 items-center gap-2.5 rounded-md text-left focus-visible:outline-offset-2 sm:w-auto sm:max-w-56 lg:max-w-64">
                  <AgentLogo {...a} size={40} working={!setup && a.status === "working"} />
                  <span className="min-w-0">
                    <span className="block truncate font-semibold" title={a.name}>{a.name}</span>
                    <span className="hidden truncate text-small font-normal text-muted-foreground sm:block">
                      {a.title || (a.is_orchestrator ? "Orchestrator" : products[resolveProduct(a)].label)}
                    </span>
                    {!parent ? <span className="block truncate text-caption text-muted-foreground sm:hidden">
                      {a.is_orchestrator ? "Orchestrator" : location}
                    </span> : null}
                    {parent ? <span className="block truncate text-caption text-muted-foreground lg:hidden">Reports to {parent.name}</span> : null}
                  </span>
                </button>
              </TableCell>
              <TableCell className="pr-1 pl-0 text-right sm:px-3 sm:text-left">
                {setup ? <StatusPill status={setup.status} label={setup.label} variant="plain" /> : <StatusPill status={a.status} variant="plain" />}
                <span className="block text-caption text-muted-foreground sm:hidden" title={a.last_seen_at ?? undefined}>
                  <span className="sr-only">Last seen </span>{lastSeen}
                </span>
              </TableCell>
              <TableCell className="hidden text-muted-foreground sm:table-cell">{location}</TableCell>
              <TableCell className="hidden text-muted-foreground lg:table-cell">{parent ? <AgentName className="max-w-36 xl:max-w-52" {...parent} status={null} /> : "—"}</TableCell>
              <TableCell className="hidden text-muted-foreground sm:table-cell" title={a.last_seen_at ?? undefined}>
                {lastSeen}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
