# Connect API

The browser uses the owner session for all `/api` requests. Identifiers in owner routes are UUIDs. The agent uses the credential on the attempt's MCP URL. It does not supply a tenant, link or attempt ID to register.

| HTTP | Request and response |
|---|---|
| `POST /api/connect-attempts` | `{product, reconnect_agent_id?, release?}` → `201 ConnectAttempt`. Start with a dedicated link and 30 minutes to register. VPS release metadata is optional. |
| `GET /api/connect-attempts` | `200 ConnectAttempt[]`, newest first. Includes `waiting`, `authorized`, `checking_tools` and `testing_wake`. |
| `GET /api/connect-attempts/{id}` | `200 ConnectAttempt`. Use this for status, including after a terminal transition. |
| `GET /api/agents/{id}/automatic-checking` | `200 ConnectAttempt` for a registered Grok Bot on its current usable link. The setup message targets the same card and link. Returns `404` if no such binding exists in the owner's workspace. |
| `POST /api/connect-attempts/{id}/cancel` | `200 ConnectAttempt`. Until registration, cancel closes the slot, revokes its link and records `failed` with `cancelled`. During a vendor delivery test, cancel keeps the registered card and link. The attempt returns to the available fallback or records `failed` if no fallback is available. Repeating cancel on a terminal attempt returns its current state. |
| `POST /api/connect-attempts/{id}/wake` | `{url, key}` → `200 ConnectAttempt`. Optional manual Grok test under **Advanced**. Save the encrypted routine credentials and send one verification request. |
| `POST /api/connect-attempts/{id}/delivery` | `{mode, interval_seconds?}` → `200 ConnectAttempt`. Choose `checks_when_asked`, observe `checks_on_schedule`, or test `wakes_via_browser`. The interval is required for schedule observation. |

Tile slugs match `AgentLogo`. Cloud clients (`openai_dot`, `claude_duet`, `grok_bot`, `muse`) and
terminal clients (`claude_code`, `codex`, `hermes_cli`) use OAuth. Terminal clients use a mailbox,
report `where: terminal` and check when asked. They need a successful `demarly_register` after sign-in.
VPS clients (`hermes`, `openclaw`, `custom`) require the paired MCP token. In particular, `hermes`
keeps its existing device pairing and delivery test. The API also accepts the other agent product
slugs. `grok` maps to `grok_bot` and `bridge` maps to `custom`.

`ConnectAttempt` fields

| Field | Type and meaning |
|---|---|
| `id`, `link_id` | UUIDs |
| `link_public_id`, `mcp_url` | `lnk_…` and its per-link Streamable HTTP resource |
| `product`, `auth_mode` | Canonical product slug and `oauth` or `token` |
| `terminal_commands` | Credential-free `add`, `login` (remote sign-in) and `remove` commands for this terminal link. When null, display the URL and setup steps for manual setup. |
| `setup_steps`, `setup_message` | Server-generated owner instructions and agent chat message. Copy it verbatim. In an owner REST response for an unredeemed VPS attempt, it contains a ten-minute one-time pairing code for the private VPS chat. Fetch via REST to copy it. SSE omits the code. |
| `phase` | `waiting`, `authorized`, `checking_tools`, `testing_wake`, `connected`, `failed` or `expired` |
| `phase_timestamps` | Object keyed by phases reached, each with its latest ISO 8601 time. Earlier phase entries are retained. |
| `created_at`, `updated_at`, `expires_at` | ISO 8601 times. `expires_at` is the original registration deadline. |
| `registered_at` | ISO 8601 time or null. The slot was consumed and the card was bound at this time. |
| `agent_id`, `agent_public_id` | UUID and `agt_…` after registration, otherwise null. Use `agent_id` for View agent. |
| `reconnect_agent_id` | Requested mailbox card UUID or null. |
| `delivery_mode`, `delivery_verified_at` | `unverified`, `wakes_on_handoff`, `checks_on_schedule`, `checks_when_asked` or `wakes_via_browser`, and ISO 8601 time or null. |
| `delivery_label` | Display label. Grok's 600-second schedule uses “Checks every 10 minutes”. Pair it with `delivery_verified_at` so a reported schedule can show that it is waiting for the first check. Browser delivery uses “Wakes via Demarly's browser”. |
| `delivery_check_id`, `delivery_check_expires_at` | UUID and ISO 8601 deadline during `testing_wake`, otherwise null. |
| `subscription_expires_at`, `pairing_expires_at` | ISO 8601 deadlines for the tracked Dot subscription and unredeemed VPS code, where available. |
| `schedule_id`, `schedule_interval_seconds`, `schedule_check_in_at` | UUID, interval in seconds and timestamp of the most recent counted recurring inbox call. Null when no value is available. |
| `error_code` | Null during normal progress. `consent_rejected` reports declined OAuth consent while the attempt is `waiting`. Other codes include `cancelled`, `attempt_expired`, `link_inactive`, `agent_changed`, `delivery_check_expired`, and delivery check failures. Show the delivery error alongside the active fallback when a registered attempt is `connected`. |

`waiting` means the owner has a link to configure. A successful OAuth exchange, observed bearer use on a cloud link, or VPS redemption advances it to `authorized`. Authorization refreshes on status reads and the background sweep. Discovery, authentication and unrelated calls cannot advance it to `checking_tools` or create a card. `checking_tools` is recorded when `demarly_register` runs and commits with the registration result. Registered mailbox vendors start at `connected` with `checks_when_asked`. Hermes starts its driver test on registration and reports `unverified` until that test passes. A failed or expired registration can be replaced with a fresh attempt.

Declining OAuth consent records `consent_rejected` without changing the attempt's `waiting` phase or its original deadline. Start a fresh OAuth authorization from the agent's app using the same unexpired MCP link. Successful authorization clears the error as the attempt advances to `authorized`.

Use `reconnect_agent_id` to issue a fresh link for an existing mailbox or Hermes VPS card of the selected product. The card is rebound on registration. Its IDs, name, position and work history are preserved. The previous link keeps its own credentials and grants and loses access to the rebound card. Mailbox access on the new link defaults to `handoffs:work`, `kb:read` and `connectors:read`. The Hermes VPS MCP token gets `kb:read` and `connectors:read` (its handoffs travel over the VPS socket). Read access covers all workspace knowledge and active apps through the existing grant model; connector writes need an extra scope and always wait for owner approval. Cross-tenant IDs return `404`. An incompatible card returns `409 agent_incompatible`. A second pending reconnect for the same card returns `409 reconnect_in_progress`.

The Agents response sets `can_set_up_automatic_checking` for on-demand Grok bots that still have a registered connection with handoff access. Offer `GET /agents/{id}/automatic-checking` only when this flag is true. Older mailboxes can check for work without supporting schedule setup.

## MCP registration

Call `demarly_register` with `{display_name?: string}`. A mailbox link needs `handoffs:work`. The paired Hermes installer token can register without resource scopes. Success returns `{agent_public_id, product}`. `agent_public_id` is the value to use in `handoff_inbox` and the Dot event `agent` filter. Display names are self-reported, trimmed and limited to 120 characters. A blank name uses the product or VPS link label. Case-insensitive collisions get ` (2)`, ` (3)` and so on. The owner can rename the resulting card.

Repeating registration on the same bound link returns the same ID, including concurrent calls. A link without a slot returns `registration_unavailable`. A cancelled, expired or changed binding returns `registration_closed` if the request still authenticates. Revoked links fail transport authentication. Registration alone proves a tool call. A mailbox agent's operational readiness follows the existing inbox check-in behavior.

## Vendor delivery checks

- **OpenAI Dot.** Register using the OAuth grant the Dot will use for MCP Events, then subscribe to `demarly.dot.mailbox_updated` with the returned agent ID as the filter. Once the signed challenge passes, Demarly sends that subscription a signed event for a harmless test handoff. The Dot reads the ID from the event, calls `handoff_read` and `handoff_accept`, then returns the requested test value in `handoff_finish`. The test item is available by event reference. The normal inbox continues to list regular handoffs. Demarly needs both callback receipt and the completed handoff. An expired or removed subscription, expired or revoked grant, or grant for another client cannot prove delivery. Renew before `subscription_expires_at`. Loss of a proven subscription restores the available pull mode.
- **Grok Bot schedule.** After saving the routine, call `demarly_confirm_schedule({agent: agent_public_id, interval_seconds: 600})` on the existing registered link. Demarly records `checks_on_schedule` with a null `delivery_verified_at` and returns `{schedule_id, interval_seconds}`. Repeating setup can recover the same ID and never counts as a check-in. Use `handoff_inbox({agent: agent_public_id, schedule_check_id: schedule_id})` on scheduled runs to receive new work and pending follow-ups. The first successful tagged inbox call records verification. The ID associates the call with the claimed routine. Demarly observes the call rather than inspecting Grok's scheduler. An untagged call proves no schedule. Calls earlier than eight minutes after a counted check leave its timestamp in place. After 25 minutes without a check, or 25 minutes from the claim if none arrives, Demarly shows `checks_when_asked`. A fresh tagged call restores the schedule.
- **Grok Bot instant wake.** Call `demarly_report_grok_wake({schedule_id, webhook: {url, key}})` once on that same link. Use `webhook: null` if either credential is inaccessible. That reports `unavailable` and leaves the schedule in place. The credential report stores both values encrypted and sends a verify POST with the public link and agent IDs and a one-use `correlation` UUID. Within five minutes the triggered routine must return it through `demarly_confirm_wake({correlation})` on the same link. Only then does Demarly enable operational inbox wakes. HTTP admission leaves the test pending, and a wrong, consumed or late correlation returns `wake_confirmation_unavailable`. A replayed report or one for a different schedule returns `wake_report_unavailable`. The schedule continues during the wake test and after any failed proof. A valid schedule is also retained when instant wake succeeds. Attempt responses, events and MCP audit entries omit the credentials and correlation.
- **Hermes and other VPS harnesses.** The owner REST attempt includes the one-time code inside the setup message. Optional `release` is `{version, amd64_sha256, arm64_sha256}` and uses the public HTTPS origin for the pinned download. Without release metadata the message assumes a verified installer is already available. Redeem at `/api/vps/redeem`, then call `demarly_register` with the paired MCP token. Hermes must start a correlated Runs test and return the requested value in a settled completion. OpenClaw and Other VPS agent use the generic mailbox receiver. Both an acknowledged nudge and completed test handoff are required to advertise wake. Mailbox attempts fall back to inbox checks. Hermes remains unverified if its driver test fails. To reissue a pairing code, use `POST /api/vps/links/{link_id}/repair` and fetch the attempt again.
- **Owner-configured schedule and manual inbox.** Duet, Muse and the other mailbox products default to manual checks. To verify a recurring check configured by the owner, select `checks_on_schedule` with `interval_seconds` from 300 to 604800. Configure the vendor's scheduled turn to call `handoff_inbox({agent: agent_public_id, schedule_check_id: schedule_id, include_active: true})` before processing the inbox. Two server-timed calls with that ID must be separated by the requested interval within the greater of one minute or 20%. Early calls are ignored and a late call starts a new observation window. An ordinary inbox call carries no schedule ID. After 2.5 intervals without a counted check, the displayed mode returns to `checks_when_asked`. The schedule can subsequently requalify. To remove it, select `checks_when_asked`.
- **Demarly browser.** For a mailbox agent with a configured doorbell target and saved sign-in, select `wakes_via_browser` after preparing the browser session. Demarly must submit the browser nudge and the agent must accept and finish the correlated test handoff through MCP. A missing session returns `409 doorbell_unavailable`. Changing, revoking or losing the proven session restores the pull fallback. Available targets are configured by the doorbell provider. The mode identifies Demarly's browser transport.

## Delivery proof integration

Import `demarly.features.agents.connect_service`. A trusted integration calls `begin_delivery_check(tenant_id, attempt_id, *, link_id, agent_id) -> ConnectAttempt`. Persist the returned `delivery_check_id` with the integration's own correlation or test-handoff ID. The check is valid for five minutes. Starting a check while the same one is active returns its existing ID. Checks run after registration and can be retried after failure.

After the integration verifies its proof, call `finish_delivery_check(tenant_id, attempt_id, *, link_id, agent_id, check_id, mode=None, error_code=None) -> bool`. Supply exactly one of a verified `mode` or a stable snake_case `error_code`. The helper accepts only the current unexpired check for the same bound agent and link. It returns `False` for unmatched, expired or consumed checks. A verified result returns the attempt to `connected`. Checks using these generic helpers retain their existing failure behavior. The vendor paths above record and reconcile their own proof and fallback through the same attempt.

## Tenant events and legacy verification

Subscribe to `GET /api/events`. Event `connect_attempt` has `{attempt: ConnectAttempt}` on creation and on persisted state changes. Existing `agent` and `link` events continue to carry `{agent}` and `{link}` for card or link changes. Events are tenant-scoped. Fetch attempt status on load, reconnect or resync because live attempt events are transient.

Legacy manual links still support `demarly_whoami` and `POST /api/links/{id}/verify`. The link view adds `last_check_in_at`, derived from successful `demarly_whoami` calls. Compare it with `started_at` from the verify response. `last_seen_at` remains credential traffic telemetry. `wake: "sent"` indicates webhook delivery only. A `demarly_whoami` result verifies that the client could call a tool, while delivery proof is recorded separately on connect attempts.
