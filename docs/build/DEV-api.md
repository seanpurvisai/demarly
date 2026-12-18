# API development guide

For contributors working under `api/`. Read `AGENTS.md` and `docs/build/SPEC.md` first; this file
covers how to run things, how to add a feature package, the choices made where SPEC is silent, and
known traps (several of them Windows-specific).

All commands run from `api/` unless stated, in a POSIX shell, PowerShell or Git Bash. Always go
through `uv run`: the project is pinned to Python 3.12, which may not be the `python` on your PATH.

## 1. Run it

```sh
# Database (from the repo root). Postgres 17 + pgvector, host port 5433, user/password/db "demarly".
docker compose up -d db

# A database of your own for manual runs (keep the default "demarly" one for the dev server).
#   PowerShell:  $env:DATABASE_URL = "postgresql://demarly:demarly@localhost:5433/demarly_<name>"
#   POSIX shell: export DATABASE_URL=postgresql://demarly:demarly@localhost:5433/demarly_<name>
uv run python -m demarly.scripts.migrate --create     # create the database if missing, apply migrations
uv run python -m demarly.scripts.migrate --status     # what is applied, what is pending

# API (8100 is the default port).
uv run python -m demarly.scripts.serve --port 8100            # add --reload while developing
#   same thing: uv run uvicorn demarly.main:create_app --factory --port 8100

curl http://127.0.0.1:8100/api/health
curl http://127.0.0.1:8100/api/me

# Offline smoke against a running all-feature API with jobs enabled and the fake connector provider.
uv run python -m demarly.scripts.smoke --api http://127.0.0.1:8151

# Checks before you open a pull request. Limit the paths to what you changed.
uv run ruff check demarly/features/<name> tests/<name>
uv run ruff format demarly/features/<name> tests/<name>
uv run pytest tests/<name>
uv run pytest                                          # everything
```

Configuration is environment variables, documented in `.env.example`. A `.env` at the repo root or in
`api/` is loaded; real environment variables win; an empty value counts as unset. The API refuses to
start on a missing or unmigrated database and says which command to run. When only some migrations
are pending it starts and logs a warning (`AUTO_MIGRATE=true` applies them at startup instead).

Interactive API docs: `http://127.0.0.1:8100/docs`.

Stopping a server you started in the background (PowerShell):

```powershell
Get-NetTCPConnection -LocalPort 8100 -State Listen | Select-Object -Expand OwningProcess -Unique |
  ForEach-Object { Stop-Process -Id $_ -Force }
```

### Owner password mode

`AUTH_MODE=local` grants owner access to direct loopback requests. `AUTH_MODE=password` provisions
the same owner and workspace at startup and requires a browser session for owner routes. If you
limit feature discovery through `DEMARLY_FEATURES`, include `owner_auth`.

From `api/`, run `uv run python -m demarly.scripts.hash_password` and supply its full scrypt output
as `OWNER_PASSWORD_HASH`. Use single quotes when putting the hash in a local `.env`. For local
development you can set `OWNER_PASSWORD` instead. The API hashes it at startup. The hash takes
precedence when both are set.

- `POST /api/auth/login` accepts `{"password":"…"}` and returns 204 with an HttpOnly, Secure,
  SameSite=Lax session cookie. It allows five attempts per IP per minute.
- `GET /api/me` returns the owner and workspace with a valid cookie or 401 when sign-in is required.
  Sessions expire after 12 hours. A new login rotates the session presented by that browser.
- `POST /api/auth/logout` revokes that session in Postgres and clears the cookie.
- Login, logout and owner writes require an exact `Origin` matching `PUBLIC_API_URL`'s origin or
  an entry in `WEB_ORIGINS`. On split local ports, use `localhost` for both URLs and set
  `WEB_ORIGINS=http://localhost:3210`, `PUBLIC_WEB_URL=http://localhost:3210`, and the web's
  `NEXT_PUBLIC_API_URL=http://localhost:8210/api` for the example ports.

For same-origin HTTPS hosting, set `PUBLIC_API_URL` and `PUBLIC_WEB_URL` to the public origin and
build the web app with `NEXT_PUBLIC_API_URL=/api`. Forward cookies and `Origin` to the API and skip
edge caching for `/api/*`. Configure the trusted proxy to overwrite forwarded client-IP headers
with the actual client IP, and configure Uvicorn to trust that proxy so the login limit is per
visitor. Route the initial `/oauth/authorize` request to the API and the resulting
`/oauth/authorize?request=…` or `?error=…` to the web app. The OAuth consent view and decision use
the owner's session. Public OAuth protocol routes and MCP, knowledge, bridge and Dot credentials
continue to use their own authentication.

## 2. Add a feature package

A feature is a folder `api/demarly/features/<name>/` with an `__init__.py`. `main.py` finds it at
startup; you never edit `main.py`. What it looks for:

| File | Must export | Effect |
|---|---|---|
| `router.py` | `router: APIRouter` | Included under `/api`. Pick your own prefix. Optional extras in the same module: `root_router` (included without `/api`), `setup(app)` (called once when the app is built), `lifespan(app)` (async context manager entered at startup, exited at shutdown). |
| `tools.py` | nothing | Imported so `@mcp_tool` runs. |
| `jobs.py` | nothing | Imported so `@job_handler` and `@recurring` run. |
| `service.py`, `schemas.py`, `repo.py` | nothing | Yours; imported by your own code. |

Also discovered: every module in `demarly/adapters/` except `base` (for `@register_adapter`), and
`demarly/mcp/server.py` and `demarly/mcp/oauth` (may export `router`, included at the root so
`/mcp/l/{link}` and `/.well-known/...` work, plus `setup(app)` and `lifespan(app)`).

A module that does not exist is skipped. A module that exists and fails to import, or a `router.py`
without a `router`, stops startup with the module named. While other packages are half-built, load
only yours:

```sh
# names: feature folders, plus mcp, oauth, adapters
DEMARLY_FEATURES=knowledge uv run pytest tests/knowledge            # Git Bash
$env:DEMARLY_FEATURES = "knowledge"; uv run pytest tests/knowledge  # PowerShell
```

### Router

```python
# demarly/features/knowledge/router.py
from uuid import UUID
from fastapi import APIRouter, Depends
from demarly.auth import Principal, current_principal
from demarly.errors import NotFound
from . import service

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

@router.get("/pages/{page_id}")
async def get_page(page_id: UUID, principal: Principal = Depends(current_principal)) -> dict:
    page = await service.get_page(principal.tenant_id, page_id)    # tenant from the principal, never from the request
    if page is None:
        raise NotFound("Page not found.")
    return page
```

Errors: raise `demarly.errors.ApiError` or a helper (`BadRequest`, `Unauthorized`, `Forbidden`,
`NotFound`, `Conflict`, `Unavailable`). Every error response has one shape:

```json
{"error": {"code": "not_found", "message": "Page not found.", "details": {}, "request_id": "req_…"}}
```

`details` and `request_id` appear only when set. Validation errors are 422 with code
`validation_error` and `details.issues[]`. Anything unhandled is a 500 `internal_error` with no
internals. Pass `code="handoff_finished"` to give the UI something stable to switch on.

### SQL

Plain SQL with `$n` parameters through `demarly.db`; rows are plain dicts.

```python
from demarly import db

rows = await db.fetch("SELECT * FROM kb_pages WHERE tenant_id = $1 ORDER BY title", tenant_id)
row = await db.fetchrow(...)            # dict | None
n = await db.fetchval(...)
changed = await db.execute_count("UPDATE ... WHERE tenant_id = $1 AND id = $2", tenant_id, page_id)

async with db.transaction():            # helpers called inside join it; nested blocks are savepoints
    await db.execute(...)
    await publish(...)                  # delivered on commit, dropped on rollback
    await enqueue(...)                  # visible to workers on commit
```

- `jsonb` parameters take Python objects and come back as Python objects. Do not `json.dumps` first:
  that stores a JSON string.
- `vector` columns take and return `list[float]`.
- Every query filters by `tenant_id`. The schema backs this up: child tables reference parents with
  composite foreign keys `(tenant_id, parent_id)`, so a cross-tenant reference fails at insert. Do the
  same in your migrations (`FOREIGN KEY (tenant_id, x_id) REFERENCES x (tenant_id, id)`); parents
  already have `UNIQUE (tenant_id, id)`.
- Display numbers (`HO-0042`, `SRC-01`): `await demarly.ids.next_number(tenant_id, "handoff")`, stored
  in the `number` column. Public ids: `demarly.ids.new_public_id("ho")`.
- Sequence allocators exist for the two resumable streams: `threads.last_message_seq` and
  `handoffs.last_event_seq`. `UPDATE ... SET last_message_seq = last_message_seq + 1 ... RETURNING`
  gives gapless numbers that commit in order.

### Migrations

Add `db/migrations/NNNN_name.sql` in the package's range (SPEC §4), lower-case, written in one go. The runner
applies files in name order, each in its own transaction, and applies a not-yet-applied file even when
higher numbers already ran. Never edit an applied file (the runner warns when a checksum changes).
`-- migrate:no-transaction` in the first ten lines runs a file outside a transaction (for
`CREATE INDEX CONCURRENTLY`). Reuse `set_updated_at()` for `updated_at` triggers. Give every table
`tenant_id uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE`.

### MCP tools

```python
# demarly/features/knowledge/tools.py
from pydantic import BaseModel
from demarly.mcp.registry import McpContext, McpToolError, mcp_tool

class KbSearchArgs(BaseModel):
    query: str
    limit: int = 8

@mcp_tool(name="kb_search", scope="kb:read", read_only=True,
          description="Search the shared knowledge base. Returns records with citation ids.")
async def kb_search(ctx: McpContext, args: KbSearchArgs) -> dict:
    hits = await service.search(ctx.tenant_id, args.query, limit=args.limit)   # ctx.link is the only identity
    if not hits:
        raise McpToolError("no_results", "Nothing matched.")
    return {"records": hits}
```

A handler takes `(ctx)` or `(ctx, args: <pydantic model>)`. The decorator returns the function
unchanged. A bad name, an unknown scope, a duplicate name or a sync handler raises at import time.
For the transport: `registry.list_tools(scopes)`, `registry.call_tool(ctx, name, arguments)`
(checks scope, validates arguments, returns JSON-ready data, raises `McpToolError` with
`unknown_tool` / `forbidden` / `invalid_arguments`), `ToolSpec.descriptor()` for `tools/list`.
`scope=None` makes a tool available to every authenticated link (for `demarly_whoami`).

### Jobs

```python
# demarly/features/knowledge/jobs.py
from demarly.jobs import Job, JobFailed, job_handler, recurring

@job_handler("kb.ingest", max_attempts=5, timeout=300)
async def ingest(job: Job) -> None:              # job.id, job.tenant_id, job.payload, job.attempts
    ...                                          # raise -> retried with backoff; JobFailed -> no retry

@recurring("kb.sweep", every=300)
async def sweep() -> None: ...                   # no arguments; sweep across tenants yourself
```

`await enqueue("kb.ingest", {"source_id": str(id)}, tenant_id=tenant_id, dedupe_key=str(id))` returns
the job row. Optional: `delay=` seconds, `run_at=`, `max_attempts=`. Handlers can run more than once
(a worker that dies mid-job is detected by a missed heartbeat and the job is requeued), so make them
idempotent. With `dedupe_key`, a second enqueue while the first job is queued or running returns
that job and does not queue another.

### Events and SSE

```python
from demarly.events import publish, sse_response, thread_topic

await publish(tenant_id, thread_topic(thread_id), {"message": row}, event="message", seq=row["seq"])

@router.get("/threads/{thread_id}/events")
async def stream(thread_id: UUID, request: Request, after: int | None = None,
                 principal: Principal = Depends(current_principal)):
    async def replay(after_seq: int) -> list[dict]:        # stored events with seq > after_seq, oldest first
        rows = await service.messages_after(principal.tenant_id, thread_id, after_seq)
        return [{"event": "message", "payload": {"message": r}, "seq": r["seq"]} for r in rows]
    return sse_response(request, principal.tenant_id, [thread_topic(thread_id)], replay=replay, after=after)
```

Wire format: `event:` is the name you passed, `data:` is the payload as JSON, `id:` is `seq` when you
gave one. The stream starts with `event: ready`, sends `: keep-alive` every 15 seconds, and resumes
from `?after=` or the browser's `Last-Event-ID`. With `replay` the stream is exact: it backfills,
drops duplicates and refills gaps. Use one sequence space per stream. Pass `contiguous=False` when the
sequence has natural holes (the activity feed). A control event `resync` means "events may have been
missed; refetch anything without a sequence number". The tenant-wide stream is `GET /api/events`
(topic `tenant`); publish agent status, approvals and similar there with a distinct `event` name.

Server-side consumers: `async with subscription(tenant_id, topics) as sub: event = await sub.get()`.

### Cross-feature calls

The package you call may not exist yet. Look functions up by the dotted path fixed in SPEC §5:

```python
from demarly.core import services
await services.call("demarly.features.desk.service.append_message", tenant_id, thread_id, kind="result", body=text)
if services.available("demarly.features.knowledge.service.search"): ...
```

In tests: `with override_service("demarly.features.desk.service.append_message", fake): ...`
(`demarly.testing`). It also patches the module attribute when the module exists. A name bound with
`from module import func` at import time is not affected, so do not import cross-feature functions
that way.

### Other foundation modules

| Need | Use |
|---|---|
| Audit / activity row | `await log_activity(tenant_id, actor_type="user", actor_id=…, action="link.created", entity_type="link", entity_id=…, details={…})`. Publishes `activity` on the `tenant` topic. Never put secrets or raw tool arguments in `details`. Actor types: `user`, `link`, `agent`, `orchestrator`, `system`. |
| Links and tokens | `demarly.core.links`: `create_link`, `list_links`, `get_link`, `get_link_by_public_id`, `update_link`, `revoke_link`, `touch_link`, `mint_token`, `list_tokens`, `verify_token`, `revoke_token`, `link_context` (for OAuth), `SCOPES`, `LINK_KINDS`. |
| Secrets | `demarly.secrets`: `put_secret(tenant_id, "agent/<id>/api_key", value)`, `get_secret`, `get_secrets(tenant_id, "agent/<id>/")` (dict for `DispatchContext.secrets`), `list_secrets` (names and hints only), `delete_secret(s)`. |
| Files | `demarly.storage`: `get_blob_store().put/get/exists/delete/delete_prefix(tenant_id, key, …)`, `new_blob_key("sources", filename)`. |
| Outbound HTTP to a user-supplied URL | `async with demarly.net.safe_client() as client:`. `check_url(url)` when the user saves a URL. Refusals raise `UnsafeUrlError` (400, `unsafe_url`). |
| Untrusted text into a prompt | `demarly.safety.wrap_untrusted(text, tag="kb_record")`, `sanitize_inline(name)`. |
| Adapters | `demarly.adapters.base`: `@register_adapter`, `get_adapter(type)` (raises `UnknownAdapterError`), `adapter_capabilities(type)` (None when not installed), the context and result dataclasses, `EVENT_KINDS`. |

## 3. Tests

`api/tests/conftest.py` gives every test session its own database
`demarly_test_<time>_<pid>_<rand>`, migrated once and dropped at the end. Rows are deleted before
each test. Add your own fixtures in `tests/<feature>/conftest.py`.

| Fixture | Gives you |
|---|---|
| `db` | The `demarly.db` module on an empty, migrated database. |
| `principal`, `tenant` | The local owner and their tenant id. |
| `other_tenant`, `make_tenant` | A second workspace, for isolation tests. |
| `make_link(scopes=…, tenant_id=…)` | A link row (all scopes by default). |
| `make_token(link=None, scopes=…, ttl_days=…)` | `(token_row, plaintext, link_row)`. |
| `app`, `client` | The FastAPI app with lifespan running, and an httpx client on it. |
| `event_hub` | A running LISTEN connection, needed for `subscription()` outside `app`. |
| `drain_jobs` | `await drain_jobs()` runs every due job in the test's task. |
| `database_url` | DSN of the session database. |

`demarly.testing`: `override_service`, `override_adapter`, `isolated_registries()` (tools, jobs and
adapters registered inside vanish afterwards), `make_mcp_context(tenant_id, link_id=…, scopes=[…])`
for calling tool handlers directly.

Rules of thumb:

- Async tests need no marker; they all share one event loop for the session.
- The job worker loop is off in tests. Enqueue, then `await jobs.drain()` (or
  `drain(wait_scheduled=True)` to also wait for retries), or call the handler directly.
- Sequences are not reset between tests; compare `seq` values relatively.
- Every feature needs at least one test proving another tenant's row cannot be read or written:
  create the row with `tenant_id=other_tenant`, then try to reach it as `tenant`.
- The in-process `client` buffers streaming responses, so an SSE route never returns through it.
  Test the stream with `demarly.events.sse_events(...)` (the frames behind `sse_response`) or a real
  uvicorn server; `tests/test_events.py` shows both.

## 4. Choices made where SPEC is silent

- **Link status** is `pending` → `active` (first verified call) → `disabled` / `revoked`. Tokens of a
  disabled or revoked link are refused.
- **Token scopes.** `link_tokens.scopes` NULL means "every scope the link holds". Effective scopes are
  always the intersection with the link's scopes, so narrowing a link narrows its tokens at once.
  `mint_token(ttl_days=None)` mints a token without expiry.
- **`oauth_clients.tenant_id` is nullable.** Dynamic client registration happens before any tenant
  is known. `oauth_grants` (one row per authorization: code, access and refresh token hashes) is
  tenant- and link-scoped.
- **Deleting an agent or link keeps handoff history**: `handoffs.agent_id` / `link_id` become NULL
  (`ON DELETE SET NULL`). Deleting a tenant removes everything.
- **Agent names are unique per tenant** (case-insensitive) and at most one agent per tenant has
  `is_orchestrator`.
- **Open vocabularies.** No CHECK on `approvals.status`, `link_grants.mode`, `kb_*.status`,
  `handoff_events.kind`, `messages.author_type`: the owning feature defines them.
- **`kb_records.tsv`** is a generated column (heading weight A, text weight B, `english`) with a GIN
  index. `embedding` is `vector` without a dimension; add an HNSW index for the dimension you use,
  e.g. `USING hnsw ((embedding::vector(1536)) vector_cosine_ops)`.
- **`activity_log.entity_id` is text** (uuid, public id or tool name). `seq` is global, not per tenant.
- **Event delivery is at-most-once** with a `resync` signal; exactness comes from `seq` + `replay`.
  Payloads over about 7 KB go through the `event_outbox` table (swept hourly).
- **Recurring tasks** run in one process per interval, at roughly `every` seconds (a tick can be up
  to 20% early). They are not rows in `jobs`; state is in the system table `recurring_tasks`.
- **System tables without `tenant_id`:** `schema_migrations`, `recurring_tasks`, `users`.
- **`safe_client`** allows loopback only when `ALLOW_LOCAL_AGENT_URLS=true`, and plain `http` only for
  loopback. Private ranges (10/8, 192.168/16, 172.16/12), link-local, CGNAT (Tailscale's 100.64/10)
  and other reserved ranges are refused even with the flag. An agent on another machine needs a
  public HTTPS URL or a tunnel.
- **CORS** allows loopback HTTP origins in local auth mode. `WEB_ORIGINS` adds allowed web origins.
  `MCP_ORIGINS` adds allowed MCP link origins. Public OAuth discovery, registration, token and
  revocation routes allow any origin without credentials.
- **Not built:** billing tables.

## 5. Gotchas (most of these cost time once already)

- **Use `uv run`.** Running bare `python` or `pytest` may pick another interpreter and none of the
  dependencies.
- **Do not run anything with `api/demarly` as the working directory.** `demarly/secrets.py` would
  shadow the standard library's `secrets`. From `api/`, `import secrets` is the standard library.
- **Do not run `uv add` from two processes at once.** Two writers to `uv.lock` corrupt it. Add a
  package only when you need it and mention it in your pull request.
- **`from __future__ import annotations` and FastAPI.** Types in a route signature must be importable
  at module level. A route defined inside a function with a locally imported `Request` or model turns
  the parameter into a query field and answers 422.
- **Leaving `async for` over an async generator early** does not close it until garbage collection.
  Use `subscription()` (a context manager) or wrap the generator in `contextlib.aclosing(...)`.
- **`localhost` resolves to `::1` first on Windows** while uvicorn binds `127.0.0.1`. Use `127.0.0.1`
  in URLs you type. `safe_client` tries IPv4 first for this reason.
- **TRUNCATE per test is slow on Docker Desktop**: thirty tables with their indexes get new files
  every test and the next checkpoint stalls for tens of seconds. The fixture deletes rows instead
  (cascade from `tenants`) and falls back to TRUNCATE only when a foreign key blocks the delete. Keep
  `ON DELETE CASCADE` on `tenant_id` so your tables stay on the fast path.
- **Line endings.** Migration checksums normalise CRLF, so a Windows checkout does not look "edited".
- **Paths with spaces.** If your checkout path contains spaces, quote paths in shell commands.
- **A server left running holds its port and database connections.** Stop every server you start
  (snippet in section 1). Ctrl+C in the foreground shuts down cleanly even with event streams open.
- **`uv run` prints "Building demarly"** after `pyproject.toml` changes. That is the editable install
  being refreshed, not an error.
- **The whole `api/` tree is linted with one ruff config** (`pyproject.toml`). CI runs
  `uv run ruff check` over all of it; pass paths locally to focus on your change.
