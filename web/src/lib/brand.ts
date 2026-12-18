// Product and surface names live here so a rename is a one-line change.
// The orchestrator shares the product name.

export const PRODUCT_NAME = "Demarly";
export const ORCHESTRATOR_NAME = "Demarly";

export const SURFACES = {
  desk: "Desk",
  agents: "Agents",
  agentMap: "Agent map",
  connectors: "Connectors",
  knowledge: "Knowledge",
  register: "Register",
  handoff: "Handoff",
  handoffs: "Handoffs",
  sources: "Sources",
  links: "Links",
  settings: "Settings",
} as const;

export const TAGLINE = "Give your agents a source.";

/** Kit copy for the Demarly Systems hand-off. Use sparingly (empty states, settings). */
export const SYSTEMS_CTA = "Need an agent that uses this knowledge? Discuss a build with Demarly Systems.";

/** Public brand asset paths (served from web/public/brand). */
export const BRAND_ASSETS = {
  lockup: "/brand/demarly.svg",
  lockupReverse: "/brand/demarly-reverse.svg",
  mark: "/brand/mark.svg",
  markReverse: "/brand/mark-reverse.svg",
  markSmall: "/brand/mark-small.svg",
  markSmallReverse: "/brand/mark-small-reverse.svg",
} as const;
