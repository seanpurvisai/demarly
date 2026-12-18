# Contracts between packages

Companion to `AGENTS.md` (rules) and `docs/ARCHITECTURE.md` (the big picture). This file fixes the seams
between packages so they can be built and changed independently.

## 1. Runtime choices

| Concern | Choice |
|---|---|
| Database | Postgres 17 + pgvector (Docker for development, port 5433, database `demarly`), kept portable to managed Postgres |
| Owner auth | `AUTH_MODE=local`: one owner and one tenant created at first start; every loopback UI request is that owner. `AUTH_MODE=password`: the same owner signs in with a password. The `auth.py` interface keeps a slot for a JWT mode. |
| Blob storage | `LocalBlobStore` under `./data/blobs/`, or R2 / S3-compatible storage, behind the `BlobStore` interface |
| Background work | Postgres job rows plus an in-process scheduler in the API (`jobs.py` recurring jobs) |
| Billing | Out of scope |
| Composio | Behind a `ConnectorProvider` interface. `ComposioProvider` when `COMPOSIO_API_KEY` is set, otherwise `FakeProvider` (a few fake apps with read and write tools) so everything works offline. |
| Router model | Rules and choice card always. Optional OpenAI-compatible call when `ROUTER_MODEL_BASE_URL` / `ROUTER_MODEL_API_KEY` / `ROUTER_MODEL` are set. |
| Embeddings | Keyword search always. Vectors only when `EMBEDDINGS_BASE_URL` / `EMBEDDINGS_API_KEY` / `EMBEDDINGS_MODEL` are set. |

Default ports: API **8100**, web **3100**, Postgres **5433**.

## 2. Repository layout and package boundaries

```
AGENTS.md  README.md  docker-compose.yml  .env.example  THIRD_PARTY_NOTICES.md
db/migrations/NNNN_name.sql            plain SQL, applied in filename order
api/
  pyproject.toml  uv.lock
  demarly/
    main.py          app factory; autodiscovery (§3)                    foundation
    config.py        settings from env                                  foundation
    db.py            asyncpg pool + helpers                             foundation
    auth.py          Principal, current_principal                       foundation
    storage.py       BlobStore, LocalBlobStore                          foundation
    events.py        publish / subscribe / SSE                          foundation
    jobs.py          durable job queue + recurring jobs                 foundation
    activity.py      log_activity                                       foundation
    secrets.py       encrypt / decrypt                                  foundation
    errors.py        ApiError + handlers                                foundation
    safety.py        wrap_untrusted                                     foundation
    core/links.py    links, tokens, scopes (identity core)              foundation
    mcp/registry.py  @mcp_tool, McpContext                              foundation
    mcp/server.py    MCP transport, auth, audit                         mcp package
    mcp/oauth/       OAuth 2.1 for MCP clients                          oauth package
    adapters/base.py AgentAdapter protocol, capability flags, events    foundation
    adapters/*.py    mailbox, runs_http, ...                            handoffs package / later
    features/
      agents/        links, agents, tokens, org tree                    agents package
      knowledge/     sources, pages, records, search, proposals         knowledge package
      connectors/    provider, connections, grants, approvals           connectors package
      handoffs/      handoff engine, events, tools                      orchestration package
      desk/          threads, messages, SSE; routing                    orchestration and router packages
    scripts/         migrate, seed, dev helpers                         foundation
  tests/             mirrors the package tree; conftest.py is foundation
  evals/routing/     roster + cases + scorer                            eval package
web/
  src/app/layout.tsx  globals.css  (app)/layout.tsx                     foundation
  src/app/(app)/desk|agents|connectors|knowledge|settings|handoffs/     the matching feature package
  src/features/<name>/                                                  the matching feature package
  src/components/ui/  src/components/shell/                             foundation
  src/lib/api.ts  sse.ts  format.ts  nav.ts                             foundation
  src/vendor/                                                           lifted third-party code, with headers
tools/fake_agents/   fake Hermes server, mailbox agent simulator        fake-agents package
skills/demarly/      SKILL.md + short instruction text for agents       docs package
```

A feature package on the API side has: `router.py` (exports `router: APIRouter`), `service.py`, `schemas.py`
(pydantic), optional `tools.py` (MCP tools), optional `jobs.py` (job handlers), optional `repo.py` (SQL).

## 3. Extension mechanisms (so features do not edit shared files)

- **HTTP routes.** `main.py` imports every `demarly.features.<name>.router` module and includes its `router`
  under `/api`. A feature picks its own prefix (`APIRouter(prefix="/knowledge", tags=["knowledge"])`).
- **MCP tools.** `main.py` imports every `demarly.features.<name>.tools` module. Tools register themselves:
  ```python
  from demarly.mcp.registry import mcp_tool, McpContext

  class KbSearchArgs(BaseModel):
      query: str
      limit: int = 8

  @mcp_tool(name="kb_search", scope="kb:read",
            description="Search the shared knowledge base. Returns records with citation ids.")
  async def kb_search(ctx: McpContext, args: KbSearchArgs) -> dict: ...
  ```
  `McpContext` carries `link: LinkContext` (tenant id, link id, scopes) and `request_id`. A handler returns
  JSON-serialisable data, or raises `McpToolError(code, message)`. Handlers can be called directly in tests.
- **Jobs.** `main.py` imports every `demarly.features.<name>.jobs` module. `@job_handler("kb.ingest")`
  registers a handler; `await enqueue("kb.ingest", payload, tenant_id=...)` queues one. Jobs are rows claimed
  with compare-and-set, retried with backoff, and survive restarts. `@recurring("handoffs.sweep", every=30)`
  registers a periodic task.
- **Events and SSE.** `await publish(tenant_id, topic, payload)` fans out through Postgres `LISTEN/NOTIFY`.
  Topics: `thread:<id>`, `handoff:<id>`, `tenant` (agent status, approvals, activity). `subscribe(tenant_id, topics)`
  yields events; `sse_response(...)` turns that into a keep-alive SSE stream. Payloads over the NOTIFY size limit
  are sent as a pointer and re-read.
- **Web navigation.** `web/src/lib/nav.ts` holds the five nav items; pages live at the routes in §2. A feature
  never edits the shell.
- **Web data.** `web/src/lib/api.ts` exports `api.get/post/put/patch/del<T>(path, body?)`, `apiUrl(path)` and
  `ApiError`; `web/src/lib/sse.ts` exports `useEventStream(path, onEvent)`. Features keep their own typed
  wrappers and SWR hooks in `web/src/features/<name>/`.

## 4. Database

`db/migrations/0001_init.sql` creates the core tables (see `docs/ARCHITECTURE.md`, "Data, auth and secrets"). All ids are `uuid default gen_random_uuid()`; public ids are short random strings with a
prefix (`lnk_`, `agt_`, `ho_`, ...). Every table has `tenant_id uuid not null references tenants(id)` and
`created_at timestamptz not null default now()`.

Migration number ranges (new files go in the owning package's range): foundation 0001–0099, agents 0100–0199, knowledge 0200–0299,
connectors 0300–0399, orchestration 0400–0499, mcp 0500–0599, oauth 0600–0699, router 0700–0799.

Cross-feature columns that are fixed (a feature may add columns in its own range, not rename these):

| Table | Fixed columns |
|---|---|
| `tenants` | `id, name, slug, owner_user_id` |
| `users` (local auth only) | `id, email, name` |
| `agent_links` | `id, tenant_id, public_id, kind, label, status, scopes text[], auth_mode ('token'|'oauth'), last_seen_at, wake jsonb, config jsonb` |
| `link_tokens` | `id, tenant_id, link_id, name, token_hash, scopes text[], expires_at, revoked_at, last_used_at` |
| `link_grants` | `id, tenant_id, link_id, resource_type ('connector'|'knowledge'), resource_key, mode, tools text[]` |
| `agents` | `id, tenant_id, public_id, link_id (nullable), name, title, capabilities, reports_to, status, adapter_type, adapter_config jsonb, is_orchestrator bool, position jsonb, paused_at` |
| `threads` | `id, tenant_id, title, archived_at` |
| `messages` | `id, tenant_id, thread_id, seq bigint, kind, author_type, author_id, body, data jsonb` |
| `handoffs` | `id, tenant_id, public_id, thread_id, agent_id, link_id, title, brief, context jsonb, state, state_version int, idempotency_key, lease_expires_at, accepted_at, finished_at, result jsonb, error, usage jsonb, cost_usd, cost_status, created_by_type, created_by_id` |
| `handoff_events` | `id, tenant_id, handoff_id, seq bigint, kind, data jsonb` |
| `approvals` | `id, tenant_id, public_id, kind ('connector_write'|'connector_request'), link_id, agent_id, handoff_id, title, payload jsonb, status, result jsonb, decided_by, decided_at` |
| `activity_log` | `id, tenant_id, seq bigserial, actor_type, actor_id, action, entity_type, entity_id, details jsonb` |
| `jobs` | `id, tenant_id, kind, payload jsonb, status, attempts, run_at, locked_at, last_error, dedupe_key` |

Vocabularies:

- **Scopes:** `kb:read`, `kb:write`, `connectors:read`, `connectors:write`, `handoffs:work`, `handoffs:delegate`.
- **Agent status:** `ready`, `working`, `needs_you`, `offline`, `paused`.
- **Handoff state:** `queued`, `sent`, `accepted`, `working`, `needs_input`, `done`, `failed`, `cancelled`, `stop_requested`, `expired`.
- **Message kind:** `user`, `orchestrator`, `handoff`, `result`, `question`, `approval`, `choice`, `system`.
- **Adapter type:** `mailbox`, `runs_http`, `openclaw_gateway`, `bridge`.
- **Link kind:** `claude`, `chatgpt`, `grok`, `muse`, `hermes`, `openclaw`, `bridge`, `custom`.

## 5. Cross-feature Python contracts

Signatures other packages rely on. Owners may add parameters with defaults; they may not change these.

```python
# demarly/auth.py  (foundation)
@dataclass(frozen=True)
class Principal: user_id: UUID; tenant_id: UUID; email: str
async def current_principal(request: Request) -> Principal        # FastAPI dependency for every /api route

# demarly/core/links.py  (foundation)
@dataclass(frozen=True)
class LinkContext: tenant_id: UUID; link_id: UUID; public_id: str; kind: str; scopes: frozenset[str]; token_id: UUID | None
async def create_link(tenant_id: UUID, *, kind: str, label: str, scopes: list[str], auth_mode: str = "token") -> dict
async def mint_token(tenant_id: UUID, link_id: UUID, *, name: str, scopes: list[str] | None = None, ttl_days: int = 90) -> tuple[dict, str]
async def verify_token(link_public_id: str, plaintext: str) -> LinkContext | None      # also bumps last_used_at / last_seen_at
async def revoke_token(tenant_id: UUID, token_id: UUID) -> None

# demarly/features/agents/service.py  (agents package)
async def list_agent_cards(tenant_id: UUID) -> list[AgentCard]    # id, public_id, name, title, capabilities, where, adapter_type, adapter_capabilities, status, link_id
async def get_agent(tenant_id: UUID, agent_id: UUID) -> dict | None
async def set_agent_status(tenant_id: UUID, agent_id: UUID, status: str) -> None   # publishes on topic "tenant"

# demarly/features/knowledge/service.py  (knowledge package)
async def search(tenant_id: UUID, query: str, *, limit: int = 8) -> list[RecordHit]   # citation_id, page_id, page_title, text, score

# demarly/features/connectors/approvals.py  (connectors package)
async def create_approval(tenant_id: UUID, *, kind: str, title: str, payload: dict, link_id: UUID | None = None,
                          agent_id: UUID | None = None, handoff_id: UUID | None = None) -> dict
async def decide_approval(tenant_id: UUID, approval_id: UUID, *, approve: bool, decided_by: UUID) -> dict   # executes on approve

# demarly/features/desk/service.py  (orchestration package)
async def append_message(tenant_id: UUID, thread_id: UUID, *, kind: str, body: str = "", data: dict | None = None,
                         author_type: str = "system", author_id: UUID | None = None) -> dict   # assigns seq, publishes "thread:<id>"

# demarly/features/handoffs/service.py  (orchestration package)
async def create_handoff(tenant_id: UUID, *, agent_id: UUID, title: str, brief: str, context: dict | None = None,
                         thread_id: UUID | None = None, created_by_type: str = "orchestrator",
                         created_by_id: UUID | None = None, idempotency_key: str | None = None) -> dict   # queues and dispatches
async def cancel_handoff(tenant_id: UUID, handoff_id: UUID, *, requested_by: UUID | None = None) -> dict
async def post_handoff_note(tenant_id: UUID, handoff_id: UUID, *, kind: str, data: dict) -> None   # e.g. approval outcome, follow-up
```

A package that is built before the one it calls codes against these signatures and, in tests, uses a small fake
registered through `demarly.testing` (foundation provides `override_service(path, fake)`).

## 6. Adapter contract (foundation writes `adapters/base.py`)

```python
@dataclass(frozen=True)
class AdapterCapabilities:
    can_wake: bool; can_stream: bool; can_cancel: bool; reports_cost: bool; keeps_session: bool; can_ask: bool

class AgentAdapter(Protocol):
    type: str
    capabilities: AdapterCapabilities
    def config_schema(self) -> list[ConfigField]: ...          # drives the connect form
    async def test(self, ctx: AdapterTestContext) -> AdapterTestResult: ...
    async def dispatch(self, ctx: DispatchContext) -> DispatchResult: ...   # one call = one attempt
    async def stop(self, ctx: StopContext) -> StopResult: ...               # best effort; result says confirmed or not
```

`DispatchContext` carries the handoff row, the agent and link rows, decrypted adapter secrets, the previous
session id, `on_event(kind, data)`, `on_usage(...)`, a cancel event, and an optional async
`answer_question(question, *, gate, request_id) -> str | bool | None` for streaming adapters.
The adapter signals `state: needs_input` before asking for an answer. Events use Paperclip's
`TranscriptEntry` kinds (`assistant`, `thinking`, `tool_call`, `tool_result`, `result`, `system`, `stderr`)
plus `state` for lifecycle changes. Adapters register with `@register_adapter`; asking for an unknown type raises.
Outbound HTTP from adapters goes through `demarly.net.safe_client()` (foundation): HTTPS required except for
`localhost` when `ALLOW_LOCAL_AGENT_URLS=true` (the default in the local build), timeouts set, redirects off.

## 7. MCP endpoint

- URL: `POST/GET /mcp/l/{link_public_id}` (Streamable HTTP). Auth: `Authorization: Bearer <token>` checked with
  `verify_token`, or an OAuth access token resolved to the same `LinkContext` (see `OAUTH.md`).
- A tool is listed and callable only when the link holds its scope. Knowledge and connector tools also check
  `link_grants`.
- Every call writes one `activity_log` row (`action="mcp.call"`, tool name, duration, ok or error; never arguments
  that may hold secrets) and bumps the link's `last_seen_at`.
- Built-in tools owned by the MCP package: `demarly_whoami` (link label, agents behind it, scopes; used by
  "Verify connection").
- Tool names and scopes are listed in `docs/ARCHITECTURE.md` ("The MCP endpoint"). Mailbox behaviour is
  specified there under "Mailbox specification": wake payload `demarly.wake.v1`, inbox paging, 10-minute
  accept window, 2-hour renewable lease with a 24-hour cap, one active handoff per agent.

## 8. Web conventions

- Routes: `/desk` (home), `/agents`, `/agents/new`, `/agents/[id]`, `/connectors`, `/knowledge`,
  `/knowledge/[pageId]`, `/handoffs/[id]`, `/settings`.
- Server state through SWR; live updates through `useEventStream`. No global state library.
- Names in the UI: Desk, Agents, Connectors, Knowledge, Handoff, Sources (knowledge inputs), Links
  (credentialed connections). The orchestrator is called "Demarly"; keep the name in one constant
  (`web/src/lib/brand.ts`).
- Statuses render through `StatusPill` (word + glyph). Ids (`HO-0042`, `SRC-01-P01`) render in the mono face
  with tabular figures.
