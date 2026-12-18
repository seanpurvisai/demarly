import { resolveProduct } from "@/features/agents/products";
import type { Agent } from "@/features/agents/types";
import type { Handoff } from "@/features/handoffs/types";

export function manualDeliveryNotice(
  handoff: Pick<Handoff, "state" | "wake">,
  name: string,
  agent: Pick<Agent, "id" | "product" | "link_kind" | "delivery_mode"> | null,
) {
  if (handoff.state !== "queued" && handoff.state !== "sent") return null;
  const manual = agent?.delivery_mode ? agent.delivery_mode === "checks_when_asked" : handoff.wake === "none";
  if (!manual) return null;
  return {
    text: `${name} won't see this until you open ${name} and tell it to check its Demarly inbox.`,
    setupHref: agent && resolveProduct(agent) === "grok_bot"
      ? `/agents/new?agent=grok_bot&reconnect=${encodeURIComponent(agent.id)}`
      : null,
  };
}
