"use client";
import { StatusPill } from "@/components/ui/status-pill";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatRelative } from "@/lib/format";

import { AgentName } from "./agent-name";
import { AgentLogo } from "./agent-logo";
import { isManaged, managedPill } from "./managed-model";
import { products, resolveProduct } from "./products";
import { WHERE_SHORT } from "./contract";
import type { Agent } from "./types";

/** The map as a table: the default below 840 px and the plain alternative at any width. */
export function AgentList({ agents, selectedId, onOpen }: { agents: Agent[]; selectedId: string | null; onOpen: (id: string) => void }) {
  const roster = new Map(agents.map((a) => [a.id, a]));
  return (
    <Table aria-label="Agents">
      <TableHeader>
        <TableRow>
          <TableHead>Name</TableHead>
          <TableHead>Status</TableHead>
          <TableHead className="hidden sm:table-cell">Runs</TableHead>
          <TableHead className="hidden md:table-cell">Reports to</TableHead>
          <TableHead>Last seen</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {agents.map((a) => {
          const parent = a.reports_to && roster.get(a.reports_to);
          const setup = isManaged(a) ? managedPill(a.managed) : null;
          return (
            <TableRow key={a.id} selected={a.id === selectedId} interactive onClick={() => onOpen(a.id)}>
              <TableCell>
                <button type="button" onClick={(e) => { e.stopPropagation(); onOpen(a.id); }} className="flex max-w-64 items-center gap-3 text-left focus-visible:outline-offset-2">
                  <AgentLogo {...a} working={!setup && a.status === "working"} />
                  <span className="min-w-0">
                    <span className="block truncate font-semibold">{a.name}</span>
                    <span className="block truncate text-caption font-normal text-muted-foreground">
                      {a.title || (a.is_orchestrator ? "Orchestrator" : products[resolveProduct(a)].label)}
                    </span>
                  </span>
                </button>
              </TableCell>
              <TableCell>
                {setup ? <StatusPill status={setup.status} label={setup.label} variant="plain" /> : <StatusPill status={a.status} variant="plain" />}
              </TableCell>
              <TableCell className="hidden text-muted-foreground sm:table-cell">{a.is_orchestrator ? "Root" : WHERE_SHORT[a.where]}</TableCell>
              <TableCell className="hidden text-muted-foreground md:table-cell">{parent ? <AgentName {...parent} status={null} /> : "—"}</TableCell>
              <TableCell className="text-muted-foreground" title={a.last_seen_at ?? undefined}>
                {a.last_seen_at ? formatRelative(a.last_seen_at) : "Not seen yet"}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
