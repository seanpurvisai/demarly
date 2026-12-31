# Demarly VPS connector v1

The connector runs as the harness user on Linux. It holds an outbound WebSocket and invokes only
loopback harness controls. Outside local development, enrollment and MCP use HTTPS and the socket
uses WSS. No listener, public hostname, or TLS certificate is required on the VPS.

## Pairing and identity

New setup starts at `POST /api/connect-attempts`. The owner receives a private setup message with the pairing code.
The `/api/vps` owner routes remain available for legacy creation, listing, repair and revocation.

| Route | Purpose |
| --- | --- |
| POST /links | Create a link with `{label, harness, scopes?, release?}` and return its ID, one-time code and expiration. |
| GET /links | List tenant-owned links, harness, agent public ID and socket presence. |
| POST /links/{id}/repair | Issue a new code for the same link and harness. |
| DELETE /links/{id}/socket | Fence the current socket and invalidate outstanding codes. MCP remains usable. |
| DELETE /links/{id} | Retire the link, socket and all MCP credentials. |

When release metadata is present, the API also returns the rendered `setup_message` from the
versioned template. Metadata is `{version, amd64_sha256, arm64_sha256}`. A re-pair accepts the same
release object as its optional body. Deploy supplies the published release metadata and configures
the public HTTPS origin. These responses are marked `no-store`.

`POST /api/vps/redeem` takes `{code,harness}`. Codes expire in 10 minutes and are consumed atomically once.
Redemption matches a SHA-256 digest. The resumable owner setup message is encrypted and cleared on redemption.
A persistent bucket allows 12 redemption attempts
per peer per minute. The response contains the link public ID, distinct socket bearer and MCP token,
and their relative paths. Owners can revoke the MCP token independently through link token controls.
The MCP token inherits explicit workspace grants. Mailbox defaults to `handoffs:work`, `kb:read` and
`connectors:read`; Hermes to `kb:read` and `connectors:read`. Connector writes stay opt-in and approved. The socket credential
authorizes only its link's VPS socket. A successful re-pair rotates both credentials, fences prior
sockets and preserves the agent ID. Retired links require a new pairing.

Setup calls the shared `demarly_register` tool using the paired MCP token. Registration is idempotent
and queues the delivery test. A socket hello establishes transport presence. Hermes proves wake with a
settled test turn, and the mailbox driver proves wake with a nudge acknowledgement and completed MCP test.
Hermes uses the existing
`bridge` adapter slot so current agent and Desk schemas can route the handoff. Mailbox uses the
existing mailbox adapter. VPS devices, sessions and credentials are separate from the coding bridge.

## Socket and work

Upgrade `/api/vps/ws/{link_public_id}` with a socket bearer and subprotocol `demarly.vps.v1`.
All frames have that `schema`, a `type`, and a 256 KiB limit. The connector sends `hello` with
its process `instance_id`. The server returns `welcome` with agent public ID and heartbeat/lease
intervals. A `check_only` hello tests that exchange without claiming a socket. The authenticated
`GET /api/vps/status/{link_public_id}` reports socket presence and the registered agent ID.
The connector sends `heartbeat` with its active run IDs every 10 seconds. The server
responds with `heartbeat` and considers the device offline after 45 seconds. The socket claim and
credential digest are checked under a tenant-scoped row lock before handling any frame or job.

The connector drives Hermes at `http://127.0.0.1:8642`. It receives a `job` with `run_id`,
`idempotency_key` and immutable `job: {input}`.
One run is reserved transactionally per agent. Reservations are replayed to the same instance
until its first sequenced event. The connector requires authenticated Runs, status, SSE and stop.
Before submitting, it records the job in a private admission ledger. It sends an idempotency key
only when Hermes advertises support and retries admission only with durable Hermes deduplication.
If admission is uncertain, the connector reports the handoff as failed in Demarly and keeps the
record to prevent duplicate submission.
The connector emits `event` frames with run ID, sequence starting at one, event name and data.
Demarly commits the event's effects and sequence together, returns the highest committed `ack`,
and rejects gaps. The process reconnects with 1–8 second backoff and replays unacknowledged events.
On startup, the connector checks recorded runs against Hermes. When a replacement instance claims
the authenticated socket, Demarly redelivers an active handoff as a resume instruction with the
last committed sequence and known run ID. The connector checks the existing Hermes run and resumes
its event stream from the last committed Hermes cursor. It follows status and controls if the
prior connector did not record a cursor. Only acknowledged admissions are eligible for pruning.
A 90-second renewable lease has a 24-hour cap. The daemon attempts
a local stop after 75 seconds without authenticated contact and on revocation or orderly shutdown.
Expired or fenced runs cannot write new events.

Clarification and approval carry the original request ID and Hermes execution generation.
Demarly shows the question in Desk and replies over the socket as `control`. Approval requires
an explicit yes/once or no/deny. Other answers fail closed to deny. A stop targets the bound
Hermes run, after checking its admission/generation where available. Hermes stop uses an empty
POST body. Only a settled run confirms stop. A run that ends as `unknown`, `execution_unknown`,
`timed_out` or `interrupted` fails the handoff with `settled: false` and is never stopped or resubmitted.
The run input uses existing tagged handoff data and
the connector injects the versioned Hermes instructions.

Mailbox receives an IDs-only `nudge` and acknowledges its delivery revision after the configured
local receiver accepts it. The receiver can deduplicate using the correlation ID. Delivery never
accepts or completes a handoff. The agent claims and reports through MCP. OpenClaw is a stub pending
active Gateway selection, local hook provisioning and exact target verification.

## Artifact and installation

Go gives one CGO-free Linux executable per architecture with no runtime installation. A Node
single executable could reuse bridge client code but bundles a runtime and needs a packaging step
for dependencies. Python with uv needs a runtime and environment bootstrap. Go uses Gorilla
WebSocket and YAML v3 for the wire protocol and Hermes config. Release tooling builds Linux amd64
and arm64, embeds the repository's Hermes instructions, and emits SHA-256 checksums.
During deployment, sign `SHA256SUMS` with minisign in release CI, publish the manifest and its signature
alongside both binaries, and pin the verification key in the setup flow. Check the signature
before checking the selected binary's digest.

Setup detects the active Hermes home via `HERMES_HOME` or the default profile. It adds only
`mcp_servers.demarly` and any missing loopback API settings. The Hermes MCP entry invokes a
stdio proxy. Bearers live in mode-0600 state and stay out of harness YAML and command arguments.
The generic driver uses a documented local nudge receiver and the same stdio proxy.

Setup prefers a user systemd unit when the agent's user manager responds. Otherwise it starts a
detached supervisor as the agent user and writes its output to `daemon.log` in the state directory.
The supervisor holds a lifetime lock and records its process identity before starting the daemon.
When the user can edit a crontab, setup adds an `@reboot`
entry and a five-minute check to recover the supervisor. This requires a running host cron service.
Connector installations share a per-user cron lock and verify the current crontab before writing
their tagged entries. The crontab tool has no atomic compare-and-replace operation for edits from
outside the connector.
If the user crontab is unavailable, setup reports that reboot persistence is unavailable and the
supervisor still restarts the daemon while the host is up. A revoked enrollment stays fenced until
setup runs again. Repeat setup and re-pair keep the recorded service mode. `status` reports local
daemon state and checks the outbound connection. Uninstall stops the service and removes its
own cron entries or systemd unit and the admission ledger, then removes the Demarly MCP entry. It
leaves the Hermes Runs API settings (`API_SERVER_KEY`, listener and enabled flag) in place: the running
gateway may have loaded that key, and a later re-pair must present the same one.

Setup probes the authenticated Runs API. If it is already reachable, `/reload-mcp` in a Hermes chat
loads the MCP entry. If the listener still needs to start, the gateway must load its new settings
through a restart. For a user gateway, setup checks the result of the Hermes CLI restart and provides
profile-specific instructions if the restart is blocked. Use a separate same-user shell or job after
the current run ends. A user systemd service can run the restart helper outside the gateway's
service group. A manually launched gateway can use a detached session. For a system-managed
gateway, the VPS host operator needs to restart the service. Pairing can finish while the connector
waits for the Runs API. The fresh CLI MCP test verifies the on-disk entry.
[Hermes v0.23.6 gateway source](https://raw.githubusercontent.com/NousResearch/hermes-agent/v0.23.6/hermes_cli/gateway.py)
