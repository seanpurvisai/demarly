// Pure helpers for the connectors UI: tool grouping, grant cells, payload previews, approval wording.
// Kept free of React so they are cheap to test.
import type {
  AgentLink,
  Approval,
  Connection,
  Grant,
  GrantMode,
  GrantResource,
  Tool,
  ToolMode,
  ToolRisk,
  Toolkit,
  WritePolicy,
} from "./types";

/* ---------- Tools grouped by risk ---------- */

export const RISK_ORDER: readonly ToolRisk[] = ["read", "write", "destructive"];

export const RISK_META: Record<ToolRisk, { label: string; hint: string }> = {
  read: { label: "Read", hint: "Looks at your data. Cannot change anything." },
  write: { label: "Write", hint: "Makes changes you can undo, such as drafting, adding or updating." },
  destructive: { label: "Destructive", hint: "Deletes, sends or revokes. Not part of read and write; turn on one at a time." },
};

export type ToolGroup = { risk: ToolRisk; label: string; hint: string; tools: Tool[] };

/** An unknown risk value is treated as a write, the safer reading than "read". */
export function normaliseRisk(risk: string): ToolRisk {
  return risk === "read" || risk === "write" || risk === "destructive" ? risk : "write";
}

/** Read, then write, then destructive. Empty groups are left out. Tools are sorted by name. */
export function groupToolsByRisk(tools: readonly Tool[]): ToolGroup[] {
  return RISK_ORDER.map((risk) => ({
    risk,
    ...RISK_META[risk],
    tools: tools.filter((t) => normaliseRisk(t.risk) === risk).sort((a, b) => a.name.localeCompare(b.name)),
  })).filter((g) => g.tools.length > 0);
}

/** Which tools a mode switches on. `custom` is whatever the user picked. */
export function toolsOnForMode(tools: readonly Tool[], mode: ToolMode, custom: ReadonlySet<string>): Set<string> {
  const on = new Set<string>();
  for (const t of tools) {
    const risk = normaliseRisk(t.risk);
    if (mode === "read" && risk === "read") on.add(t.slug);
    else if (mode === "read_write" && (risk === "read" || risk === "write")) on.add(t.slug);
    else if (mode === "custom" && custom.has(t.slug)) on.add(t.slug);
  }
  return on;
}

export const TOOL_MODES: { value: ToolMode; label: string; blurb: string }[] = [
  { value: "read", label: "Read only", blurb: "Agents can look at your data and nothing else." },
  { value: "read_write", label: "Read and write", blurb: "Adds changes. Writes can wait for your approval first." },
  { value: "custom", label: "Custom", blurb: "Start from nothing and pick each tool yourself." },
];

/** "Read only", "Read and write", "Custom, 4 tools". */
export function toolAccessSummary(connection: Pick<Connection, "tool_mode" | "tools">): string {
  switch (connection.tool_mode) {
    case "read":
      return "Read only";
    case "read_write":
      return "Read and write";
    case "custom": {
      const n = connection.tools?.length ?? 0;
      return `Custom, ${n} ${n === 1 ? "tool" : "tools"}`;
    }
    default:
      return "Not set";
  }
}

/* ---------- Toolkits ---------- */

export type ToolkitGroup = { category: string; toolkits: Toolkit[] };

export function filterToolkits(toolkits: readonly Toolkit[], query: string, category: string) {
  const needle = query.trim().toLowerCase();
  return toolkits.filter((app) =>
    (!category || app.category === category) &&
    [app.name, app.key, app.category, app.description].some((value) => value.toLowerCase().includes(needle))
  );
}

/** Providers mix "communication" with "Communication": catalogue names win over raw slugs. */
const CATEGORY_ALIASES: Record<string, string> = { sales: "CRM and sales", crm: "CRM and sales", email: "Email and calendar", chat: "Communication" };

/** Sentence case, merged case-insensitively with a category already in the list ("sales" joins "CRM and sales"). */
export function normalizeCategories<T extends { category: string }>(toolkits: readonly T[]): T[] {
  const known = new Map<string, string>();
  for (const t of toolkits) {
    const c = t.category?.trim();
    if (c && c[0] === c[0].toUpperCase() && c[0] !== c[0].toLowerCase()) known.set(c.toLowerCase(), c);
  }
  const fix = (raw: string) => {
    const c = raw?.trim().replace(/_+/g, " ");
    if (!c) return "Other";
    const lower = c.toLowerCase();
    const alias = CATEGORY_ALIASES[lower];
    return known.get(lower) ?? (alias && known.has(alias.toLowerCase()) ? alias : null) ?? c[0].toUpperCase() + c.slice(1);
  };
  return toolkits.map((t) => ({ ...t, category: fix(t.category) }));
}

/** Group by category (A to Z, "Other" last), apps A to Z inside each. */
export function groupToolkits(toolkits: readonly Toolkit[]): ToolkitGroup[] {
  const map = new Map<string, Toolkit[]>();
  for (const t of toolkits) {
    const cat = t.category?.trim() || "Other";
    const list = map.get(cat) ?? [];
    list.push(t);
    map.set(cat, list);
  }
  return [...map.entries()]
    .sort(([a], [b]) => (a === "Other" ? 1 : b === "Other" ? -1 : a.localeCompare(b)))
    .map(([category, list]) => ({ category, toolkits: list.sort((x, y) => x.name.localeCompare(y.name)) }));
}

/* ---------- Grants ---------- */

export const KNOWLEDGE_KEY = "all";

export function grantKey(linkId: string, type: GrantResource, key: string): string {
  return `${linkId}|${type}|${key}`;
}

export function indexGrants(grants: readonly Grant[]): Map<string, Grant> {
  return new Map(grants.map((g) => [grantKey(g.link_id, g.resource_type, g.resource_key), g]));
}

/** What applies when no grant row exists (API-wave1 §3): connectors read; knowledge follows the link's scopes. */
export function defaultGrant(link: Pick<AgentLink, "id" | "scopes">, type: GrantResource, key: string): Grant {
  let mode: GrantMode = "read";
  if (type === "knowledge") {
    mode = link.scopes.includes("kb:write") ? "propose" : link.scopes.includes("kb:read") ? "read" : "none";
  } else if (!link.scopes.includes("connectors:read") && !link.scopes.includes("connectors:write")) {
    mode = "none";
  }
  return { link_id: link.id, resource_type: type, resource_key: key, mode, tools: null, explicit: false };
}

export function resolveGrant(
  index: ReadonlyMap<string, Grant>,
  link: Pick<AgentLink, "id" | "scopes">,
  type: GrantResource,
  key: string,
): Grant {
  return index.get(grantKey(link.id, type, key)) ?? defaultGrant(link, type, key);
}

export type GrantCell = { mode: GrantMode; label: string; isDefault: boolean };

const CONNECTOR_LABELS: Record<string, string> = {
  none: "No access",
  read: "Read",
  read_write: "Read and write",
};
const KNOWLEDGE_LABELS: Record<string, string> = {
  none: "No access",
  read: "Read",
  propose: "Propose edits",
};

/** The words shown in a grid cell. Defaulted cells (`explicit: false`) are flagged for a quieter look. */
export function grantCell(grant: Pick<Grant, "resource_type" | "mode" | "tools" | "explicit">): GrantCell {
  let label: string;
  if (grant.mode === "custom") {
    const n = grant.tools?.length ?? 0;
    label = `Custom, ${n} ${n === 1 ? "tool" : "tools"}`;
  } else if (grant.resource_type === "knowledge") {
    label = KNOWLEDGE_LABELS[grant.mode] ?? "No access";
  } else {
    label = CONNECTOR_LABELS[grant.mode] ?? "No access";
  }
  return { mode: grant.mode, label, isDefault: !grant.explicit };
}

export type ModeOption = { value: GrantMode; label: string; blurb: string };

export function grantModeOptions(type: GrantResource): ModeOption[] {
  if (type === "knowledge") {
    return [
      { value: "none", label: "No access", blurb: "This account cannot see your knowledge pages." },
      { value: "read", label: "Read", blurb: "Can search and read pages." },
      { value: "propose", label: "Propose edits", blurb: "Can read, and suggest changes that wait for your review." },
    ];
  }
  return [
    { value: "none", label: "No access", blurb: "This account cannot use this connector." },
    { value: "read", label: "Read", blurb: "Read tools only." },
    { value: "read_write", label: "Read and write", blurb: "Read and write tools, subject to the account's write policy." },
    { value: "custom", label: "Custom", blurb: "Only the tools you pick." },
  ];
}

/** A sentence when the connector's own tool access limits what a grant can do; otherwise null. */
export function grantCapNote(connection: Pick<Connection, "name" | "tool_mode"> | undefined, mode: GrantMode): string | null {
  if (!connection) return null;
  if (connection.tool_mode === "read" && (mode === "read_write" || mode === "custom")) {
    return `${connection.name} is set to read only under Connected, so writes stay off until you change its tools.`;
  }
  return null;
}

export const WRITE_POLICY_LABEL: Record<WritePolicy, string> = {
  require_approval: "Writes need your approval",
  allow: "Writes run without asking",
};

export function writePolicyLabel(policy: string | undefined): string {
  return WRITE_POLICY_LABEL[(policy as WritePolicy) ?? "require_approval"] ?? WRITE_POLICY_LABEL.require_approval;
}

/* ---------- Payload previews ---------- */

export const COLLAPSE_CHARS = 160;
export const COLLAPSE_LINES = 4;

export type PreviewEntry = {
  key: string;
  label: string;
  /** Full text of the value. */
  value: string;
  /** Shortened text when the value is long; equal to `value` otherwise. */
  preview: string;
  collapsible: boolean;
};

/** "to_email" -> "To email", "calendarId" -> "Calendar id". */
export function humaniseKey(key: string): string {
  const words = key
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/[_\-.]+/g, " ")
    .trim()
    .toLowerCase();
  return words ? words[0].toUpperCase() + words.slice(1) : key;
}

/** Readable text for any JSON value. Strings stay as written; nested data becomes compact JSON. */
export function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "(empty)";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) {
    if (value.length === 0) return "(empty)";
    if (value.every((v) => ["string", "number", "boolean"].includes(typeof v))) return value.map(String).join(", ");
  }
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
}

export function shorten(text: string, maxChars = COLLAPSE_CHARS, maxLines = COLLAPSE_LINES): { text: string; collapsed: boolean } {
  const lines = text.split("\n");
  let out = lines.length > maxLines ? lines.slice(0, maxLines).join("\n") : text;
  let collapsed = lines.length > maxLines;
  if (out.length > maxChars) {
    out = out.slice(0, maxChars).trimEnd();
    collapsed = true;
  }
  return { text: collapsed ? `${out}…` : out, collapsed };
}

/** Key/value rows for a payload or result. `skip` leaves out keys shown elsewhere. */
export function previewEntries(record: Record<string, unknown> | null | undefined, skip: readonly string[] = []): PreviewEntry[] {
  if (!record || typeof record !== "object") return [];
  return Object.entries(record)
    .filter(([k]) => !skip.includes(k))
    .map(([key, raw]) => {
      const value = formatValue(raw);
      const short = shorten(value);
      return { key, label: humaniseKey(key), value, preview: short.text, collapsible: short.collapsed };
    });
}

export type PayloadPreview = { toolkit: string | null; tool: string | null; args: PreviewEntry[] };

/** Split an approval payload into toolkit, tool and the arguments shown to the user. */
export function previewPayload(payload: Record<string, unknown> | null | undefined): PayloadPreview {
  const p = payload ?? {};
  const str = (v: unknown) => (typeof v === "string" && v.trim() ? v.trim() : null);
  const rawArgs = p.arguments ?? p.args;
  let args: PreviewEntry[];
  if (rawArgs && typeof rawArgs === "object" && !Array.isArray(rawArgs)) {
    args = previewEntries(rawArgs as Record<string, unknown>);
  } else if (rawArgs !== undefined) {
    args = previewEntries({ arguments: rawArgs });
  } else {
    args = previewEntries(p, ["toolkit", "tool", "tool_slug"]);
  }
  return { toolkit: str(p.toolkit), tool: str(p.tool) ?? str(p.tool_slug), args };
}

/* ---------- Approvals ---------- */

/** Status word and the shared status key that carries its glyph. */
export function approvalStatusView(approval: Pick<Approval, "status" | "kind">): { status: string; label: string } {
  const request = approval.kind === "connector_request";
  switch (approval.status) {
    case "pending":
      return { status: "needs_you", label: "Waiting for you" };
    case "approved":
      return { status: "accepted", label: "Approved" };
    case "executed":
      return { status: "done", label: "Done" };
    case "rejected":
      return { status: "cancelled", label: request ? "Dismissed" : "Rejected" };
    case "failed":
      return { status: "failed", label: "Failed" };
    case "expired":
      return { status: "expired", label: "Expired" };
    default:
      return { status: String(approval.status), label: "" };
  }
}

/** The app an agent asked for, from the payload, or null. */
export function requestedToolkit(approval: Pick<Approval, "payload">): string | null {
  const p = approval.payload ?? {};
  for (const k of ["toolkit_name", "toolkit", "app"]) {
    const v = p[k];
    if (typeof v === "string" && v.trim()) return v.trim();
  }
  return null;
}

/** "gmail" -> "Gmail"; names that already have capitals are left alone. */
export function displayApp(app: string): string {
  return app === app.toLowerCase() ? app.charAt(0).toUpperCase() + app.slice(1).replace(/[_-]+/g, " ") : app;
}

/** The one-line summary shown at the top of an approval card. */
export function approvalHeadline(approval: Approval): string {
  if (approval.kind === "connector_request") {
    const app = requestedToolkit(approval);
    return app ? `An agent asked for ${displayApp(app)}` : approval.summary || approval.title || "An agent asked for an app";
  }
  return approval.summary || approval.title;
}
