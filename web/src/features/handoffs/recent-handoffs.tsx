"use client";
// A short list of one agent's latest handoffs, for the agent detail view.
import Link from "next/link";
import type { ReactNode } from "react";

import { IdTag } from "@/components/ui/id-tag";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { formatRelative } from "@/lib/format";

import { useHandoffs, useTenantEvents } from "./hooks";
import { LoadError } from "./load-error";
import { STOP_UNCONFIRMED_LABEL, settledStopOutcome } from "./logic";

/** `empty` replaces the default one-line note when the agent has no handoffs yet. */
export function RecentHandoffs({ agentId, agentName = "this agent", limit = 5, empty }: { agentId: string; agentName?: string; limit?: number; empty?: ReactNode }) {
  const { data, error, isLoading, mutate } = useHandoffs({ agent_id: agentId, limit });
  useTenantEvents(() => void mutate(), { events: ["handoff"] });
  if (error && !data) {
    // A missing route is not worth a loud notice on an agent page.
    if (error.status === 404) return <p className="text-small text-muted-foreground">Handoff history is not available on this API.</p>;
    return <LoadError error={error} what="handoffs" onRetry={() => void mutate()} />;
  }
  if (isLoading || !data) return <Skeleton className="h-20 w-full" />;
  if (!data.length) return empty ?? <p className="text-small text-muted-foreground">Nothing has been handed to {agentName} yet. Mention it on the desk to send the first one.</p>;
  return (
    <ul className="border-t border-rule">
      {data.slice(0, limit).map((h) => (
        <li key={h.id} className="border-b border-rule">
          <Link href={`/handoffs/${h.public_id}`} className="flex min-h-10 flex-wrap items-center gap-x-3 gap-y-1 py-2 hover:bg-hover">
            <IdTag id={h.display_id} />
            <span className="min-w-0 flex-1 truncate text-small">{h.title}</span>
            <StatusPill status={h.state} label={settledStopOutcome(h) ? STOP_UNCONFIRMED_LABEL : undefined} animate={!settledStopOutcome(h)} variant="plain" />
            <span className="tabular text-caption text-muted-foreground">{formatRelative(h.updated_at)}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
