"use client";
// Agents as the Desk names them: the product logo beside the name, with a small preview on hover.
import Link from "@/lib/workspace";

import { HoverCard } from "@/components/ui/hover-card";
import { StatusPill } from "@/components/ui/status-pill";
import { AgentLogo } from "@/features/agents/agent-logo";
import { WHERE_SHORT } from "@/features/agents/contract";
import { products, resolveProduct } from "@/features/agents/products";
import type { Agent } from "@/features/agents/types";
import { useAgentIndex } from "@/features/handoffs/agent-info";
import { cn } from "@/lib/utils";

/** The logo for an agent id, falling back to a neutral mark when the agent is gone or still loading. */
export function AgentAvatar({ agent, size = 28 }: { agent: Agent | null | undefined; size?: number }) {
  return agent ? <AgentLogo {...agent} size={size} /> : <AgentLogo product="custom" size={size} />;
}

export function useAgent(agentId: string | null | undefined): Agent | null {
  const index = useAgentIndex();
  return agentId ? (index.get(agentId) ?? null) : null;
}

function Preview({ agent }: { agent: Agent }) {
  const product = products[resolveProduct(agent)].label;
  return (
    <span className="flex min-w-56 flex-col gap-2 p-1">
      <span className="flex items-center gap-3">
        <AgentLogo {...agent} size={36} />
        <span className="min-w-0">
          <span className="block truncate text-small font-semibold text-foreground">{agent.name}</span>
          <span className="block truncate text-caption text-muted-foreground">
            {[agent.title || null, product, agent.is_orchestrator ? null : WHERE_SHORT[agent.where]].filter(Boolean).join(" · ")}
          </span>
        </span>
      </span>
      <span className="flex items-center justify-between gap-3">
        <StatusPill status={agent.status} />
        <Link href={`/agents/${agent.id}`} className="text-caption text-accent underline underline-offset-4">
          Open agent
        </Link>
      </span>
    </span>
  );
}

/** "[logo] Scout" inline. With a known agent, hovering or focusing it previews the agent. */
export function AgentRef({
  agentId,
  name,
  size = 18,
  className,
  strong = true,
}: {
  agentId: string | null | undefined;
  name?: string | null;
  size?: number;
  className?: string;
  strong?: boolean;
}) {
  const agent = useAgent(agentId);
  const label = agent?.name ?? name ?? "An agent";
  const body = (
    <span className={cn("inline-flex min-w-0 items-center gap-1.5 align-middle", className)}>
      <AgentAvatar agent={agent} size={size} />
      <span className={cn("truncate", strong && "font-semibold text-foreground")}>{label}</span>
    </span>
  );
  if (!agent) return body;
  return (
    <HoverCard content={<Preview agent={agent} />} openDelay={350}>
      <Link href={`/agents/${agent.id}`} className="inline-flex min-w-0 rounded-xs hover:underline hover:underline-offset-4">
        {body}
      </Link>
    </HoverCard>
  );
}
