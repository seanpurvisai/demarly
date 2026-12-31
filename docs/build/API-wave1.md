# Core REST contracts: agents, knowledge, connectors

This file is the contract between the API and web packages of the agents, knowledge and connectors features.
The API implements it exactly and the web app codes against it exactly. When a change is needed, keep the
listed fields and add to them, and say so in the pull request. All paths are under `/api`. All
routes use `current_principal`. Errors use the foundation's JSON error shape. Timestamps are ISO 8601 strings.
Lists are plain JSON arrays unless a wrapper object is shown.

## 1. Agents feature (`features/agents`)

```ts
type Scope = "kb:read" | "kb:write" | "connectors:read" | "connectors:write" | "handoffs:work" | "handoffs:delegate";
type LinkKind = "claude" | "chatgpt" | "grok" | "muse" | "hermes" | "openclaw" | "bridge" | "custom";

interface Link {
  id: string; public_id: string; kind: LinkKind; label: string;
  status: "pending" | "active" | "disabled" | "revoked";
  scopes: Scope[]; auth_mode: "token" | "oauth";
  write_policy: "require_approval" | "allow";      // stored in agent_links.config.write_policy; default require_approval
  wake: { url: string; has_key: boolean } | null;  // optional wake webhook; the key is never returned
  mcp_url: string;                                 // PUBLIC_API_URL + /mcp/l/<public_id>
  agent_count: number; token_count: number;
  last_seen_at: string | null; created_at: string;
}
interface Token {
  id: string; link_id: string; name: string; scopes: Scope[] | null;   // null = all the link's scopes
  expires_at: string | null; revoked_at: string | null; last_used_at: string | null; created_at: string;
}
interface AdapterInfo {
  type: "mailbox" | "runs_http" | "openclaw_gateway" | "bridge";
  installed: boolean;                               // false until that adapter is built
  capabilities: { can_wake: boolean; can_stream: boolean; can_cancel: boolean; reports_cost: boolean; keeps_session: boolean; can_ask: boolean } | null;
  config_schema: ConfigField[];                     // from the adapter; [] when not installed
}
interface ConfigField { key: string; label: string; type: "text" | "url" | "secret" | "select" | "number" | "boolean"; required: boolean; hint?: string; options?: { value: string; label: string }[]; default?: unknown }
interface Agent {
  id: string; public_id: string; link_id: string | null;
  name: string; title: string; capabilities: string;         // capabilities = the paragraph the router reads
  product: string;                                           // configured override or link-based default
  reports_to: string | null; is_orchestrator: boolean;
  status: "ready" | "working" | "needs_you" | "offline" | "paused";
  adapter_type: AdapterInfo["type"]; adapter_config: Record<string, unknown>;   // never contains secrets
  adapter_capabilities: AdapterInfo["capabilities"];
  where: "cloud" | "your_machine" | "local_harness";          // derived from link kind / adapter type
  position: { x: number; y: number } | null;
  secret_names: string[];                                      // which adapter secrets are set, names only
  paused_at: string | null; last_seen_at: string | null; created_at: string;
}
type OrgNode = Agent & { reports: OrgNode[] };
```

| Method and path | Body | Returns |
|---|---|---|
| `GET /links` | | `Link[]` |
| `POST /links` | `{kind, label, scopes?, auth_mode?, write_policy?, wake?: {url, key}}` | `Link` (201). Default scopes: all except `handoffs:delegate`. |
| `GET /links/{id}` | | `Link` |
| `PATCH /links/{id}` | `{label?, scopes?, status?: "active"|"disabled", write_policy?, wake?: {url, key} | null}` | `Link` |
| `DELETE /links/{id}` | | 204 (revokes the link and its tokens; agents behind it keep their rows with `link_id` null) |
| `GET /links/{id}/tokens` | | `Token[]` |
| `POST /links/{id}/tokens` | `{name, scopes?, ttl_days?}` (`ttl_days: null` = no expiry) | `{token: Token, secret: string}` (201). The secret is returned once. |
| `DELETE /links/{id}/tokens/{token_id}` | | 204 |
| `GET /links/{id}/setup` | | `{mcp_url, instructions_text, snippets: {title: string, language: string, code: string}[]}` — agent-readable setup text for this link kind, plus config snippets (CLI `mcp add` commands, generic JSON, curl check). Never includes a token; uses the placeholder `<TOKEN>`. |
| `POST /links/{id}/verify` | | `{wake: "sent" | "none" | "failed", detail?: string, started_at: string}` — sends a `verify` wake if one is configured. The UI then polls `GET /links/{id}` until `last_seen_at > started_at`. |
| `GET /adapters` | | `AdapterInfo[]` (always all four types) |
| `GET /agents` | | `Agent[]` (orchestrator first) |
| `POST /agents` | `{name, title?, capabilities?, product?, link_id?, adapter_type, adapter_config?, secrets?: Record<string,string>, reports_to?}` | `Agent` (201). `reports_to` defaults to the orchestrator. |
| `GET /agents/{id}` | | `Agent` |
| `PATCH /agents/{id}` | any of the POST fields, plus `secrets` (`null` value deletes one) | `Agent`. 409 `reporting_cycle` if `reports_to` would create a cycle. |
| `DELETE /agents/{id}` | | 204. The orchestrator cannot be deleted (409). |
| `POST /agents/{id}/pause`, `POST /agents/{id}/resume` | | `Agent` |
| `POST /agents/{id}/test` | | `{ok: boolean, checks: {name: string, ok: boolean, detail: string}[]}` (adapter `test`; 409 `adapter_not_installed` when the adapter is missing) |
| `GET /agents/org` | | `OrgNode[]` (a forest; normally one root, the orchestrator) |
| `PUT /agents/positions` | `{positions: Record<agentId, {x, y} \| null>}` | 204. A `null` entry clears that agent's saved position. The batch is atomic and a missing or foreign agent returns 404. |
| `DELETE /agents/positions` | | 204. Clears all saved positions in the authenticated workspace. |

`PATCH /agents/{id}` replaces adapter settings when it includes `adapter_config`. The stored
`product` is preserved when omitted. A top-level `product` takes precedence over
`adapter_config.product`, and `product: null` restores the link-based default. A product-only patch
preserves the other adapter settings.

A successful `runs_http` connection test changes an `offline` agent to `ready`. Agents in other
states keep their status. Mailbox agents become ready after checking their inbox.

The orchestrator row (`is_orchestrator`, name from the `ORCHESTRATOR_NAME` setting, default "Demarly") is created by
`ensure_orchestrator(tenant_id)` the first time agents are listed. Status changes publish
`event: "agent"` with `{agent: Agent}` on the `tenant` topic; link changes publish `event: "link"` with `{link: Link}`.

## 2. Knowledge feature (`features/knowledge`)

```ts
interface Source { id: string; number: number; citation_prefix: string;            // e.g. "SRC-07"
  title: string; filename: string | null; mime: string | null; bytes: number | null;
  status: "pending" | "processing" | "ready" | "failed"; error: string | null;
  page_id: string | null; created_at: string }
interface PageSummary { id: string; parent_id: string | null; slug: string; title: string;
  kind: "page" | "source" | "index"; position: number; record_count: number;
  updated_at: string; updated_by: { type: "user" | "link" | "agent" | "system"; label: string } }
interface Page extends PageSummary { body_md: string; content_hash: string; source_id: string | null;
  backlinks: { id: string; title: string }[] }
interface KbRecord { id: string; citation_id: string;                              // e.g. "SRC-07-P03"
  page_id: string; page_title: string; heading: string | null; text: string; ordinal: number }
interface Hit extends KbRecord { score: number; match: "keyword" | "vector" | "both"; snippet: string }
interface Proposal { id: string; kind: "edit" | "create"; page_id: string | null; page_title: string;
  title: string; body_md: string; base_hash: string | null; summary: string;
  status: "pending" | "accepted" | "rejected" | "stale";
  proposed_by: { type: "link" | "agent" | "user"; id: string | null; label: string }; created_at: string; decided_at: string | null }
interface LogEntry { id: string; action: string; page_id: string | null; page_title: string | null;
  actor: { type: string; label: string }; note: string | null; created_at: string }
```

| Method and path | Body | Returns |
|---|---|---|
| `GET /knowledge/tree` | | `PageSummary[]` (flat, ordered by parent then position) |
| `POST /knowledge/pages` | `{title, parent_id?, body_md?}` | `Page` (201) |
| `GET /knowledge/pages/{id}` | | `Page` |
| `PUT /knowledge/pages/{id}` | `{title?, body_md?, parent_id?, position?, expected_hash}` | `Page`. 409 `hash_mismatch` (details: `{current_hash}`) when the page changed. |
| `DELETE /knowledge/pages/{id}` | | 204 |
| `GET /knowledge/pages/{id}/records` | | `KbRecord[]` |
| `GET /knowledge/sources` | | `Source[]` (newest first) |
| `POST /knowledge/sources` | multipart `files` (one or more), **or** JSON `{title, text}` | `Source[]` (201). Ingest runs as a job. |
| `GET /knowledge/sources/{id}` | | `Source` |
| `POST /knowledge/sources/{id}/retry` | | `Source`. Reprocesses the original. If the owner edited the page or approved a proposal, the reviewed revision and its citations are kept. The Knowledge log records this decision. |
| `DELETE /knowledge/sources/{id}` | | 204 (also removes its page, records and stored original) |
| `GET /knowledge/sources/{id}/download` | | the original file |
| `GET /knowledge/search?q=&limit=` | | `{hits: Hit[], mode: "keyword" | "hybrid"}` |
| `GET /knowledge/proposals?status=` | | `Proposal[]` |
| `POST /knowledge/proposals/{id}/accept`, `/reject` | | `Proposal`. Accept applies the edit; 409 `stale_proposal` if the page changed since `base_hash`. |
| `GET /knowledge/log?limit=` | | `LogEntry[]` |
| `GET /knowledge/stats` | | `{pages: number, records: number, sources: number, embeddings_enabled: boolean}` |
| `GET /knowledge/export` | | a zip of all pages as markdown |

Treat citation IDs as opaque references. The ordinal gives the current reading order. An unchanged
passage keeps its ID when moved within the same heading. Identical passages are matched in occurrence
order. Removing a passage, rewriting its text, or changing its heading retires the old ID. Reading a
retired citation returns `not_found`. New IDs on older pages can have long numeric suffixes because the
original format did not keep a history of deleted records. Use the page UUID for a legacy page whose slug
looks like a citation.

Events on the `tenant` topic: `kb.source` `{source: Source}` on every status change; `kb.proposal` `{proposal: Proposal}`;
`kb.page` `{page: PageSummary}`.

Agent-facing HTTP mirror (bearer link token with `kb:read`, not the UI principal), mounted at the root, not under
`/api`: `GET /kb/l/{link_public_id}/search?q=&limit=`, `/list`, `/read?page=<id or slug>` or `?citation=<id>`,
`/llms.txt`.

## 3. Connectors feature (`features/connectors`)

```ts
interface ProviderInfo { name: "composio" | "fake"; configured: boolean; note: string | null }
interface Toolkit { key: string; name: string; description: string; category: string; logo_url: string | null;
  auth: "oauth" | "api_key" | "none"; connection_id: string | null }
interface Connection { id: string; toolkit: string; name: string; logo_url: string | null;
  status: "connected" | "pending" | "needs_sign_in" | "error";
  account_label: string | null; tool_mode: "read" | "read_write" | "custom"; tools: string[] | null;   // tenant-level cap
  connected_at: string | null; last_used_at: string | null; created_at: string }
interface Tool { slug: string; name: string; description: string; risk: "read" | "write" | "destructive"; enabled: boolean }
interface Grant { link_id: string; resource_type: "connector" | "knowledge"; resource_key: string;   // toolkit key, or "all" for knowledge
  mode: "none" | "read" | "read_write" | "custom" | "propose"; tools: string[] | null; explicit: boolean }  // explicit=false means the default applies
interface Approval { id: string; public_id: string; kind: "connector_write" | "connector_request";
  title: string; summary: string;                       // one human line: "Send email via Gmail to …"
  payload: Record<string, unknown>;                     // toolkit, tool, arguments (shown to the user)
  status: "pending" | "approved" | "rejected" | "executed" | "failed" | "expired";
  result: Record<string, unknown> | null; error: string | null;
  link_id: string | null; link_label: string | null; agent_id: string | null; handoff_id: string | null;
  created_at: string; decided_at: string | null }
```

| Method and path | Body | Returns |
|---|---|---|
| `GET /connectors/provider` | | `ProviderInfo` |
| `GET /connectors/toolkits?q=` | | `Toolkit[]` |
| `GET /connectors/connections` | | `Connection[]` |
| `POST /connectors/connections` | `{toolkit, return_url}` | `{connection: Connection, redirect_url: string | null}` (201). With a redirect the UI sends the browser there; the provider returns to `return_url?connection=<id>`. The fake provider connects at once. |
| `POST /connectors/connections/{id}/confirm` | | `Connection` (poll the provider after the OAuth return) |
| `DELETE /connectors/connections/{id}` | | 204 |
| `GET /connectors/connections/{id}/tools` | | `Tool[]` |
| `PUT /connectors/connections/{id}/tools` | `{mode: "read" | "read_write" | "custom", tools?: string[]}` | `Connection` |
| `GET /connectors/grants` | | `Grant[]` — one entry per (link, connected toolkit) and one knowledge entry per link, defaults filled in |
| `PUT /connectors/grants` | `{link_id, resource_type, resource_key, mode, tools?}` | `Grant` |
| `GET /approvals?status=` | | `Approval[]` (newest first; default all) |
| `GET /approvals/{id}` | | `Approval` |
| `POST /approvals/{id}/approve`, `POST /approvals/{id}/reject` | | `Approval`. Approve executes the stored call synchronously and returns `executed` or `failed`. |

Toolkit categories use the static catalogue's sentence-case names. Curated entries keep their
catalogue category. Provider-only entries use a matching catalogue category or fall back to
`Developer tools` when no category maps.

Default access when no grant row exists: connectors `read` for every connected toolkit (read tools only);
knowledge follows the link's scopes (`kb:read` → `read`, `kb:write` → `propose`). A write needs an explicit
`read_write` or `custom` grant **and** is subject to the link's `write_policy`.
Events on the `tenant` topic: `approval` `{approval: Approval}`; `connection` `{connection: Connection}`.

## 4. Foundation routes already live

`GET /health`, `GET /me` → `{user: {id, email, name}, tenant: {id, name, slug, timezone}, features: {...}}`,
`GET /activity?after=&limit=`, `GET /events` (SSE, `tenant` topic; resume with `?after=`).
SSE resume everywhere uses the `after` query parameter or the `Last-Event-ID` header.
