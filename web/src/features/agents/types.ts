// REST contract for the agents feature: docs/build/API-wave1.md §1. Keep these in step with it.

export type Scope = "kb:read" | "kb:write" | "connectors:read" | "connectors:write" | "handoffs:work" | "handoffs:delegate";
export type LinkKind = "claude" | "chatgpt" | "grok" | "muse" | "hermes" | "openclaw" | "bridge" | "custom";
export type LinkStatus = "pending" | "active" | "disabled" | "revoked";
export type WritePolicy = "require_approval" | "allow";
export type AdapterType = "mailbox" | "runs_http" | "openclaw_gateway" | "bridge" | "boat_managed";
export type AgentStatusValue = "ready" | "working" | "needs_you" | "offline" | "paused";
export type Where = "cloud" | "your_machine" | "local_harness" | "terminal";

export interface Link {
  id: string;
  public_id: string;
  kind: LinkKind;
  label: string;
  status: LinkStatus;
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

export interface Token {
  id: string;
  link_id: string;
  name: string;
  scopes: Scope[] | null;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  created_at: string;
}

export interface AdapterCapabilities {
  can_wake: boolean;
  can_stream: boolean;
  can_cancel: boolean;
  reports_cost: boolean;
  keeps_session: boolean;
  can_ask: boolean;
}

export interface ConfigField {
  key: string;
  label: string;
  type: "text" | "url" | "secret" | "select" | "number" | "boolean";
  required: boolean;
  hint?: string;
  options?: { value: string; label: string }[];
  default?: unknown;
}

export interface AdapterInfo {
  type: AdapterType;
  installed: boolean;
  capabilities: AdapterCapabilities | null;
  config_schema: ConfigField[];
}

// ---- managed agents (docs/build/MANAGED-BOAT-AGENTS.md §5) ------------------------------------

export type ManagedState = "provisioning" | "ready" | "stopping" | "stopped" | "starting" | "deleting" | "failed" | "deleted";
export type ManagedAction = "start" | "stop" | "restart" | "retry";

/** Present on agents whose `adapter_type` is `boat_managed`. Provider ids and raw errors stay server-side. */
export type ManagedProvider = "fake" | "boat";

export interface ManagedInfo {
  provider?: ManagedProvider;
  state: ManagedState;
  model_id: string;
  color: string;
  operation_id: string | null;
  error_code: string | null;
}

export interface ManagedChoice {
  id: string;
  label: string;
}

/** GET /managed-agents/options. `enabled: false` hides every create entry point. */
export interface ManagedOptions {
  enabled: boolean;
  models: ManagedChoice[];
  colors: ManagedChoice[];
  provider: ManagedProvider | null;
  size: string | null;
  estimate_monthly_usd: number | null;
}

export interface ManagedCreate {
  name: string;
  model_id: string;
  color: string;
}

/** Any subset of the three editable fields. */
export type ManagedPatch = Partial<ManagedCreate>;

/** 202 body of create, action and delete. */
export interface ManagedOperationRef {
  agent_id: string;
  operation_id: string;
}

/** GET /managed-agents/operations/{id}. */
export interface ManagedOperation extends ManagedOperationRef {
  action: "create" | "start" | "stop" | "restart" | "delete";
  state: "pending" | "done" | "failed";
  error_code: string | null;
  retryable: boolean;
}

export interface Agent {
  product?: import("./products").AgentProduct | "demarly";
  managed?: ManagedInfo | null;
  link_kind?: LinkKind | null;
  delivery_mode?: VerifiedDelivery | null;
  can_set_up_automatic_checking?: boolean;
  id: string;
  public_id: string;
  link_id: string | null;
  name: string;
  title: string;
  capabilities: string;
  reports_to: string | null;
  is_orchestrator: boolean;
  status: AgentStatusValue;
  adapter_type: AdapterType;
  adapter_config: Record<string, unknown>;
  adapter_capabilities: AdapterCapabilities | null;
  where: Where;
  position: { x: number; y: number } | null;
  secret_names: string[];
  paused_at: string | null;
  last_seen_at: string | null;
  created_at: string;
}

export type OrgNode = Agent & { reports: OrgNode[] };

export interface LinkCreate {
  kind: LinkKind;
  label: string;
  scopes?: Scope[];
  auth_mode?: "token" | "oauth";
  write_policy?: WritePolicy;
  wake?: { url: string; key: string };
}

export interface LinkPatch {
  label?: string;
  scopes?: Scope[];
  status?: "active" | "disabled";
  write_policy?: WritePolicy;
  /** `null` removes the wake webhook. */
  wake?: { url: string; key: string } | null;
}

export interface AgentCreate {
  product?: import("./products").AgentProduct | null;
  name: string;
  title?: string;
  capabilities?: string;
  link_id?: string | null;
  adapter_type: AdapterType;
  adapter_config?: Record<string, unknown>;
  secrets?: Record<string, string>;
  reports_to?: string | null;
}

export interface AgentPatch extends Partial<Omit<AgentCreate, "secrets">> {
  /** A `null` value deletes that secret. */
  secrets?: Record<string, string | null>;
}

export interface MintedToken {
  token: Token;
  secret: string;
}

export interface LinkSetup {
  mcp_url: string;
  instructions_text: string;
  snippets: { title: string; language: string; code: string }[];
}

export interface VerifyResult {
  wake: "sent" | "none" | "failed";
  detail?: string;
  started_at: string;
}

export interface TestResult {
  ok: boolean;
  checks: { name: string; ok: boolean; detail: string }[];
}

/** From GET /me (foundation). Only the parts this package reads. */
export interface MeInfo {
  user: { id: string; email: string; name: string };
  tenant: { id: string; name: string; slug: string | null; timezone: string };
  auth_mode: string;
  features: { composio: boolean; router_model: boolean; embeddings: boolean; local_agent_urls: boolean };
  installed: { features: string[]; adapters: string[]; mcp_tools: string[]; mcp_endpoint: boolean };
  public_api_url: string;
  version: string;
}

export interface ActivityItem {
  id: string;
  seq: number;
  actor_type: string;
  actor_id: string | null;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface ActivityPage {
  items: ActivityItem[];
  has_more: boolean;
}

// ---- connect attempts (docs/build/API-connect.md) ---------------------------------------------

export type ConnectPhase = "waiting" | "authorized" | "checking_tools" | "testing_wake" | "connected" | "failed" | "expired";
export type VerifiedDelivery = "wakes_on_handoff" | "checks_on_schedule" | "checks_when_asked" | "wakes_via_browser";
export type DeliveryMode = VerifiedDelivery | "unverified";

export interface ConnectAttempt {
  id: string;
  link_id: string;
  link_public_id: string;
  product: import("./products").AgentProduct;
  auth_mode: "oauth" | "token";
  mcp_url: string;
  /** Server-written owner instructions. The panel shows its own vendor steps; this is the fallback. */
  setup_steps: string;
  /** The per-link OAuth command for terminal clients. Never contains a credential. */
  terminal_commands?: { add: string; login: string; remove: string } | null;
  /** Agent chat message. VPS attempts may include a one-time code in the owner response. */
  setup_message: string;
  phase: ConnectPhase;
  phase_timestamps: Partial<Record<ConnectPhase, string>>;
  created_at: string;
  updated_at: string;
  /** The original registration deadline. */
  expires_at: string;
  registered_at: string | null;
  agent_id: string | null;
  agent_public_id: string | null;
  reconnect_agent_id: string | null;
  delivery_mode: DeliveryMode;
  delivery_verified_at: string | null;
  delivery_check_id: string | null;
  delivery_check_expires_at: string | null;
  error_code: string | null;
  /** Server wording for the delivery mode (newer APIs). The UI keeps its own words for known modes. */
  delivery_label?: string;
  /** VPS tiles: when the one-time pairing code inside `setup_message` stops working. */
  pairing_expires_at?: string | null;
  subscription_expires_at?: string | null;
}

export interface ConnectCreate {
  product: import("./products").AgentProduct | "grok" | "bridge";
  reconnect_agent_id?: string | null;
}
