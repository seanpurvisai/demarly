# `runs_http` adapter

Demarly hands work to an agent over the Hermes Runs API. The client is
`api/demarly/adapters/runs_http.py`, registered as `runs_http`. Its original follow loop
was adapted from Paperclip's Hermes client (`packages/adapters/hermes/src/gateway/server/execute.ts`,
MIT, © 2026 Nous Research). See `THIRD_PARTY_NOTICES.md`.

## Real Hermes conformance

Checked against Nous Research's v0.23.6 release and upstream commit
`7b4915df90d09bd3de89afbefd91ced3ba1ccc69`. The examples here describe the API gateway
running a server-side Hermes agent. [Release](https://github.com/NousResearch/hermes-agent/releases/tag/v0.23.6) · [API Server docs](https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server)

### Enable the listener

The Hermes gateway serves HTTP on `127.0.0.1:8642` by default. Put a strong
`API_SERVER_KEY` in the active profile's `.env` and run or restart the gateway. Startup
requires a usable key of at least 16 characters, including on loopback. The documented
`API_SERVER_ENABLED=true` works as a setup instruction across versions. In the checked
source, a usable key itself enables the platform unless YAML explicitly disables it.
`API_SERVER_HOST`, `API_SERVER_PORT`, `API_SERVER_CORS_ORIGINS` and
`API_SERVER_MODEL_NAME` override the corresponding YAML settings when the environment key
is configured. The YAML form is `gateway.api_server: {enabled, host, port, key, cors_origins,
model_name}` in `~/.hermes/config.yaml`. The gateway also accepts
`gateway.platforms.api_server` and top-level `platforms.api_server`. A named profile uses
its own home and credentials. [gateway/config_env.py](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/config_env.py#L93) · [gateway/config_loader.py](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/config_loader.py) · [gateway/platforms/api_server.py](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server.py#L3860)

### Routes and payloads

Except for the public `/health` and `/v1/health`, send `Authorization: Bearer <API_SERVER_KEY>`.
Hermes returns JSON errors with an `error` object containing `message`, `type`, `code` and,
for regular API errors, `param`. A rejected API key returns 401 with
`code: "gateway_auth_failed"`. Run ownership is scoped to the profile and credential.
[Authentication and capabilities source](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server.py#L1390) · [Runs handlers](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server_runs.py)

| Method and path | Request and response |
| --- | --- |
| `GET /health` or `/v1/health` | 200 with `{status: "ok", platform: "hermes-agent", version}`. |
| `GET /v1/capabilities` | 200 with `{object: "hermes.api_server.capabilities", platform, model, auth, runtime, features, endpoints}`. Check `features.run_submission`, `run_status`, `run_events_sse` and `run_stop`. Native approval is advertised by `run_approval_response` and `approval_events`, with an `endpoints.run_approval` route. |
| `POST /v1/runs` | Send `{"input":"Task","instructions":"Optional trusted instructions","session_id":"optional"}`. Also accepts message-array `input`, `conversation_history`, `previous_response_id` and request model options (`model`, `provider`, `model_options`). Returns 202 with `{"run_id":"run_…","status":"started","replayed":false}`. |
| `GET /v1/runs/{run_id}` | 200 with `{object:"hermes.run",run_id,status,session_id,model,…}`. A completed run adds `output`, `usage` and usually `runtime`. Legacy status has `created_at`, `updated_at` and may have `last_event`. Canonical status may add `admission_id`, `execution_generation` and `pending_controls`. If no session was supplied, the default session ID is the run ID. |
| `GET /v1/runs/{run_id}/events` | 200 SSE. Reattach with `Last-Event-ID` or `?last_seq=`. The stream may expire independently of the pollable run. |
| `POST /v1/runs/{run_id}/stop` | No body. An active run returns 200 with `{run_id,status:"stopping"}` (canonical also includes `admission_id`). Poll for `cancelled`. A queued canonical run can cancel immediately. A settled run returns its status snapshot. Stop on an unknown run returns 409 `unknown_execution`. |
| `POST /v1/runs/{run_id}/approval` | Canonical requires exactly `{"request_id":"<prompt_id>","execution_generation":3,"choice":"once"}`. Legacy accepts `{"request_id":"<request_id>","choice":"once"}` and can additionally allow `session`, `always` or bulk resolution according to the prompt and route scope. Demarly sends `once` or `deny`. |
| `POST /v1/runs/{run_id}/clarify` | Canonical requires exactly `{"request_id":"<prompt_id>","execution_generation":3,"answer":"Text"}`. An empty string means skip in Hermes. Demarly's Desk requires a reply. A legacy listener without session authority cannot deliver this canonical control. |
| `POST /v1/runs/{run_id}/steer` | Hermes accepts `{"input":"Guidance"}` (aliases `message` and `text`) while a run accepts steer. Success is `{object:"hermes.run.steer",run_id,accepted:true}`. Demarly does not send this control. |
| `POST /v1/runs/{run_id}/resolve-unknown` | Canonical recovery only. Send exact `{admission_id,execution_generation}` from status. 200 returns the interruption receipt and releases the blocked queue without rerunning the unknown turn. Demarly leaves this to the operator. |

For canonical approval and clarification, success returns `{run_id,status:"resolved",prompt_id}`
(or `status:"already_resolved"` if resolution won a race). Stale or foreign prompt identities
are rejected with 409, and malformed parameters with 400. Legacy approval returns
`{object:"hermes.run.approval_response",run_id,choice,request_id?,resolved}`. Decision IDs come
from SSE or status. Use `pending_controls` for canonical prompts and `approval` while a
legacy run reports `waiting_for_approval`. A denial can produce an errored tool result while
the overall Hermes run continues. [Control validation](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server_authority_runs.py) · [Prompt projection and choices](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/session_pending_controls.py)

A keyed admission reserves `Idempotency-Key` before launching work. Hermes accepts 1–255 visible
ASCII characters. The fingerprint covers the JSON body and any `X-Hermes-Session-Key` header.
Identical requests return 202 with the original `run_id`, current status, `replayed:true`,
and `Idempotency-Replayed: true`. Different payloads return 409 `idempotency_key_conflict`.
The ledger is scoped to the API profile and credential and retains keys for 24 hours after
the last status update, across restarts when durable storage is available. Omitting the key
creates a fresh run. Hermes can also return 409 for session ownership and 503 for draining
or storage failures. Check the error code before interpreting a conflict or retrying.
[Idempotency implementation](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server_run_idempotency.py) · [Admission source](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server_runs.py#L734)

### SSE and accounting

Hermes sends `id: <seq>` starting at 0, then `data: <JSON>` and a blank line.
The JSON includes `event`, `run_id`, Unix `timestamp`, and `seq`. The Runs stream
puts the event name in JSON. Comments include `: open`, `: keepalive` (after about
10 idle seconds), and `: stream closed`. Older replay data can be truncated, signaled
by an unsequenced `replay.truncated` event with `oldest_retained_seq` and optional
`requested_seq`. [SSE encoding](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server.py#L211) · [Runs stream and resume source](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server_runs.py#L1282)

```text
id: 0
data: {"event":"tool.started","run_id":"run_example","timestamp":1796200000.0,"tool":"web_search","preview":"example query","tool_call_id":"call_1","seq":0}

```

| Hermes event | Event fields beyond the envelope |
| --- | --- |
| `message.delta` | `delta` string. |
| `message.interim` | `text`, `already_streamed`. When true, the text already arrived in deltas. |
| `reasoning.available` | `text` when the serving runtime emits a reasoning preview. |
| `tool.started` | `tool`, argument `preview`, optional `tool_call_id`. |
| `tool.completed` | `tool`, `duration` in seconds, boolean `error`, result `preview` (possibly empty), optional `tool_call_id`. |
| `approval.request` | Canonical `kind`, `prompt_id`, `execution_generation`, `command`, `description`, `choices` and optional `timeout_s` or `edit`. Legacy uses `request_id` and carries the approval payload and choices without a generation. |
| `clarify.request` | `kind`, `prompt_id`, `execution_generation`, `question`, `choices`, `multi_select` and optional `timeout_s`. |
| `approval.settled`, `clarify.settled` | `prompt_id`, `execution_generation`. Legacy `approval.responded` carries `choice`, optional `request_id`, and `resolved`. |
| `run.queued`, `run.steered` | Optional queue `message` or `accepted:true` for accepted steer. Normal start is observable through poll status or the first activity frame. |
| `run.completed`, `run.failed`, `run.cancelled`, `run.interrupted` | Terminal events can include `completed`, `partial`, `interrupted`, `turn_exit_reason`, `pending_steer`, `output`, `error`, `usage`, and `runtime`, depending on outcome. |
| `subagent.start`, `subagent.complete` | Optional child details such as `delegation_id`, `child_session_id`, `status`, `summary`, `duration_seconds`, `input_tokens`, `output_tokens`, and `cost_usd`. These figures describe the child. |

The legacy Runs executor returns `input_tokens`, `output_tokens`, `total_tokens`,
`cache_read_tokens` and `cache_write_tokens`. The canonical turn capture returns input,
output and total token counts. The adapter maps cache reads to Demarly's `cached_tokens`
when present. The serving provider and model come from `runtime.provider` and
`runtime.model` when populated. The top-level `model` echoes the requested or advertised model.
The checked standard Runs terminal payload does not promise a dollar cost. Hermes has
session resource cost counters, and a subagent event can carry its own cost. Demarly records
a cost only when explicitly reported for the run, preserving the compatible `cost_usd`
extension. [Usage and terminal source](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server_runs.py#L939) · [Canonical turn capture](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/run_turn_runner.py#L1154) · [Canonical polling source](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server_authority_runs.py#L64) · [Session resource source](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/gateway/platforms/api_server.py#L2430)

### Demarly MCP from Hermes

Add the remote HTTP entry to the active Hermes profile's `config.yaml`. Put
`DEMARLY_MCP_TOKEN=<dml_…>` in that profile's private `.env`. Hermes expands environment
references in remote URL and header fields and discovers Streamable HTTP tools at startup.

```yaml
mcp_servers:
  demarly:
    url: "https://<host>/mcp/l/<link_public_id>"
    headers:
      Authorization: "Bearer ${DEMARLY_MCP_TOKEN}"
```

Hermes registers tools as `mcp_demarly_<tool>` for this entry. Check with
`hermes mcp test demarly` and call `mcp_demarly_demarly_whoami`. The Demarly link token
controls access to the workspace, in the opposite direction from the Hermes API key.
[Hermes MCP docs](https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp) · [tools/mcp/config.py](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/tools/mcp/config.py) · [tools/mcp/transport.py](https://github.com/NousResearch/hermes-agent/blob/7b4915df90d09bd3de89afbefd91ced3ba1ccc69/tools/mcp/transport.py)

## Demarly configuration and behavior

| Field | Required | Default | Meaning |
| --- | --- | --- | --- |
| `base_url` | yes | | Hermes HTTPS base without `/v1`. Loopback HTTP is available when `ALLOW_LOCAL_AGENT_URLS` is enabled. |
| `api_key` | yes | | Hermes listener's API key. Stored encrypted and sent as a bearer. |
| `session_strategy` | no | `thread` | Per thread uses the saved remote session ID after the first run. Per agent always submits `demarly-agent-{agent id}`. None omits the ID and discards the returned session. |
| `timeout_seconds` | no | `1800` | Time to follow after admission. A non-positive value uses the default. |
| `instructions` | no | | Trusted instructions passed to Hermes. Empty uses the adapter default. |

The connection test checks the URL, requests health and verifies the key and Runs features using
`/v1/capabilities`. A passing test promotes an offline agent to ready and publishes an agent
event on the tenant stream. An explicit Desk mention can then delegate. All HTTP uses
`demarly.net.safe_client` with redirects disabled.

Submission sends `Idempotency-Key: demarly:{handoff public id}:{attempt}`. The stable
`input` includes the handoff title and brief, thread summary and available citation IDs and
labels. Those fields are wrapped as untrusted data. The full accepted brief (up to 40,000
characters) is preserved, including text after escaped delimiters. The separate thread summary
is capped at 16,000 characters. The adapter follows SSE and polls status
concurrently, reconnecting with `Last-Event-ID`. It can finish from status if the stream is
unavailable, or combine the terminal frame with a status read to retain the session and result
details. Status `unknown` or `execution_unknown` ends the Demarly attempt as failed with
`remote_outcome_unknown` so the operator can resolve the remote outcome before retrying.
`timed_out` ends it as failed with `remote_timed_out`. Demarly neither retries these runs nor
sends them a stop.

The adapter coalesces text deltas, preserves tool names and result previews, and maps Hermes
prompts to the dispatch engine's `question` and `state: needs_input` events. The engine waits
for a Desk reply using its existing `answer_question` callback. Stop, timeout and remote
settlement interrupt the wait. A missing callback or malformed local reply stops the run and
fails the handoff. Before any stop, including on shutdown, the adapter reads the run status and
sends nothing to a run that has ended. It still sends the stop when the status cannot be read,
because the run may be live. The adapter polls for up to five seconds in the foreground.
If a direct HTTP stop is still pending, a durable job checks the same run with one status GET
per attempt. Checks back off to about 30 seconds and end at the original ten-minute stop
deadline. They never repeat the stop or submit work. Only a cancelled remote status confirms
the stop. An interrupted run is a failure. For both HTTP and VPS, other terminal outcomes
release the run slot immediately and leave the handoff `stop_requested` with the reason in
`status_note` and `error`. The local stop sweep preserves that reason. Without a terminal response,
the existing stop and lease deadlines bound the wait. A timeout attempts remote stop and ends
the local attempt as failed. The adapter retries only errors known to precede submission, such
as connection refused, DNS failure or connect timeout.

For existing compatible agents the adapter still accepts legacy capability maps or lists,
optional named SSE frames and their earlier event and usage aliases, `pending_request` and
`.requested` gate events. A legacy Demarly-compatible `approval.requested` prompt still uses
`{"approved":true,"request_id":"…"}`; native Hermes uses the `choice` protocol above.

## Local simulator and VPS setup

See the [fake Hermes README](../../tools/fake_agents/README.md) for the standalone simulator
and scenario markers. See the [Hermes VPS guide](../guides/HERMES-VPS.md) for HTTPS,
workspace setup and the first Desk handoff.
