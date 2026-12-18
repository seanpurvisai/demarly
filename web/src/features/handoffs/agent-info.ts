"use client";
// Where a handoff runs and whether its agent can be stopped, looked up from the agents list.
import { useMemo } from "react";

import { useAgents } from "@/features/agents/hooks";
import type { Agent } from "@/features/agents/types";
import { WHERE_SHORT } from "@/features/agents/contract";

import type { Handoff } from "./types";

export function useAgentIndex(): Map<string, Agent> {
  const { data } = useAgents();
  return useMemo(() => new Map((data ?? []).map((a) => [a.id, a])), [data]);
}

/** "Hermes · Your server". Falls back to the name stored on the handoff. */
export function agentLine(handoff: Pick<Handoff, "agent_id" | "agent_name">, agents: Map<string, Agent>): { name: string; where: string | null; agent: Agent | null } {
  const agent = handoff.agent_id ? (agents.get(handoff.agent_id) ?? null) : null;
  return { name: agent?.name ?? handoff.agent_name ?? "An agent", where: agent ? WHERE_SHORT[agent.where] : null, agent };
}
