# Connectors and approvals

Package: `api/demarly/features/connectors/`. Tests: `api/tests/connectors/`. Migration: `db/migrations/0300_connectors.sql`.
REST contract: `docs/build/API-wave1.md` §3 (implemented as written; additions listed at the end).

| Module | What it holds |
|---|---|
| `provider.py` | `ConnectorProvider` interface, data classes, `get_provider()` / `set_provider()`, `fallback_risk`, `owner_toolkit` |
| `fake_provider.py` | `FakeProvider`: four demo apps with state in Postgres |
| `composio_provider.py` | `ComposioProvider` on the installed `composio` 0.35 SDK (**unverified live**, see below) |
| `policy.py` | The pure decision function `decide_tool_access` and the knowledge-mode rules |
| `service.py` | Connections, tool modes, grants, tool resolution, execution, result bounding |
| `approvals.py` | `create_approval`, `decide_approval`, `list_pending`, `list_approvals`, `get_for_link`, `expire_overdue` |
| `tools.py` | MCP tools `connectors_search`, `connectors_execute`, `connectors_result`, `connectors_request` |
| `router.py` | REST under `/api/connectors/...` and `/api/approvals/...` |
| `jobs.py` | Recurring `connectors.expire_approvals` (every 300 s) |

## 1. Provider interface

One provider per process. `get_provider()` returns `ComposioProvider` when `COMPOSIO_API_KEY` is set, otherwise
`FakeProvider`. Everything about third-party apps goes through it; agents never see provider URLs, keys or headers.

```python
class ConnectorProvider(abc.ABC):
    name: str                                    # "composio" | "fake"
    configured: bool; note: str | None           # for GET /connectors/provider
    async def list_toolkits(query) -> list[ToolkitInfo]          # key, name, description, category, logo_url, auth
    async def get_toolkit(key) -> ToolkitInfo | None
    async def start_connection(tenant_id, toolkit, *, callback_url) -> ConnectStart   # redirect_url or active at once
    async def check_connection(tenant_id, provider_connection_id) -> ConnectionCheck  # active|pending|expired|error
    async def delete_connection(tenant_id, provider_connection_id) -> None            # already gone = success
    async def list_tools(toolkit) -> list[ToolInfo]              # slug, toolkit, name, description, risk, input_schema
    async def search_tools(query, toolkits, *, limit) -> list[ToolInfo]
    async def execute(tenant_id, tool, arguments, *, provider_connection_id) -> ExecutionResult  # never raises for tool failures
```

Risk is `read | write | destructive`, from provider annotations, with a conservative fallback: an unannotated tool
is `write`, or `destructive` if its slug names a deletion (`DELETE`, `REMOVE`, `TRASH`, ...). Tools a provider hides
from models are never listed.

Toolkit ownership of a slug uses the longest known toolkit prefix against every toolkit the provider knows, then
requires that owner to be connected (v1's prefix-collision fix: `REDDIT_ADS_*` never falls through to `reddit`).

The connector directory uses the category names in `catalog.py`. The fake provider supplies those
names directly. When merging Composio toolkits, curated entries keep their category and provider-only
entries map to a catalogue category. Unmapped provider categories use `Developer tools`.

### FakeProvider

Apps `mail`, `calendar`, `tasks`, `crm`, each with read tools, write tools and one destructive tool (22 tools).
Connecting is instant (`redirect_url: null`). State is in `connector_fake_records`, seeded per tenant with the same
fixtures on first use, so outputs are deterministic and reads reflect earlier writes (send an email, then list the
`sent` folder). Arguments are checked against each tool's schema; a bad id or missing argument is a failed result.

### ComposioProvider — unverified

No API key was available while this was built, so **it has never run against the live service**. The mapping logic
is covered by tests with a stubbed SDK client (`tests/connectors/test_composio_provider.py`); the calls follow the
installed SDK source:

| Step | SDK call (composio 0.35) |
|---|---|
| Toolkits | `toolkits.list(limit=500, sort_by="usage")`, filtered locally, cached 10 min |
| Auth config | `auth_configs.list(toolkit_slug=...)`, else `auth_configs.create(toolkit, {"type": "use_composio_managed_auth"})` |
| Connect | `connected_accounts.link(user_id=<tenant id>, auth_config_id, callback_url=<return_url?connection=id>)`; on `ComposioMultipleConnectedAccountsError` the existing ACTIVE account is adopted |
| Confirm | `connected_accounts.get(id)`; refused if its `user_id` is not this tenant |
| Delete | `connected_accounts.delete(id)`; 404 is success |
| Tools | `tools.get_raw_composio_tools(toolkits=[k], limit=1000)` and `(search=q, toolkits=[...])` |
| Risk | tags `mcpIgnore` (hidden) > `destructiveHint` > `writeOnlyHint`/`createHint`/`updateHint` > `readOnlyHint`; v1's always-gated list is destructive; `GOOGLEBIGQUERY_QUERY` is write |
| Execute | `tools.execute(slug, args, user_id=<tenant id>, connected_account_id=..., dangerously_skip_version_check=True)` on a client with `max_retries=0`, `timeout=30` |

Things to check first with a real development key: the `toolkits.list` page size and whether `limit=1000` on the
tools listing pages; that tool `tags` carry the MCP hints as in v1's annotation cache; the redirect and callback
behaviour of `link()`; and the shape of `ToolExecutionResponse.data` for large results.

**Switching to Composio:** set `COMPOSIO_API_KEY` (a development key, never production) and restart the API.
Connections made with the fake provider are not migrated; delete them first.

## 2. Connections and the tenant cap

`tenant_connections` (legacy-compatible), one row per tenant and toolkit: `provider` = toolkit key,
`composio_connection_id` = provider connection id, `status` = `active | pending | expired | error` (API:
`connected | pending | needs_sign_in | error`), `metadata` = `name`, `logo_url`, `account_label`, `tool_mode`,
`tools`, `last_used_at`.

`POST /connectors/connections` inserts the row first, then asks the provider to start with
`callback_url = return_url?connection=<row id>` (existing query parameters are kept). The UI sends the browser to
`redirect_url` when there is one and calls `POST .../{id}/confirm` after the return. Connecting an already active
toolkit is 409 `already_connected`; a non-active row is restarted. Deleting a connection also deletes its grants.

Tenant-level tool mode (the cap, default `read_write`): `read` = read tools; `read_write` = read and write tools;
`custom` = exactly the listed tools. A destructive tool is never enabled in bulk; it must be listed in `custom`.

## 3. Grants and the decision function

`link_grants` rows: `resource_type = connector`, `resource_key = <toolkit>`, `mode = none | read | read_write |
custom`, `tools` (custom only). Knowledge: `resource_type = knowledge`, `resource_key = "all"`, `mode = none | read |
propose`.

Defaults when no row exists: connector `read`; knowledge follows scopes (`kb:write` → `propose`, `kb:read` →
`read`, neither → `none`). A knowledge grant never exceeds the scopes. `service.knowledge_access(tenant, link,
scopes)` returns the effective mode for the knowledge package.

`policy.decide_tool_access(...)` is the only place that decides whether a link may call a tool. Checks, in order:

| # | Check | Refusal code |
|---|---|---|
| 1 | link holds `connectors:read` | `missing_scope` |
| 2 | toolkit connected / connection active | `not_connected` / `connection_inactive` |
| 3 | tenant cap covers the tool (`read`: read; `read_write`: read+write; `custom`: listed) | `disabled_by_workspace` |
| 4 | grant is not `none`, and covers the tool (same rules as the cap) | `not_granted` / `write_not_granted` |
| 5 | write or destructive: link also holds `connectors:write` | `missing_scope` |

When allowed: read → runs now; write with `write_policy = allow` → runs now; any other write, and every destructive
tool even with `allow`, → approval. `write_policy` is read from `agent_links.config.write_policy` (default
`require_approval`). Unknown risks are treated as `write`. The full table is in `tests/connectors/test_policy.py`.

## 4. Approval flow

Statuses: `pending → approved → executed | failed`, `pending → rejected`, `pending → expired` (7-day TTL, swept by
`connectors.expire_approvals`, also on a late decision).

1. An agent calls `connectors_execute` on a write that needs approval. A `connector_write` approval is created with
   `payload = {toolkit, tool, tool_name, risk, arguments}` and a one-line `summary`; the tool returns
   `{"status": "pending_approval", "request_id": "apr_..."}` at once. `approval` is published on the `tenant` topic.
2. The user approves or rejects (`POST /api/approvals/{id}/approve|reject`). The decision is a compare-and-set on
   `status = 'pending'`: a second click, tab or racing request gets 409 `already_decided` and never executes.
3. On approve Demarly runs the stored call synchronously through the provider (the connection must still be active
   and the tool must still exist), stores `result` (bounded) or `error`, publishes `approval`, logs activity, and
   when the approval has a `handoff_id` calls `services.call("demarly.features.handoffs.service.post_handoff_note",
   tenant, handoff_id, kind="approval", data={approval_id, request_id, kind, status, tool, result, error})` if that
   service exists.
4. The agent reads the outcome with `connectors_result(request_id)`; only the link that created the request sees it.

`approved` is transient. If the process dies while the call runs, the row stays `approved` and is never re-run, so a
write that may have happened is not repeated. The Waiting view includes approved writes without a
result, separately from requests that still need a decision. The owner should check the connected
app before requesting another change. For approved or failed writes, `connectors_result` includes
the same guidance. Neither a lost response nor a reported failure proves the app made no change.

The write claim, tenant notification and provisional handoff warning commit before the provider
call starts. The handoff timeline retains both the claim and the outcome. Only the outcome posts
a Desk card and wakes the agent. Both `handoff_read` and `handoff_progress` return the most recent
event for each approval so a confirmed result supersedes the provisional warning. Desk and
Connections refresh their approval state when the event stream reconnects or requests a resync.

`connectors_request` creates a setup card (`connector_request`). Connecting the named app completes
pending, unexpired cards for that toolkit in the workspace, including cards filed under a legacy alias.
The agent can read the `executed` result `{acknowledged: true, toolkit, connected: true}` with
`connectors_result`. A periodic sweep also closes cards that predate activation. Completing a card
grants no access, changes no tool settings and executes no write.

If the app is already connected and the agent omits the description, the response is
`{status: "connected", toolkit, message}` with no card or `request_id`. Use `connectors_search` to see
available tools. Include a description to request a specific capability on a connected app. That card
stays pending on repeated confirmation, as do description-only requests without a toolkit. The owner
can still approve a card manually to record `{acknowledged, toolkit, connected}` or reject it.

## 5. MCP tools

| Tool | Scope | Arguments | Returns |
|---|---|---|---|
| `connectors_search` | `connectors:read` | `{query, toolkit?, limit?}` | `{tools: [{slug, toolkit, description, risk, needs_approval, arguments: {properties, required}}], connected}`; only tools this link may call |
| `connectors_execute` | `connectors:read` (+ `connectors:write` for writes, checked inside) | `{tool, arguments, handoff?}` | `{status: "executed", tool, note, data, truncated}` or `{status: "pending_approval", request_id, message}` |
| `connectors_result` | `connectors:read` | `{request_id}` | `{request_id, kind, status, tool, decided_at, error, result}` |
| `connectors_request` | `connectors:read` | `{toolkit? or description?, reason}` | `{status: "pending", request_id}` (reused cards include `duplicate: true`) or `{status: "connected", toolkit, message}` without a request id |

Results are third-party content: returned as data with a `note` saying so, capped at 16,000 characters of JSON
(over the cap: `data_text` ending in `…[truncated]`, `truncated: true`, `original_chars`). Every execution writes
`activity_log` `connector.execute` with the tool slug, toolkit, outcome and route (`mcp` or `approval`), never the
arguments. `handoff` must be a handoff of the calling link (public id or uuid).

## 6. Additions to the core REST contract (API-wave1.md)

Fields added (none removed): `Approval.expires_at`; `GET /approvals` rejects an unknown `status` with 400.
Errors: 409 `already_connected`, 409 `already_decided`, 409 `approval_expired`, 400 `unknown_tool` (custom lists),
404 `unknown_toolkit`, 502 `provider_error`. The `connection` event carries `deleted: true` when a connection is
removed.
