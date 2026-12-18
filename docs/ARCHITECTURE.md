# Architecture

Demarly is a cockpit for the cloud agents you already have. It does not run their reasoning: agents work on their own compute (Claude Duet, OpenAI Dots, Grok Bots, Muse, Hermes or another agent on your VPS) or on a computer Demarly manages for them. Demarly gives them one place to receive work, shared knowledge, shared connectors and a human in the loop.

```
 Browser
    │ HTTPS + SSE
    ▼
 ┌───────────────────────────────┐
 │ Web: Next.js                  │  Desk · Agents · Connectors · Knowledge · Settings
 └──────────────┬────────────────┘
                │ REST + SSE (same origin, /api)
                ▼
 ┌─────────────────────────────────────────────────────────────────────┐      ┌──────────────────┐
 │ API: FastAPI                                                        │◄────►│ Postgres 17      │
 │  REST for the UI · SSE for chat and handoff events                  │      │ + pgvector       │
 │  Router (rules, then one optional small-model call)                 │      │ jobs, events     │
 │  Adapter dispatch: mailbox wake · runs HTTP · VPS connector · managed│      └──────────────────┘
 │  MCP endpoint /mcp/l/{link}: knowledge · connectors · handoffs      │
 │  OAuth 2.1 for MCP clients                                          │
 └───────┬────────────────────┬────────────────────────┬──────────────┘
         │ tool calls         │ dispatch / wake        │ outbound WebSocket held by the connector
         ▼                    ▼                        ▼
   Composio (optional)  Cloud agents call back     Demarly VPS connector next to Hermes or
   OAuth + tool         through MCP: Claude Duet,  another agent on your server
   execution            OpenAI Dots, Grok Bots,
                        Muse, Hermes
```

Everything runs from one repository: `api/` (FastAPI), `web/` (Next.js), `db/migrations/` (plain SQL), `vps-connector/` (Go daemon for agents on a VPS), `runtime/managed-agent/` (the guest runtime for managed agents), `skills/demarly/` (instructions agents read), and `deploy/` (Cloudflare kit and Docker images). Contracts between packages are in [build/SPEC.md](build/SPEC.md).

## Links and agents

A **link** is one credentialed connection from an outside account or host: a Claude account, a ChatGPT account, an xAI account, a Hermes gateway, a VPS connector. An **agent** is a named worker behind a link. One Hermes gateway is one link with one agent; one xAI account can be one link with several Bots behind it.

The split follows the vendors. Grok plugins are account-wide, Claude Duet inherits every connector on the Claude account, and Dots use plugins installed on the ChatGPT account. A credential issued for one of them is usable by every chat on that account. So access to knowledge and connectors is granted per link, and the UI says isolation is per account. Handoffs are addressed per agent inside the inbox.

## The MCP endpoint

One Streamable HTTP endpoint per link at `/mcp/l/{link_public_id}`. Tenant and link come only from the verified credential (bearer token or OAuth access token), never from tool arguments. Tools are grouped by scope:

| Group | Tools | Scope |
|---|---|---|
| Knowledge | `kb_search`, `kb_read`, `kb_list`, `kb_grep`, `kb_propose_edit`, `kb_append_log` | `kb:read`, `kb:write` |
| Connectors | `connectors_search`, `connectors_execute`, `connectors_result`, `connectors_request` | `connectors:read`, `connectors:write` |
| Handoffs | `handoff_inbox`, `handoff_read`, `handoff_accept`, `handoff_progress`, `handoff_ask`, `handoff_finish`, `handoff_fail` | `handoffs:work` |
| Coordination | `agents_list`, `handoff_create`, `handoff_status`, `handoff_cancel` | `handoffs:delegate` |
| Identity | `demarly_whoami` | any authenticated link |

Bearer tokens (hashed at rest, scoped, expiring) serve Hermes, the VPS connector and scripts. OAuth 2.1 with discovery, PKCE and dynamic client registration serves claude.ai custom connectors and ChatGPT plugins, which cannot take a pasted token. Details: [build/MCP.md](build/MCP.md), [build/OAUTH.md](build/OAUTH.md).

The endpoint is also the return channel. Cloud agents such as Grok Bots, Dots, Muse and Claude Duet cannot be called by a third party, but they can call Demarly. A handoff is delivered by putting it in the agent's inbox; the agent accepts it, works on its own compute and finishes it through the same endpoint.

## Adapters

An adapter sends a handoff to one kind of agent. The contract (`api/demarly/adapters/base.py`) is one `dispatch` call per attempt, progress through callbacks, cancellation through a signal, and declared capabilities (`can_wake`, `can_stream`, `can_cancel`, `reports_cost`, `keeps_session`, `can_ask`) so the UI and router degrade honestly. Unknown adapter types raise.

| Adapter | How work goes out | How results come back | Stop | Used for |
|---|---|---|---|---|
| `mailbox` | The handoff is written to the inbox, with an optional wake (webhook, MCP Events for Dots, or the browser doorbell) carrying ids only | The agent calls `handoff_accept` / `handoff_progress` / `handoff_finish` | Demarly withdraws the handoff; the remote agent may keep working and the UI says so | Grok Bots, OpenAI Dots, Muse, Claude Duet, any MCP client |
| `runs_http` | `POST /v1/runs` with an idempotency key | SSE events plus status polling; output, usage and cost | `POST /v1/runs/{id}/stop` | Hermes and any agent implementing the same routes ([build/ADAPTER-runs-http.md](build/ADAPTER-runs-http.md)) |
| VPS connector | A job sent down a WebSocket the connector opened outbound | Events streamed back on the socket | Forwarded to the local harness | Hermes or another agent on your own server ([build/VPS-CONNECTOR.md](build/VPS-CONNECTOR.md)) |
| Managed | Work sent to the runtime on a VM Demarly provisions per agent | Durable run journal replayed into the handoff | Runtime cancel | Demarly-managed agents ([build/MANAGED-BOAT-AGENTS.md](build/MANAGED-BOAT-AGENTS.md)) |

### Mailbox specification

- **Wake payload** (at most 4 KiB, HTTPS only, bearer key, sent once, never retried automatically): `{"schema": "demarly.wake.v1", "kind": "inbox_updated" | "verify" | "revoked", "link": "<id>", "agent": "<name>", "handoff": "<id>", "correlation": "<id>"}`. No task content. HTTP 200 means delivered, 4xx rejected, anything else unknown.
- **`handoff_inbox(agent?, after?)`** returns up to 20 items oldest first, each `{id, agent, title, created_at, state, kind: "new" | "follow_up"}`, and a cursor. An agent that shares a link filters by its own id.
- **`handoff_read(id)`** returns the brief, the thread summary, knowledge citation ids and attachments by reference.
- **Leases.** A handoff must be accepted within 10 minutes of being offered or it returns to `queued` and the user is told. An accepted handoff holds a 2-hour lease, renewed by any `handoff_progress` call, with a 24-hour cap.
- **Concurrency.** One active handoff per agent by default; more queue behind it.
- **Follow-ups** from the user arrive as `follow_up` inbox items on the same handoff.
- **Questions.** `handoff_ask` moves the handoff to `needs_input` and puts a card in the thread. The answer comes back on the next `handoff_read` or `handoff_progress` call.
- **Verify.** "Verify connection" requires a real tool call from the agent, not just a 2xx on a wake.

## Handoff lifecycle

States: `queued`, `sent`, `accepted`, `working`, `needs_input`, `done`, `failed`, `cancelled`, `stop_requested`, `expired`.

- **Sent is not accepted.** A 2xx on a wake only moves a handoff to `sent`; it becomes `accepted` when the agent calls back. Uncertain sends are never replayed automatically.
- **State changes are compare-and-set** on a version column, so concurrent workers cannot overwrite each other.
- **Results return to the Desk.** When a handoff ends, a result message is appended to its thread and pushed over SSE.
- **Honest stop.** For mailbox agents, Stop says "Stop requested. The agent may still be working in its own app."
- **Cost** is recorded with a status of `reported`, `estimated` or `unknown`. Missing usage is not zero.

## The router

The Desk turns each user message into one decision: delegate, answer or clarify.

1. **Rules first.** An `@agent` mention routes to that agent. A reply in a thread with an open handoff goes to the same agent. A workspace with one agent routes to it.
2. **No model configured:** a choice card ranked by keyword match against agent cards.
3. **Model configured** (any OpenAI-compatible endpoint): shortlist agents, then one small call with strict JSON output. Unknown agents and malformed output fall back to the keyword match; low confidence shows the choice card.

`answer` is limited to what Demarly can state from its own records (handoff status, who is connected, knowledge lookups with citations). Details: [build/ROUTER.md](build/ROUTER.md). The routing eval lives in `api/evals/routing/`.

## Knowledge

A wiki in Postgres. **Sources** (uploaded files, kept unchanged in blob storage) become **pages** (markdown with `[[links]]` and a content hash for optimistic locking), split into **records** (paragraph chunks with stable citation ids, a `tsvector` column and an optional embedding). Agents suggest edits as **proposals** the owner reviews. `kb_search` merges keyword and vector search; keyword-only mode needs no paid service. Upkeep (summaries, cross-links) is done by your agents through `kb_propose_edit`, not by Demarly.

## Connectors

Agents reach connectors through the Demarly MCP endpoint, never through Composio directly. A grant is (link, toolkit, mode) with mode read, read-write or a custom tool list. Writes that need approval return `pending_approval` at once; the owner approves or rejects in the cockpit, Demarly executes the approved call, and the agent reads the outcome with `connectors_result`. Without a Composio key an offline fake provider is used. Details: [build/CONNECTORS.md](build/CONNECTORS.md).

## Data, auth and secrets

- Every table carries `tenant_id`, and child tables reference parents with composite foreign keys `(tenant_id, parent_id)`, so a cross-tenant reference fails at insert. Isolation is enforced in code: every query filters by the tenant of the verified principal or link.
- Owner sign-in: `AUTH_MODE=local` (loopback development only) or `AUTH_MODE=password` (single owner, scrypt hash). Link tokens are hashed, scoped, expiring and revocable; OAuth grants are revocable per link.
- Adapter credentials and other secrets are encrypted with Fernet (`SECRETS_KEY`) in the `secrets` table.
- Outbound calls to user-supplied URLs go through an SSRF guard: HTTPS only (loopback excepted in development), no private ranges, timeouts, no redirects.
- Text from knowledge, connectors and agents is wrapped with `wrap_untrusted` before it reaches a model.

## Runtime

- Jobs are rows in Postgres claimed with compare-and-set and heartbeats, so restarts neither lose nor duplicate them. Recurring sweeps (lease expiry and similar) run inside the API process.
- Events fan out through Postgres `LISTEN/NOTIFY`, so several API processes can serve SSE.
- Deployment options: [Docker Compose](guides/SELF-HOST.md) on one machine, or [Cloudflare Containers](guides/DEPLOY-CLOUDFLARE.md). Both put web and API behind one origin.
