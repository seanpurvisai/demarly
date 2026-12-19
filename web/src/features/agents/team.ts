import { WHERE_MAP_LABEL, WHERE_SHORT } from "./contract";
import { isManaged, managedPill } from "./managed-model";
import type { Agent } from "./types";

/** Vendor-hosted accounts don't imply a dedicated machine. */
export function agentLocation(agent: Pick<Agent, "adapter_type" | "where" | "is_orchestrator">) {
  if (agent.is_orchestrator) return "Demarly";
  if (agent.where === "cloud" && !isManaged(agent)) return WHERE_SHORT.cloud;
  return WHERE_MAP_LABEL[agent.where];
}

/** Summarize actual agent states. A connected mailbox can be asleep. */
export function teamSummary(agents: Agent[]) {
  const team = agents.filter((agent) => !agent.is_orchestrator);
  const states = team.map((agent) => (isManaged(agent) && managedPill(agent.managed)?.status) || agent.status);
  const working = states.filter((s) => s === "working").length;
  const attention = states.filter((s) => s === "needs_you" || s === "failed").length;
  const offline = states.filter((s) => s === "offline").length;
  return [
    `${team.length} ${team.length === 1 ? "agent" : "agents"}`,
    working && `${working} working`,
    attention && `${attention} ${attention === 1 ? "agent needs" : "agents need"} you`,
    offline && `${offline} offline`,
  ].filter(Boolean).join(" · ");
}
