// Pure helpers over the agents contract: vocabulary, plain-language copy, tree building and
// config-form logic. No React here, so everything is unit-testable.
import type {
  AdapterCapabilities,
  AdapterInfo,
  AdapterType,
  Agent,
  ConfigField,
  Link,
  LinkKind,
  OrgNode,
  Scope,
  Where,
  WritePolicy,
} from "./types";

export const ALL_SCOPES: Scope[] = [
  "kb:read",
  "kb:write",
  "connectors:read",
  "connectors:write",
  "handoffs:work",
  "handoffs:delegate",
];

/** What the API grants when the request names no scopes: everything except delegating. */
export const DEFAULT_SCOPES: Scope[] = ALL_SCOPES.filter((s) => s !== "handoffs:delegate");

export const SCOPE_COPY: Record<Scope, { label: string; explain: string }> = {
  "kb:read": { label: "Read knowledge", explain: "Search and read the pages in your knowledge base." },
  "kb:write": { label: "Suggest knowledge edits", explain: "Propose changes to pages. You accept or reject each one." },
  "connectors:read": { label: "Look things up in your apps", explain: "Use connector tools that only read, such as searching mail." },
  "connectors:write": { label: "Change things in your apps", explain: "Use connector tools that send, create or edit. Each write waits for your approval." },
  "handoffs:work": { label: "Take handoffs", explain: "Receive handoffs, report progress and hand back results." },
  "handoffs:delegate": { label: "Hand work to other agents", explain: "Lets this account act as an orchestrator and create handoffs itself." },
};

/** Every connector write waits for approval for now. New links are always created with this. */
export const WRITE_POLICY_ON_CREATE: WritePolicy = "require_approval";
export const WRITE_POLICY_NOTE = "Every write to your apps waits for your approval.";

export const WRITE_POLICY_COPY: Record<WritePolicy, { label: string; explain: string }> = {
  require_approval: { label: "Ask me first", explain: "Every write waits for your approval on Desk." },
  allow: { label: "Let it write", explain: "Writes you have granted run straight away, without asking." },
};

// "local_harness" is what the API reports for agents reached through the Demarly Bridge
// (Claude Code or Codex on the user's own computer).
export const WHERE_LABEL: Record<Where, string> = {
  cloud: "Runs in the cloud",
  your_machine: "Runs on your server",
  local_harness: "On this computer, through the bridge",
  terminal: "Checks in from your terminal",
};

export const WHERE_SHORT: Record<Where, string> = {
  cloud: "Cloud",
  your_machine: "Your server",
  local_harness: "On this computer",
  terminal: "Terminal",
};

/** Where an agent runs, as shown in the footer of its card on the agent map. */
export const WHERE_MAP_LABEL: Record<Where, string> = {
  cloud: "Cloud VM",
  your_machine: "Your Server",
  local_harness: "Local Machine",
  terminal: "Terminal",
};

export const CHECKS_WHEN_ASKED_LABEL = "Only checks when you ask";

export const ADAPTER_LABEL: Record<AdapterType, string> = {
  mailbox: "Inbox",
  runs_http: "Runs API",
  openclaw_gateway: "OpenClaw gateway",
  bridge: "Local bridge",
  boat_managed: "Demarly-run computer",
};

export const ADAPTER_LINE: Record<AdapterType, string> = {
  mailbox: "Handoffs wait in an inbox; the agent picks them up through the Demarly connection.",
  runs_http: "Demarly calls the agent's runs API and follows its progress.",
  openclaw_gateway: "Demarly talks to an OpenClaw gateway directly.",
  bridge: "A small program on your machine runs the work and reports back.",
  boat_managed: "Demarly runs this agent on a dedicated computer that stays on.",
};

export interface KindInfo {
  kind: LinkKind;
  name: string;
  /** Adapter a new agent behind this link starts with. */
  adapter: AdapterType;
  /** One honest line about how handoffs reach it. */
  line: string;
  where: Where;
  /** Show the optional wake URL and key on the link step. */
  wake: boolean;
  /** Suggested link label. */
  defaultLabel: string;
  /** Adapter types the user may choose for agents behind this link (custom only). */
  adapterChoices?: AdapterType[];
  /** Only choosable once the API reports this kind's adapter as installed. */
  needsAdapter?: boolean;
}

export const KINDS: KindInfo[] = [
  { kind: "claude", name: "Claude", adapter: "mailbox", where: "cloud", wake: false, defaultLabel: "Claude account", line: "Checks its inbox when asked; cannot be woken." },
  { kind: "chatgpt", name: "ChatGPT", adapter: "mailbox", where: "cloud", wake: false, defaultLabel: "ChatGPT account", line: "Checks its inbox when asked; cannot be woken yet." },
  { kind: "grok", name: "Grok Bot", adapter: "mailbox", where: "cloud", wake: true, defaultLabel: "Grok account", line: "Woken by a routine webhook, then collects the handoff from its inbox." },
  { kind: "muse", name: "Muse", adapter: "mailbox", where: "cloud", wake: false, defaultLabel: "Muse account", line: "Checks its inbox when asked; cannot be woken. Best effort." },
  { kind: "hermes", name: "Hermes", adapter: "runs_http", where: "your_machine", wake: false, defaultLabel: "Hermes gateway", line: "Runs API with live progress and stop." },
  { kind: "openclaw", name: "OpenClaw", adapter: "mailbox", where: "your_machine", wake: true, defaultLabel: "OpenClaw gateway", line: "Woken by a hook; results come back through the inbox." },
  {
    kind: "bridge",
    name: "Claude Code or Codex on this computer",
    adapter: "bridge",
    where: "local_harness",
    wake: false,
    defaultLabel: "My computer",
    line: "A small bridge program runs the CLIs you already have installed and signed in. No API keys.",
    needsAdapter: true,
  },
  {
    kind: "custom",
    name: "Custom",
    adapter: "mailbox",
    where: "cloud",
    wake: true,
    defaultLabel: "Custom agent",
    line: "Any MCP client or service you run. You choose how handoffs reach it.",
    adapterChoices: ["mailbox", "runs_http"],
  },
];

export function kindInfo(kind: LinkKind): KindInfo {
  return KINDS.find((k) => k.kind === kind) ?? KINDS[KINDS.length - 1];
}

/**
 * Only kinds that need their adapter (the bridge) are disabled, and only while the API says the
 * adapter is not installed. Other kinds stay choosable: a link works without the adapter.
 */
export function kindAvailability(info: KindInfo, adapters: AdapterInfo[] | undefined): { available: boolean; reason?: string } {
  if (info.needsAdapter && !adapters?.find((a) => a.type === info.adapter)?.installed) {
    return { available: false, reason: adapters ? "Not on this API" : "Checking" };
  }
  return { available: true };
}

/** Capability flags as plain words, so nobody has to guess what an adapter cannot do. */
export function capabilityWords(caps: AdapterCapabilities | null): { label: string; value: "yes" | "no" | "unknown"; note: string }[] {
  const rows: { key: keyof AdapterCapabilities; label: string; yes: string; no: string }[] = [
    { key: "can_wake", label: "can be woken", yes: "Demarly can ask it to check for work.", no: "It only sees a handoff when it next checks its inbox." },
    { key: "can_stream", label: "shows live progress", yes: "You see progress as it works.", no: "You see the result when it finishes." },
    { key: "can_cancel", label: "can be stopped", yes: "Stopping a handoff stops the agent.", no: "Stopping only withdraws the handoff. The agent may keep working." },
    { key: "reports_cost", label: "reports cost", yes: "Usage and cost are recorded per handoff.", no: "Cost is not known." },
    { key: "keeps_session", label: "keeps a session", yes: "Follow-ups continue the same conversation.", no: "Each handoff starts fresh." },
    { key: "can_ask", label: "can ask you questions", yes: "It can pause a handoff to ask you something.", no: "It cannot ask mid-task." },
  ];
  return rows.map((r) => {
    if (!caps) return { label: r.label, value: "unknown" as const, note: "Not known: the adapter is not installed." };
    const on = caps[r.key];
    return { label: r.label, value: on ? ("yes" as const) : ("no" as const), note: on ? r.yes : r.no };
  });
}

/** Link status as the StatusPill vocabulary: [raw status, label]. */
export function linkStatusPill(status: Link["status"]): { status: string; label: string } {
  switch (status) {
    case "active":
      return { status: "connected", label: "Active" };
    case "disabled":
      return { status: "paused", label: "Disabled" };
    case "revoked":
      return { status: "cancelled", label: "Revoked" };
    default:
      return { status: "pending", label: "Waiting for first use" };
  }
}

// ---- tree -----------------------------------------------------------------------------------

/**
 * Build the reporting forest from the flat agent list. Orchestrator first, then by name.
 * An agent whose `reports_to` is missing or would loop becomes a root, so nothing disappears.
 */
export function buildOrg(agents: Agent[]): OrgNode[] {
  const byId = new Map(agents.map((a) => [a.id, a]));
  const children = new Map<string, Agent[]>();
  const roots: Agent[] = [];
  for (const a of agents) {
    const parent = a.reports_to && a.reports_to !== a.id ? byId.get(a.reports_to) : undefined;
    if (!parent || createsLoop(a, byId)) {
      roots.push(a);
      continue;
    }
    const list = children.get(parent.id) ?? [];
    list.push(a);
    children.set(parent.id, list);
  }
  const order = (a: Agent, b: Agent) =>
    Number(b.is_orchestrator) - Number(a.is_orchestrator) || a.name.localeCompare(b.name) || a.id.localeCompare(b.id);
  const seen = new Set<string>();
  const build = (a: Agent): OrgNode => {
    seen.add(a.id);
    const reports = (children.get(a.id) ?? []).sort(order).filter((c) => !seen.has(c.id)).map(build);
    return { ...a, reports };
  };
  return roots.sort(order).map(build);
}

function createsLoop(agent: Agent, byId: Map<string, Agent>): boolean {
  const seen = new Set<string>([agent.id]);
  let cur = agent.reports_to ? byId.get(agent.reports_to) : undefined;
  while (cur) {
    if (seen.has(cur.id)) return true;
    seen.add(cur.id);
    cur = cur.reports_to ? byId.get(cur.reports_to) : undefined;
  }
  return false;
}

/** Ids of an agent and everyone below it: none of them may be chosen as its manager. */
export function descendantIds(agents: Agent[], id: string): Set<string> {
  const out = new Set<string>([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const a of agents) {
      if (a.reports_to && out.has(a.reports_to) && !out.has(a.id)) {
        out.add(a.id);
        grew = true;
      }
    }
  }
  return out;
}

export function flattenOrg(nodes: OrgNode[]): OrgNode[] {
  return nodes.flatMap((n) => [n, ...flattenOrg(n.reports)]);
}

// ---- adapter config form ----------------------------------------------------------------------

export interface ConfigValues {
  /** Non-secret values by key. */
  values: Record<string, unknown>;
  /** Secret replacements typed this session, by key. A key set to null means "clear". */
  secrets: Record<string, string | null>;
}

/** Initial form values: saved config over schema defaults. Secrets start empty. */
export function initialConfigValues(schema: ConfigField[], saved: Record<string, unknown> = {}): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of schema) {
    if (f.type === "secret") continue;
    if (saved[f.key] !== undefined) out[f.key] = saved[f.key];
    else if (f.default !== undefined) out[f.key] = f.default;
    else out[f.key] = f.type === "boolean" ? false : "";
  }
  return out;
}

/** Drop empty strings and keys outside the schema before sending `adapter_config`. */
export function cleanConfig(schema: ConfigField[], values: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of schema) {
    if (f.type === "secret") continue;
    const v = values[f.key];
    if (v === undefined || v === "" || v === null) continue;
    out[f.key] = f.type === "number" && typeof v === "string" ? Number(v) : v;
  }
  return out;
}

/** Required fields still empty. Secrets that are already set on the server count as filled. */
export function missingRequired(
  schema: ConfigField[],
  cfg: ConfigValues,
  secretNames: string[] = [],
): string[] {
  return schema
    .filter((f) => f.required)
    .filter((f) => {
      if (f.type === "secret") {
        const typed = cfg.secrets[f.key];
        if (typed === null) return true; // being cleared
        if (typeof typed === "string" && typed.trim()) return false;
        return !secretNames.includes(f.key);
      }
      const v = cfg.values[f.key];
      return v === undefined || v === null || v === "";
    })
    .map((f) => f.label);
}

/** Secrets to send: only the ones the user typed or cleared. */
export function secretsPayload(cfg: ConfigValues): Record<string, string | null> | undefined {
  const entries = Object.entries(cfg.secrets).filter(([, v]) => v === null || (typeof v === "string" && v !== ""));
  return entries.length ? Object.fromEntries(entries) : undefined;
}

// ---- small things -------------------------------------------------------------------------------

/** "link.created" -> "Link created". */
export function humaniseAction(action: string): string {
  const words = action.replace(/[._-]+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : "Activity";
}

/** Replace the `<TOKEN>` placeholder in setup text with a real secret, for display on the one page that holds it. */
export function fillToken(text: string, secret: string | null): string {
  return secret ? text.split("<TOKEN>").join(secret) : text;
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

// ---- tokens, wake edits and the activity feed -------------------------------------------------

/** Token state as a StatusPill value and word. */
export function tokenStatus(t: { revoked_at: string | null; expires_at: string | null }, now: Date = new Date()): { status: string; label: string } {
  if (t.revoked_at) return { status: "cancelled", label: "Revoked" };
  if (t.expires_at && Date.parse(t.expires_at) <= now.getTime()) return { status: "expired", label: "Expired" };
  return { status: "connected", label: "Active" };
}

export type WakeEdit = { ok: true; patch: { wake?: { url: string; key: string } | null } } | { ok: false; error: string };

/**
 * What to send for the wake webhook after the form was edited. The key is never returned by the
 * API, so changing the URL means typing the key again; leaving both alone sends nothing.
 */
export function wakeEdit(current: { url: string; has_key: boolean } | null, url: string, key: string): WakeEdit {
  const u = url.trim();
  const k = key.trim();
  if (!u) {
    if (k) return { ok: false, error: "Add the wake URL, or clear the key." };
    return { ok: true, patch: current ? { wake: null } : {} };
  }
  try {
    const p = new URL(u).protocol;
    if (p !== "https:" && p !== "http:") throw new Error("scheme");
  } catch {
    return { ok: false, error: "The wake URL must start with https://." };
  }
  if (current && current.url === u && !k) return { ok: true, patch: {} };
  if (!k) return { ok: false, error: "Enter the wake key too. It is stored encrypted and never shown again." };
  return { ok: true, patch: { wake: { url: u, key: k } } };
}

/** One line for the activity feed: the action in words plus the first readable detail. */
export function activitySummary(item: { action: string; entity_type: string | null; details: Record<string, unknown> }): { title: string; detail: string } {
  const keys = ["label", "name", "tool", "title", "summary"];
  const hit = keys.map((k) => item.details?.[k]).find((v): v is string => typeof v === "string" && v.length > 0);
  return { title: humaniseAction(item.action), detail: hit ?? (item.entity_type ? item.entity_type.replace(/_/g, " ") : "") };
}
