# OAuth 2.1 for the MCP endpoint

claude.ai custom connectors, ChatGPT, Dots, Duet and the MCP Inspector cannot use a pasted bearer
token. Instead, they learn about an authorization server from the MCP endpoint's 401 response,
register themselves, and run an authorization-code flow with PKCE. This package is that
authorization server, plus the resource-server check on `/mcp/l/{link}`. Existing `dml_…` bearer
tokens keep working unchanged.

Code: `api/demarly/mcp/oauth/` (`routes.py` endpoints, `service.py` requests, codes, tokens and the
resolver, `clients.py` registration and client auth, `common.py` URLs, hashing and PKCE, `http.py`
rate limit, form parsing and CORS). Consent page: `web/src/app/oauth/authorize/page.tsx` +
`web/src/features/oauth/`. Migration: `db/migrations/0600_oauth.sql`.

## 1. Flow

```
MCP client                      Demarly API (issuer = PUBLIC_API_URL)            Browser / web app
----------                      -------------------------------------            -----------------
POST /mcp/l/lnk_x  ───────────▶ 401 WWW-Authenticate: Bearer realm="demarly",
                                    resource_metadata=".../.well-known/oauth-protected-resource/mcp/l/lnk_x"
GET  that URL      ───────────▶ {resource: ".../mcp/l/lnk_x", authorization_servers: [issuer], scopes_supported}
GET  /.well-known/oauth-authorization-server ─▶ RFC 8414 metadata
POST /oauth/register ─────────▶ 201 {client_id: "dmc_…", (client_secret if confidential)}
open /oauth/authorize?response_type=code&client_id&redirect_uri&state
         &code_challenge&code_challenge_method=S256&resource=.../mcp/l/lnk_x&scope=…
                                validate, store as oauth_requests row ──302──▶ PUBLIC_WEB_URL/oauth/authorize?request=oar_…
                                GET  /api/oauth/requests/oar_…  ◀───────────── consent page (signed-in user)
                                POST /api/oauth/requests/oar_…/decision {approve, scopes?}
                                ──▶ {redirect_url: redirect_uri?code=dmoc_…&state&iss}  ─▶ browser goes back to the client
POST /oauth/token grant_type=authorization_code&code&redirect_uri&client_id&code_verifier[&resource]
                  ────────────▶ {access_token: dmoa_…, token_type: Bearer, expires_in: 3600, refresh_token: dmor_…, scope}
POST /mcp/l/lnk_x  Authorization: Bearer dmoa_…  ─▶ 200 (tools for grant scopes ∩ link scopes)
POST /oauth/token grant_type=refresh_token ─▶ new pair; old refresh token retired
POST /oauth/revoke token=… ──▶ 200; the grant is revoked
```

## 2. Endpoints

| Method and path | What |
|---|---|
| `GET /.well-known/oauth-protected-resource/mcp/l/{link}` | RFC 9728 metadata for one link (also served at `/mcp/l/{link}/.well-known/oauth-protected-resource`). The same document for any well-formed link id, so it never reveals whether a link exists. `scopes_supported` is the full vocabulary; authorize narrows it to the link's scopes. The root `/.well-known/oauth-protected-resource`, which the SDK tries last, is 404. |
| `GET /.well-known/oauth-authorization-server` | RFC 8414 (path-suffixed form when `PUBLIC_API_URL` has a path). `code` only, `authorization_code` + `refresh_token`, `S256` only, auth methods `none`, `client_secret_post`, `client_secret_basic`, `client_id_metadata_document_supported: true`, `authorization_response_iss_parameter_supported: true`. |
| `POST /oauth/register` | RFC 7591. JSON at most 16 KiB, at most 10 redirect URIs. Redirect URIs: `https`, `http` only for loopback (`localhost`, `127.x`, `[::1]`), or an RFC 8252 private-use scheme (`cursor://…`). Never a fragment, credentials or `javascript:`/`data:`/`file:`. `token_endpoint_auth_method` `none` (default, public client), or `client_secret_post`/`client_secret_basic` (a `dmcs_…` secret is returned once and stored as SHA-256). Rate limit: 30 per hour per IP (`OAUTH_REGISTER_PER_HOUR`). Errors: `invalid_redirect_uri`, `invalid_client_metadata`. |
| `GET /oauth/authorize` | Problems that must not be sent back to the client (missing or unknown `client_id`, a `redirect_uri` that is missing or does not match a registered callback) go to `PUBLIC_WEB_URL/oauth/authorize?error=<code>`, so the endpoint is never an open redirect. Anything else goes back to the client as `error` + `state` + `iss`: `unsupported_response_type`, `invalid_request` (no PKCE, method not `S256`, malformed challenge, a repeated parameter), `invalid_target` (`resource` missing or not the MCP URL of an existing pending/active link), `invalid_scope`. Unknown scopes (`openid`, `offline_access`) are ignored. If no scope is asked for, the link's scopes are used. Success: the request is stored server side (`oauth_requests`, 10 minutes, single use) and the browser goes to the consent page with only `?request=oar_…`. 120 per hour per IP. |
| `POST /oauth/token` | Form-encoded, each parameter once. `authorization_code`: the code is single use and lives 90 s. It is bound to the client, the redirect URI, the PKCE verifier and the resource. Presenting it again revokes the grant. `refresh_token`: rotates both tokens. Presenting a retired refresh token revokes the whole grant. `scope` may not widen the grant. The access token lasts 1 hour, the refresh token 30 days from each rotation. Responses carry `Cache-Control: no-store`. Errors follow RFC 6749 §5.2: `invalid_grant`, `invalid_client` (401, plus `WWW-Authenticate: Basic` when Basic was used), `invalid_target`, `invalid_scope`, `unsupported_grant_type`, `unauthorized_client`, `invalid_request`. |
| `POST /oauth/revoke` | RFC 7009. Revokes the whole grant behind an access token, refresh token or retired refresh token of the calling client. The answer is always 200, also for unknown tokens and tokens of other clients, which are left alone. |

CORS: discovery, register, token and revoke answer every origin with `Access-Control-Allow-Origin: *`
and handle their own preflights, without credentials (`PublicCorsMiddleware`, installed by `setup(app)`).
That lets browser-based clients such as the Inspector call them. Configure `MCP_ORIGINS` for
those clients on the link's MCP endpoint. The consent API uses `WEB_ORIGINS`.

## 3. Resource server

`setup(app)` registers `service.resolve_access_token` with `identity.register_link_resolver` and
adds `resource_metadata` to every 401 through `identity.register_challenge_params`. The parameter is
built from `PUBLIC_API_URL` only. An access token (`dmoa_…`) is accepted only when all of these hold:

- the grant is active and the token is unexpired;
- the grant's resource (its audience) is this link's MCP URL, and the URL's link id is the path's link id;
- the link is `pending` or `active` (disabled or revoked links refuse it, and refuse refresh).

Effective scopes are the grant's scopes intersected with the link's current scopes. Every accepted
request bumps the grant's `last_used_at` and calls `links.touch_link`, so `pending → active` and
"Verify connection" behave exactly as with bearer tokens. `LinkContext.token_id` is `None` for OAuth.

## 4. Web API (principal-authenticated, under `/api/oauth`)

| Method and path | Body / result |
|---|---|
| `GET /requests/{oar_id}` | `{id, client: {client_id, name, uri, host, verified_by_url}, redirect_host, redirect_uri, link: {id, label, kind, status, mcp_url, agents: [{public_id, name, title}]}, scopes, expires_at}`. Unknown id or another tenant's: 404 `request_not_found`. Expired or already answered: 410 `request_expired`. Link no longer active: 410 `link_inactive`. |
| `POST /requests/{oar_id}/decision` | `{approve: bool, scopes?: string[]}` → `{approved, redirect_url}`. `scopes` may only narrow what was requested (400 otherwise). Single use. |
| `GET /links/{link_uuid}/grants?include_revoked=false` | `[{id, link_id, client, scopes, status, created_at, last_used_at, revoked_at, revoked_reason}]`. Codes that were never exchanged are not listed. |
| `DELETE /grants/{grant_uuid}` | Revokes and returns the grant (`revoked_reason: "user"`). |

The consent page (`/oauth/authorize`, outside the app shell) shows the client, the link (label,
kind, id, the agents behind it) and where the browser returns to. Each requested scope is explained in
plain language, with a checkbox to narrow it. A notice states that this grants the outside account
access through this link and that access is per account. Allow is the one primary action, Deny is
secondary. Expired, answered, unknown and malformed requests get a calm explanation. The redirect
URL is checked again in the browser (`safeRedirect`) before navigating.

Activity rows: `oauth.grant_created` (user), `oauth.grant_revoked` (`details.reason`: `user`,
`client`, `code_reuse`, `refresh_reuse`), `oauth.consent_denied`. No code, token or secret is ever
written to logs, activity rows or the database (only SHA-256 hashes, compared with `hmac.compare_digest`).

Tenant isolation: the tenant and link come from the link named by `resource` at authorize time and
are copied onto the request and the grant rows (composite foreign keys). The consent API filters by
the principal's tenant, so another tenant's request id is 404. A token is only valid on its own link.

## 5. Client ID metadata documents

A `client_id` that is an https URL with a path is fetched at the authorization endpoint through
`demarly.net.safe_client(allow_local=False)` (https only, public addresses only, no redirects,
5 s, 10 KiB). The document must name itself as `client_id`, pass the same redirect URI rules and use
`token_endpoint_auth_method: none`. It is cached in `oauth_clients` for 24 hours. The consent page
shows the document's host. Turn this off with `OAUTH_CIMD_ENABLED=false`.

## 6. Configuration

| Variable | Default | |
|---|---|---|
| `PUBLIC_API_URL` | `http://localhost:8100` | The issuer and the base of every MCP URL. Must be exactly the URL clients use: the SDK refuses metadata whose `resource` host differs from the URL it connected to (`127.0.0.1` ≠ `localhost`). |
| `PUBLIC_WEB_URL` | `http://localhost:3100` | Where `/oauth/authorize` sends the browser for consent. |
| `MCP_ORIGINS` | empty | Comma-separated browser client origins for `/mcp/l/{link}`. Local auth also allows loopback HTTP origins. |
| `OAUTH_ACCESS_TTL_SECONDS` | 3600 | |
| `OAUTH_REFRESH_TTL_DAYS` | 30 | Sliding: renewed at each rotation. |
| `OAUTH_CODE_TTL_SECONDS` | 90 | |
| `OAUTH_REQUEST_TTL_SECONDS` | 600 | Time to answer the consent page. |
| `OAUTH_REGISTER_PER_HOUR`, `OAUTH_AUTHORIZE_PER_HOUR` | 30, 120 | Per client IP, per process. |
| `OAUTH_CIMD_ENABLED` | true | |

A hosted deployment must set `PUBLIC_API_URL` and `PUBLIC_WEB_URL` to their public **https**
origins, serve both over TLS (claude.ai and ChatGPT refuse plain http), and put per-IP limits in
the reverse proxy (the built-in limits are per process). The proxy must not trust a client-supplied
`X-Forwarded-For` for the rate limit unless uvicorn's `--forwarded-allow-ips` is set. In `AUTH_MODE=jwt`
the consent page has to send the user's session to `/api/oauth/requests/…`, the same as every other
web request.

## 7. Tested, and how to try it

`DEMARLY_FEATURES=mcp,oauth uv run pytest tests/oauth` runs 63 tests against a real uvicorn server.

- `test_oauth_sdk_flow.py` drives the **`mcp` SDK 2.3.0's own `OAuthClientProvider`** (protocol
  `auto` mode: it tries 2026-07-28 and falls back to the handshake era). It covers discovery from the
  401, PRM, ASM, dynamic registration, authorize, the consent API, the code exchange, `tools/list` and
  `demarly_whoami`, refresh rotation (forced expiry), revocation and denied consent.
- `test_oauth_endpoints.py` and `test_oauth_tokens.py` use a faithful hand-written client for the
  rest of discovery, CORS, registration rules and limits, and confidential clients (Basic and post).
  They also cover authorize errors (including no open redirect), CIMD, wrong PKCE verifier, code
  reuse, redirect URI and resource mismatch, a code stolen by another client, expired codes,
  access and refresh tokens (controlled clock), refresh reuse, disabled links and tokens used on
  another link. The scope intersection, bearer tokens still working, consent rules, another
  tenant's request, management isolation, no secrets in activity rows and the sweep are covered too.
- Web: `npm test` covers `src/features/oauth/copy.test.ts` (scope explanations, messages, `safeRedirect`).
- By hand: API on 8134, web on 3122, a script playing the client with a real loopback callback, and
  the consent page clicked in a browser. Allow led to the code, then tokens, `tools/list`, whoami,
  refresh and revoke.

**MCP Inspector** (`npx @modelcontextprotocol/inspector`): start the API with
`PUBLIC_API_URL=http://localhost:8100` and the web app on 3100, choose Streamable HTTP, paste
`http://localhost:8100/mcp/l/<link>`, leave the auth fields empty and start its OAuth flow (the guided or quick OAuth flow under the
authentication settings; labels vary by Inspector version). Approve on the Demarly page, then list tools.

**claude.ai / ChatGPT**: need a public https `PUBLIC_API_URL` (for example a tunnel) and a public
`PUBLIC_WEB_URL`. They are not covered by the automated tests.

### Terminal callbacks

At authorization, public native clients may choose an available port on an HTTP callback registered for
`127.0.0.1`, `[::1]` or `localhost` ([RFC 8252 §7.3](https://www.rfc-editor.org/rfc/rfc8252.html#section-7.3)).
The host, path, query and encoding still have to match. Demarly records the requested URI with its
port and requires that exact value at the token exchange. Other redirects keep exact matching.

## 8. Known gaps

- `resource` is required at authorize: a client too old to send it (pre-2025-06-18 and ignoring PRM)
  cannot connect, because nothing else names the link.
- Any pending or active link accepts OAuth whatever its `auth_mode`. Restricting OAuth to
  `auth_mode='oauth'` links is a one-line check in `start_authorization` if the product wants it.
- A refresh's `scope` can only be validated, not used to narrow the new access token. Tokens always
  carry the grant's scopes.
- No token introspection endpoint, no `private_key_jwt`, no DPoP, no registration management
  (RFC 7592). The rate limits are in-memory per process. CIMD documents are not re-validated
  during their 24-hour cache.
