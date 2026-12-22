import { StatusPill } from "@/components/ui/status-pill";

import { AgentLogo, agentToneStyle } from "./agent-logo";
import { CHECKS_WHEN_ASKED_LABEL } from "./contract";
import { agentLocation } from "./team";
import { isManaged, managedPill } from "./managed-model";
import { products, resolveProduct } from "./products";
import { nodeSize } from "./map-model";
import type { Agent } from "./types";

/** Shared by the interactive map button and the connection confirmation link. */
export function mapCard(agent: Agent, reports = 0, handoff?: string, orb?: { diameter: number; department?: string }) {
  const root = agent.is_orchestrator;
  const product = products[resolveProduct(agent)].label;
  const location = root ? `${reports} direct ${reports === 1 ? "report" : "reports"}` : agentLocation(agent);
  const role = root ? "Orchestrator" : agent.title || product;
  const identity = [...new Set([agent.name, product, role])].join(", ");
  const delivery = agent.delivery_mode === "checks_when_asked" ? CHECKS_WHEN_ASKED_LABEL : null;
  // Setup and computer state (Setting up, Stopped, Setup failed) outrank work status.
  const setup = isManaged(agent) ? managedPill(agent.managed) : null;
  const status = setup?.status ?? agent.status;
  const statusWord = setup?.label ?? status.replace("_", " ");
  return {
    label: `${identity}, ${statusWord}. ${location}. ${delivery ? `${delivery}. ` : ""}${handoff ? `In flight: ${handoff}. ` : ""}Open details.`,
    style: { ...nodeSize(agent), ...agentToneStyle(agent) },
    body: orb ? (
      <>
        <span className="map-orb" style={{ width: orb.diameter, height: orb.diameter }}>
          <span className="map-dock" aria-hidden="true" />
          <AgentLogo {...agent} size={orb.diameter} working={status === "working"} />
        </span>
        <span className="map-caption" title={handoff || delivery || role}>
          <span className="map-agent-name">{agent.name}</span>
          <span className="map-orb-meta">
            <StatusPill status={status} label={setup?.label} variant="plain" />
            <span className="truncate">{orb.department ?? (root ? role : location)}</span>
          </span>
        </span>
      </>
    ) : (
      <>
        <span className="flex w-full min-w-0 items-center gap-3">
          <AgentLogo {...agent} size={root ? 54 : 44} working={status === "working"} />
          <span className="min-w-0 flex-1">
            <span className="map-agent-name block truncate" title={agent.name}>{agent.name}</span>
            <span className="map-agent-task block truncate text-small text-muted-foreground" title={handoff ?? delivery ?? role}>
              {handoff || (delivery ? "Checks on request" : role)}
            </span>
          </span>
        </span>
        <span className="map-agent-footer">
          <StatusPill status={status} label={setup?.label} variant="plain" />
          <span className="truncate text-caption text-muted-foreground">
            {location}
          </span>
        </span>
      </>
    ),
  };
}
