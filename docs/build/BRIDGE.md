# Demarly Bridge v1

Status: parked. The code and this contract remain for reference; the bridge is not part of the supported
setup. The VPS connector ([VPS-CONNECTOR.md](VPS-CONNECTOR.md)) reuses its enrollment and socket design.

The bridge makes an outbound connection from a machine running a local coding-agent CLI. Run
`demarly-bridge enroll --api http://localhost:8100 --code <code>`, then `demarly-bridge start`.
CLI logins stay in the harnesses' usual local credential stores. Use HTTPS/WSS outside loopback.

## Enrollment REST

| Method and path | Request | Response |
|---|---|---|
| `POST /api/bridge/links` | Owner session, `{label: string}` (1–200 characters) | 201, `{link: BridgeLink, code: string, code_expires_at: Time}` |
| `GET /api/bridge/links` | Owner session | 200, `{links: BridgeLink[]}` |
| `DELETE /api/bridge/links/{link_id}` | Owner session, link UUID | 204, revokes both pending codes and enrolled credentials. Tenant mismatch or unknown link returns 404. |
| `POST /api/bridge/enroll` | No owner session, `{code: string}` | 200, `{link_public_id: string, credential: string, websocket_path: string}`. Unknown, expired, spent or revoked codes return 401. |

`BridgeLink = {id: UUID, public_id: string, label: string, status: "pending" | "active" |
"disabled" | "revoked", enrolled_at: Time | null, last_seen_at: Time | null, online: boolean,
harnesses: {kind: "claude" | "codex", version: string, agent_id: UUID}[]}`. Time is ISO 8601.
`online` means a recent authenticated bridge hello or heartbeat, with a 45-second freshness window.
Display the code once alongside the command. It expires after 10 minutes and the exchange consumes it
atomically. Create another link if the code is lost or expires. The long-lived bridge credential is
shown only to the CLI, which saves it to the current user's config directory. Both secrets are hashed
at rest on the API. The credential authenticates the socket. A separate per-run MCP token is issued
for the link's knowledge and connector scopes and uses the normal resource grants and write policy.
The existing link and agent surfaces can manage grants and show the agents. A detected Claude Code
harness uses product `claude_code`, Codex uses `codex`. Reconnecting updates the same agent records.

## Socket

Connect to `GET /api/bridge/ws/{link_public_id}` with a WebSocket upgrade, subprotocol
`demarly.bridge.v1` and `Authorization: Bearer <credential>`. An unauthorized upgrade returns HTTP
403. Every JSON frame carries `{schema: "demarly.bridge.v1", type: string, ...}`. JSON frames are
limited to 256 KiB. A connection replaced by a newer socket, a revoked credential, or a stale
heartbeat closes. A bridge process uses the same random UUID on every reconnect and gets a new
UUID on restart.

| Direction | Type | Additional fields |
|---|---|---|
| Bridge → API | `hello` | `instance_id: UUID, harnesses: {kind, version}[], concurrency: integer` (1–8) |
| API → bridge | `welcome` | `heartbeat_seconds: 10, lease_seconds: 90` |
| Bridge → API | `heartbeat` | `runs: UUID[]` (locally active runs) |
| API → bridge | `heartbeat` | No additional fields |
| API → bridge | `job` | `run_id: UUID, idempotency_key: string, harness: "claude" \| "codex", job: {input, instructions, session_id?}, mcp: {path, token}` |
| Bridge → API | `event` | `run_id, seq: integer, event: string, data: object` |
| API → bridge | `ack` | `run_id, seq` (highest committed sequence) |
| API → bridge | `stop` | `run_id` |
| API → bridge | `discard` | `run_id` (run closed or unavailable on this socket) |
| API → bridge | `clarify` | `run_id, request_id, answer` |

The job body and idempotency key match [runs_http](ADAPTER-runs-http.md). The bridge v1 starts each
handoff in a fresh directory and session. The Demarly MCP path is relative to the configured API origin.
The bridge writes a temporary Claude MCP config or passes Codex MCP config overrides with
`-c` and a per-process bearer-token environment variable. Codex exec has no MCP config-file flag.
The bridge removes its temporary files after the run and never logs the MCP config or token.

Events start at sequence 1. The API commits each sequence with its state change or transcript append,
acknowledges replays, and rejects gaps. Event names and data follow runs_http. `run.started` marks
working, `message.delta` carries `{delta}`, `tool.started` carries `{tool_name, tool_call_id}`,
and `tool.completed` or `tool.failed` carries `{tool_call_id, result?}`. Terminal events
`run.completed`, `run.failed` and `run.cancelled` carry the applicable `{output?, error?, usage?,
cost_usd?, session_id?}` fields. Missing usage or cost stays unknown.

## Delivery, lease and stop

The dispatcher puts work into `sent`. The API atomically accepts and assigns it before sending a
job frame. Only one process owns a run. An uncertain delivery after acceptance expires without
reissuing the job. A fresh bridge process cannot take over that run. Progress and heartbeats from
the owning process renew a 90-second work lease for the runs reported as active, with a 24-hour
limit from acceptance. An expired lease cannot be revived. The bridge
stops local processes if it loses authenticated contact for 75 seconds.

The bridge reconnects with backoff and replays unacknowledged events in order from its in-memory
outbox. The API keeps committed sequence numbers and pending stop and clarify commands across
reconnects. The outbox survives a socket drop within the same process. After a process restart, any
unfinished run held by its prior instance expires. No CLI is restarted automatically for that run.

The existing `POST /api/handoffs/{id}/cancel` moves active work to `stop_requested`. The API sends
`stop` to its owning process until the bridge confirms with `run.cancelled` after ending the local
process tree or removing a pending clarification. If completion or failure wins the race, the API
keeps the late report in the event log, records usage, revokes the run token and frees the slot.
The handoff retains the reason cancellation was unconfirmed through its usual 10-minute stop timeout.
A repeated terminal event receives the same acknowledgement. Later events cannot change the outcome.

## Clarification

Headless CLIs can ask a question by ending a turn with just `DEMARLY_CLARIFY: <question>` and a
resumable session ID. The bridge translates this to `clarify.requested` with
`{request_id, question}` and releases the child process while retaining the run slot. Demarly
records the question and enters `needs_input`. A Desk reply or the existing
`POST /api/handoffs/{id}/answer` with `{text}` restores `working`. The API sends the answer,
wrapped as untrusted text, with the original request ID. The bridge deduplicates replies and resumes
the same CLI session in the same directory. Connector approvals use the existing MCP approval
flow. Interactive CLI permission prompts are outside this protocol.
