import type { Agent, LinkKind } from "./types";

export const products = {
  claude: { label: "Claude", mark: "claude" },
  claude_code: { label: "Claude Code", mark: "claude" },
  claude_duet: { label: "Claude Duet", mark: "claude-duet" },
  chatgpt: { label: "ChatGPT", mark: "openai" },
  openai_dot: { label: "OpenAI Dot", mark: "openai-dot" },
  codex: { label: "Codex", mark: "openai" },
  grok_bot: { label: "Grok Bot", mark: "grok" },
  grok_build: { label: "Grok Build", mark: "grok" },
  muse: { label: "Muse", mark: "meta" },
  muse_code: { label: "Muse Code", mark: "meta" },
  gemini: { label: "Gemini", mark: "gemini" },
  antigravity: { label: "Antigravity", mark: "antigravity" },
  cursor: { label: "Cursor", mark: "cursor" },
  hermes: { label: "Hermes", mark: "nous" },
  hermes_cli: { label: "Hermes CLI", mark: "nous" },
  openclaw: { label: "OpenClaw", mark: "openclaw" },
  opencode: { label: "OpenCode", mark: "opencode" },
  custom: { label: "Custom agent", mark: "custom" },
  demarly: { label: "Demarly", mark: "demarly" },
  // A Demarly-run agent on its own computer. Never a product the user picks.
  managed: { label: "Demarly agent", mark: "managed" },
} as const;

export type AgentProduct = Exclude<keyof typeof products, "demarly" | "managed">;
export const selectableProducts = (Object.keys(products) as (keyof typeof products)[]).filter(
  (p): p is AgentProduct => p !== "demarly" && p !== "managed",
);
export type ProductIdentity = Partial<Pick<Agent, "product" | "link_kind" | "adapter_config" | "is_orchestrator" | "adapter_type" | "managed">>;

const defaults: Record<LinkKind, AgentProduct> = {
  claude: "claude", chatgpt: "chatgpt", grok: "grok_bot", muse: "muse",
  hermes: "hermes", openclaw: "openclaw", bridge: "custom", custom: "custom",
};

export function resolveProduct(identity: ProductIdentity): keyof typeof products {
  if (identity.is_orchestrator) return "demarly";
  if (identity.adapter_type === "boat_managed") return "managed";
  const value = identity.product ?? identity.adapter_config?.product;
  if (value != null) {
    return typeof value === "string" && Object.hasOwn(products, value) ? value as keyof typeof products : "custom";
  }
  return identity.link_kind ? defaults[identity.link_kind] ?? "custom" : "custom";
}
