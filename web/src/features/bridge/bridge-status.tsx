"use client";
// Small pieces shared by the enrollment flow, Settings and agent detail.
import Link from "next/link";

import { StatusPill } from "@/components/ui/status-pill";
import { formatRelative } from "@/lib/format";
import { cn } from "@/lib/utils";

import { AgentLogo } from "@/features/agents/agent-logo";
import type { Agent } from "@/features/agents/types";

import { BRIDGE_STATE_PILL, HARNESS_NAME, HARNESS_PRODUCT, bridgeState, lastSeenWords } from "./logic";
import type { BridgeHarness, BridgeLink } from "./types";

/** Connection state as word + glyph (connected, offline, not enrolled, disabled, revoked). */
export function BridgeStatePill({ link, variant = "outline" }: { link: BridgeLink; variant?: "outline" | "plain" }) {
  const pill = BRIDGE_STATE_PILL[bridgeState(link)];
  return <StatusPill status={pill.status} label={pill.label} variant={variant} />;
}

export function BridgeLastSeen({ link, className }: { link: BridgeLink; className?: string }) {
  return (
    <span className={cn("tabular text-small text-muted-foreground", className)} title={link.last_seen_at ?? undefined}>
      {lastSeenWords(link, (iso) => formatRelative(iso))}
    </span>
  );
}

/** The harnesses a bridge reported, as agents with their product logos. */
export function HarnessList({ harnesses, agents, linkToAgents = true }: { harnesses: BridgeHarness[]; agents?: Agent[]; linkToAgents?: boolean }) {
  return (
    <ul className="flex flex-col gap-2" aria-label="Agents found on this computer">
      {harnesses.map((h) => {
        const agent = agents?.find((a) => a.id === h.agent_id);
        const name = agent?.name ?? HARNESS_NAME[h.kind];
        const body = (
          <>
            <AgentLogo product={HARNESS_PRODUCT[h.kind]} size={36} />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-small font-semibold">{name}</span>
              <span className="block truncate text-caption text-muted-foreground">
                {HARNESS_NAME[h.kind]} <span className="tabular">{h.version}</span> · On this computer
              </span>
            </span>
            {agent ? <StatusPill status={agent.status} variant="plain" /> : null}
          </>
        );
        return (
          <li key={h.kind}>
            {linkToAgents ? (
              <Link
                href={`/agents/${h.agent_id}`}
                className="flex min-h-14 items-center gap-3 rounded-lg border border-rule bg-surface px-3 py-2 text-foreground shadow-xs hover:bg-hover"
              >
                {body}
              </Link>
            ) : (
              <div className="flex min-h-14 items-center gap-3 rounded-lg border border-rule bg-surface px-3 py-2">{body}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}
