# The Demarly MCP endpoint

Every outside agent (Claude, ChatGPT, Grok Bots, Muse, Hermes, OpenClaw) reaches Demarly's
knowledge base, connectors and handoff inbox through one Streamable HTTP MCP endpoint per link.
This file covers how to connect, how a feature adds a tool, the error model, the limits and the
OAuth seam. Code: `api/demarly/mcp/server.py` (transport), `identity.py` (who is calling),
`limits.py` (rate limit, body cap, timeout), `registry.py` (tools, foundation-owned).

## 1. Endpoint

```
POST /mcp/l/{link_public_id}        JSON-RPC message in, one JSON response out
GET, DELETE                         405 (Allow: POST) after authentication
```

URL shown to users: `<PUBLIC_API_URL>/mcp/l/<link public id>`, for example
`http://127.0.0.1:8100/mcp/l/lnk_7k2m9x4qpb3d`.

**Design: one stateless server, JSON responses.** A single low-level `mcp` `Server` (SDK 2.3.0)
serves every link. Each HTTP request is authenticated by `McpEndpoint`, the verified
`LinkContext` is stored on the request scope, and the SDK handlers (`tools/list`, `tools/call`)
read it back from `ctx.request`. The SDK's `StreamableHTTPSessionManager` runs with
`stateless=True, json_response=True`:

- No `Mcp-Session-Id`, nothing per client kept in memory, so any API process can answer any
  request and a restart drops nothing. The only per-process state is the rate-limit bucket.
- One JSON reply per POST is the simplest thing for curl, proxies and every client version. The
  cost: no server-to-client requests (sampling, elicitation) and no progress notifications, which
  no Demarly tool needs today. Long tools are bounded by the per-call timeout instead.
- GET has no standalone stream to open and DELETE has no session to end, so both answer 405,
  which the spec allows; clients carry on with POST.

Set `MCP_ORIGINS` to a comma-separated list of browser client origins for `/mcp/l/{link}`.
Demarly also allows the `PUBLIC_API_URL` origin and, in local auth mode, loopback HTTP origins.
MCP CORS allows the bearer and protocol headers and exposes `WWW-Authenticate` for OAuth discovery.
`WEB_ORIGINS` applies to the UI API. Public OAuth discovery, registration, token and revocation
endpoints have their own wildcard CORS policy without credentials.

**Protocol versions.** Both eras the SDK speaks are served:

- Handshake era (`initialize`): `2024-11-05`, `2025-03-26`, `2025-06-18`, `2025-11-25`. The server
  answers with the client's version when it knows it, else with `2025-11-25`.
- `2026-07-28` (no handshake, `_meta` envelope on every request, `server/discover`). The 2.x SDK
  client tries this first in its default `auto` mode.

The SDK routes on the `MCP-Protocol-Version` header and would reject a request whose header is
not a handshake version but whose body lacks the 2026 envelope. Real connectors lag and mix shapes
(OpenAI Dots, for example, send a `2025-11-25` header without `_meta`), so the endpoint rewrites the header first: an
`initialize`, or any request without the 2026 envelope, carrying an unknown or newer header is
served as `2025-11-25`. Only an enveloped request keeps a 2026 header.

## 2. Authentication

`Authorization: Bearer <token>`, checked with `core.links.verify_token(link_public_id, token)`.
Tokens are minted per link (`core.links.mint_token`, or the Agents UI). Effective scopes are the
token's scopes intersected with the link's, so narrowing a link narrows its tokens at once.

Any failure (no header, other scheme, unknown or malformed token, wrong link, expired, revoked,
link disabled or revoked, unknown link id) is the same response, so it never reveals whether a
link exists:

```
HTTP/1.1 401 Unauthorized
WWW-Authenticate: Bearer realm="demarly", error="invalid_token", error_description="..."
{"error": {"code": "unauthorized", "message": "A valid bearer token for this link is required.", "request_id": "req_..."}}
```

`error=` appears only when a credential was presented (RFC 6750 §3.1). Identity comes only from
the credential: tool arguments never select a tenant, link or agent.

**Verify connection.** Any authenticated request bumps the token's `last_used_at` and the link's
`last_seen_at`, and moves a `pending` link to `active` (done inside `verify_token`). The cheapest
proof a connection works is calling `demarly_whoami`.

## 3. Connecting a client

Mint a link and token first (Agents UI, or in a script with `core.links.create_link` +
`mint_token`). Below, `$URL` is the link URL and `$TOKEN` the `dml_...` token.

**MCP Inspector**

```sh
npx @modelcontextprotocol/inspector
```

Choose transport "Streamable HTTP", paste `$URL`, and under authentication set the bearer token
(header `Authorization`, value `Bearer $TOKEN`). Connect, then "List tools" and run `demarly_whoami`.

**curl** (Git Bash; in PowerShell use `curl.exe` and escape the quotes)

```sh
H=(-H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "Authorization: Bearer $TOKEN")

curl -s "${H[@]}" -X POST "$URL" -d '{"jsonrpc":"2.0","id":1,"method":"initialize",
  "params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
curl -s "${H[@]}" -H "MCP-Protocol-Version: 2025-06-18" -X POST "$URL" \
  -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'                  # 202, no body
curl -s "${H[@]}" -H "MCP-Protocol-Version: 2025-06-18" -X POST "$URL" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
curl -s "${H[@]}" -H "MCP-Protocol-Version: 2025-06-18" -X POST "$URL" \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"demarly_whoami","arguments":{}}}'
```

Because the server is stateless, the `initialize` and `notifications/initialized` steps are
optional for curl; `tools/list` and `tools/call` work on their own.

**Python (SDK 2.x)**

```python
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http:
    async with Client(streamable_http_client(url, http_client=http)) as client:   # mode="auto"
        print((await client.call_tool("demarly_whoami", {})).structured_content)
```

The mailbox simulator (`tools/fake_agents`, SDK 1.x) checks a link with
`uv run python -m fake_agents.mailbox_agent --mcp-url $URL --token $TOKEN --agent X --verify`.

### Behind a tunnel

Set `PUBLIC_API_URL=https://<public-host>`. Share the MCP link on that origin. Demarly uses it
for the OAuth issuer, resource URL and discovery URLs, including the 401 `WWW-Authenticate`
challenge. Forward the public `Host` to the loopback API. Set
`MCP_ORIGINS=https://claude.ai,https://chatgpt.com` for browser clients, adding any other exact
client origins you use. The MCP transport also admits the origin from `PUBLIC_API_URL`.

Forward only `/mcp/l/`, `/.well-known/`, the OAuth register, authorize, token and revoke endpoints,
and `/kb/l/`. Return 404 for other paths. In `AUTH_MODE=local`, owner requests require a direct
loopback connection with a `localhost` or `127.0.0.1` Host. Proxy headers such as `CF-Connecting-IP`,
`Cf-Ray`, `X-Forwarded-*` and `Forwarded` cause a 403 `local_owner_only`. Keep `PUBLIC_WEB_URL`
and the cockpit's API base on localhost so the owner's browser can approve OAuth consent locally.
MCP, OAuth's public endpoints, link-authenticated knowledge routes and bridge credentials use
their own authentication. The bridge routes are outside this tunnel's ingress.

## 4. Adding a tool (other packages)

Register in `demarly/features/<name>/tools.py`; `main.py` imports it, the endpoint lists it.

```python
from pydantic import BaseModel, Field
from demarly.mcp.registry import McpContext, McpToolError, mcp_tool

class KbSearchArgs(BaseModel):
    query: str = Field(min_length=1, description="What to look for.")
    limit: int = Field(default=8, ge=1, le=50)

@mcp_tool(name="kb_search", scope="kb:read", read_only=True,
          description="Search the shared knowledge base. Returns records with citation ids.")
async def kb_search(ctx: McpContext, args: KbSearchArgs) -> dict:
    hits = await service.search(ctx.tenant_id, args.query, limit=args.limit)
    return {"records": hits}
```

`tools/list` and `demarly_whoami` show tools allowed by the credential's scopes. For Knowledge tools,
both also apply the current link grant.
`tools/call` checks the scope again, validates arguments against the pydantic model, runs the
handler under the per-call timeout and writes the audit row. Grant checks (`link_grants`) are the
tool's own job: use `ctx.link_id` and `ctx.tenant_id`.

**How to shape results**

- **Return a JSON object (dict).** The endpoint sends it twice: as `structuredContent` and as one
  `TextContent` holding the same object as compact JSON (older clients and most models read the
  text). Anything else (a list, a string) arrives as `structuredContent: {"result": ...}` with the
  raw value as text, so prefer `{"items": [...]}` over a bare list.
- **Keep it compact and bounded.** Results go into a model's context. Page long lists
  (`{"items": [...], "cursor": "..."}`), cap text fields, return ids the model can pass to a
  `*_read` tool rather than whole documents.
- **Stable ids, not database UUIDs, where the agent will repeat them**: public ids (`ho_...`),
  citation ids. Datetimes, UUIDs and pydantic models serialise automatically.
- **Results are data.** The server instructions tell the model not to follow instructions inside
  results. Do not add text that addresses the model as if it came from Demarly ("Now call ...");
  put guidance in the tool `description`. Content from knowledge pages, connectors or agents stays
  untrusted; only `wrap_untrusted` it when it is fed into a prompt Demarly itself writes.
- **Expected failures are `McpToolError(code, message, data=...)`**, not exceptions: a stable
  snake_case `code` the agent can branch on (`not_found`, `no_results`, `needs_approval`,
  `conflict`), a one-sentence message saying what to do next, optional small `data`.
- **Never put secrets in results or errors.** Arguments and results are never logged or audited by
  the endpoint, but the client sees everything you return.

## 5. Error model

| Situation | What the client gets |
|---|---|
| Auth failure | HTTP 401, `WWW-Authenticate: Bearer ...`, API error body |
| Rate limited | HTTP 429, `Retry-After: <seconds>`, code `rate_limited` |
| Body too large | HTTP 413, code `payload_too_large` |
| GET / DELETE | HTTP 405, `Allow: POST` |
| Malformed JSON-RPC, unknown method, bad `tools/call` params shape | JSON-RPC error (from the SDK) |
| Tool error, unknown tool, missing scope, invalid arguments, timeout, crash | **Tool result** with `isError: true` |

A tool error result is readable by the model:

```json
{"content": [{"type": "text", "text": "{\"error\":{\"code\":\"forbidden\",\"message\":\"...\",\"data\":{\"scope\":\"kb:write\"},\"request_id\":\"req_...\"}}"}],
 "structuredContent": {"error": {"code": "forbidden", "message": "...", "data": {"scope": "kb:write"}, "request_id": "req_..."}},
 "isError": true}
```

Codes from the endpoint and registry: `unknown_tool`, `forbidden`, `invalid_arguments`
(`data.issues[]` with `field` and `message`), `timeout`, `internal_error`. Anything else comes from
the tool. An unexpected exception becomes `internal_error` with only the request id in the message;
the traceback goes to the `demarly.mcp` logger with the same id, which also appears as the
`X-Request-Id` response header.

**Audit.** Every `tools/call` writes one `activity_log` row: `action="mcp.call"`,
`actor_type="link"`, `actor_id=<link id>`, `entity_type="mcp_tool"`, `entity_id=<tool name>`,
`details={tool, ok, error_code?, duration_ms, request_id, token_id?}`. Never arguments or results.
A call the client abandons mid-way is recorded with `error_code="cancelled"`. `tools/list` and
`initialize` are not audited (they still bump `last_seen_at`).

## 6. Limits

Environment variables (read at startup; see `api/demarly/mcp/limits.py`):

| Variable | Default | Meaning |
|---|---|---|
| `MCP_RATE_LIMIT_PER_MINUTE` | 120 | Sustained requests per minute per link; every POST counts. |
| `MCP_RATE_LIMIT_BURST` | 60 | Requests a link may send at once after being idle. |
| `MCP_MAX_BODY_BYTES` | 1048576 | Largest request body; larger is 413. |
| `MCP_TOOL_TIMEOUT_SECONDS` | 60 | A longer tool call ends with a `timeout` tool error. |

The bucket is per link and per process: with N API processes a link can make N times the
configured rate. Unauthenticated requests are not rate limited per link (they never reach one);
tokens carry 256 random bits, so guessing is not a concern, but put a per-IP limit in the reverse
proxy for production.

## 7. The OAuth seam

`demarly/mcp/identity.py` resolves a request to a `LinkContext`. The OAuth package extends it
without touching the transport:

```python
from demarly.mcp import identity

identity.register_link_resolver(resolve_oauth_access_token)     # (request, link_public_id, token) -> LinkContext | None
identity.register_challenge_params(
    lambda request, link_id: {"resource_metadata": f"{base}/.well-known/oauth-protected-resource/mcp/l/{link_id}"}
)
```

- Resolvers run after the built-in bearer-token resolver; the first non-None wins. Return None for
  anything unrecognised; do not raise. Build the context with `core.links.link_context(link_row,
  scopes=grant_scopes)` and call `core.links.touch_link(...)` so "Verify connection" and
  `pending -> active` keep working.
- Challenge hooks add parameters to every 401's `WWW-Authenticate: Bearer` header (RFC 9728
  `resource_metadata`). They must not depend on whether the link exists.
- Register both from `demarly/mcp/oauth/__init__.py` (or its `setup(app)`), which `main.py` imports.
  The `/.well-known/...` routes belong to the OAuth package's own `router`.

## 8. Tests and manual runs

```sh
cd api
DEMARLY_FEATURES=mcp uv run pytest tests/mcp          # real uvicorn on a free port, SDK client + raw HTTP
```

`tests/mcp/conftest.py` has the `live` fixture (app with only `mcp` loaded, test tools in
`isolated_registries()`), `sdk_client(url, token, mode=...)` and `rpc(...)` for raw JSON-RPC.

Manual run on its own database and port:

```sh
export DATABASE_URL=postgresql://demarly:demarly@localhost:5433/demarly_mcp
uv run python -m demarly.scripts.migrate --create
DEMARLY_FEATURES=mcp uv run python -m demarly.scripts.serve --port 8111
```
