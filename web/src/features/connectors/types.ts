// Wire types for the connectors feature. They mirror docs/build/API-wave1.md §3 exactly,
// plus the `Link` shape from §1 (the Access grid lists links).

export interface ProviderInfo {
  name: "composio" | "fake";
  configured: boolean;
  note: string | null;
}

export interface Toolkit {
  key: string;
  name: string;
  description: string;
  category: string;
  logo_url: string | null;
  auth: "oauth" | "api_key" | "none";
  connection_id: string | null;
  available: boolean;
  featured: boolean;
}

export type ConnectionStatus = "connected" | "pending" | "needs_sign_in" | "error";
export type ToolMode = "read" | "read_write" | "custom";

export interface Connection {
  id: string;
  toolkit: string;
  name: string;
  logo_url: string | null;
  status: ConnectionStatus;
  account_label: string | null;
  tool_mode: ToolMode;
  tools: string[] | null; // tenant-level cap
  connected_at: string | null;
  last_used_at: string | null;
  created_at: string;
}

export type ToolRisk = "read" | "write" | "destructive";

export interface Tool {
  slug: string;
  name: string;
  description: string;
  risk: ToolRisk;
  enabled: boolean;
}

export type GrantResource = "connector" | "knowledge";
export type GrantMode = "none" | "read" | "read_write" | "custom" | "propose";

export interface Grant {
  link_id: string;
  resource_type: GrantResource;
  resource_key: string; // toolkit key, or "all" for knowledge
  mode: GrantMode;
  tools: string[] | null;
  explicit: boolean; // false means the default applies
}

export type ApprovalKind = "connector_write" | "connector_request";
export type ApprovalStatus = "pending" | "approved" | "rejected" | "executed" | "failed" | "expired";

export interface Approval {
  id: string;
  public_id: string;
  kind: ApprovalKind;
  title: string;
  summary: string;
  payload: Record<string, unknown>;
  status: ApprovalStatus;
  result: Record<string, unknown> | null;
  error: string | null;
  link_id: string | null;
  link_label: string | null;
  agent_id: string | null;
  handoff_id: string | null;
  created_at: string;
  decided_at: string | null;
}

// From the agents feature (API-wave1 §1). Declared here so this package does not import another one.
export type Scope = "kb:read" | "kb:write" | "connectors:read" | "connectors:write" | "handoffs:work" | "handoffs:delegate";
export type LinkKind = "claude" | "chatgpt" | "grok" | "muse" | "hermes" | "openclaw" | "bridge" | "custom";
export type WritePolicy = "require_approval" | "allow";

export interface AgentLink {
  id: string;
  public_id: string;
  kind: LinkKind;
  label: string;
  status: "pending" | "active" | "disabled" | "revoked";
  scopes: Scope[];
  auth_mode: "token" | "oauth";
  write_policy: WritePolicy;
  wake: { url: string; has_key: boolean } | null;
  mcp_url: string;
  agent_count: number;
  token_count: number;
  last_seen_at: string | null;
  created_at: string;
}

// Request bodies
export interface ConnectBody {
  toolkit: string;
  return_url: string;
}
export interface ConnectResult {
  connection: Connection;
  redirect_url: string | null;
}
export interface SetToolsBody {
  mode: ToolMode;
  tools?: string[];
}
export interface SetGrantBody {
  link_id: string;
  resource_type: GrantResource;
  resource_key: string;
  mode: GrantMode;
  tools?: string[];
}
