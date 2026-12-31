# Demarly managed-agent runtime

The service that runs inside one Boat VM per managed agent. Demarly never opens a port to it:
every call is a Boat `commands` request that runs the fixed `demarly-agentctl` shim with one
versioned JSON request on stdin (Boat keeps stdin out of command history). The shim talks to the
daemon over a private Unix socket and prints one JSON reply line.

```
Demarly API --HTTPS--> Boat commands --stdin--> demarly-agentctl --unix socket--> demarly-agentd
                                                                                   |-- run journal + session history (/var/lib/demarly-agent)
                                                                                   `-- engine: simulated | pi --HTTPS--> openrouter.ai
```

## Status

| Part | State |
| --- | --- |
| Protocol, journal, daemon, agentctl | Implemented; unit and socket end-to-end tests pass on Windows (named pipe). |
| `simulated` engine | Default. Credential-free, deterministic, visibly fake. Text matches the Demarly fake provider byte for byte. |
| `pi` engine | Implemented on `@earendil-works/pi-agent-core` 1.8.0 + `@earendil-works/pi-ai` 1.8.0 (MIT, Node >= 22.19), pinned with `package-lock.json`. Covered by fake-stream tests (stream, history, failure, cancel, deadline, allowlist, key redaction). **No live OpenRouter call has been made from this repo**; the first live run is the pilot's gate. |
| Release tarball | Vendors production `node_modules`; `npm run verify:release` unpacks it and runs the daemon from it. |
| `deploy/install.sh`, systemd unit | Written for a Linux guest; syntax-checked and env-file validation exercised locally. Not yet run on a Boat VM. |

## Protocol (v1)

Request `{"v":1,"op":"<op>","payload":{...}}`; reply `{"v":1,"ok":true,"result":{...}}` or
`{"v":1,"ok":false,"error":{"code","message","retryable"}}`. agentctl exits 0 (ok), 1 (refused),
3 (daemon unreachable or timed out; retryable).

| op | payload | result |
| --- | --- | --- |
| `health` | `{}` | `{ready, protocol, runtime_version, engine, agent_id, active_runs, models, reason?}` |
| `start_run` | `{run_id, session_id, model_id, input}` | `{run_id, session_id}`; replay with the same input returns the same run, different input is `run_conflict` |
| `read_run_events` | `{run_id, after_seq}` | `{found, events:[{seq, kind, text?, usage?}], state}`; kinds `assistant|result|cancelled|failed`, states `unknown|running|done|cancelled|failed`, at most 100 events |
| `cancel_run` | `{run_id}` | `{confirmed}`; cancelling an unknown run leaves a tombstone so a late start never runs |
| `drain` | `{}` | `{draining:true, active_runs}`; new runs are refused until restart |

`health`:

- `runtime_version` comes from the release package version.
- `agent_id` is the lowercase UUID from `DEMARLY_AGENT_ID`, or `null` when unset. The control plane
  must compare it with the agent it expects.
- `models` is the enabled allowlist (`[]` for the simulator).
- When `ready` is false, `reason` is one of `config_invalid` (bad `DEMARLY_AGENT_ID`, model list or
  numeric setting, or an allowlisted model missing from the Pi OpenRouter catalog),
  `credential_missing`, `engine_starting`, `engine_unavailable` (Pi packages missing) or
  `journal_unavailable` (storage error or corrupt run journal).
  Draining also reports `ready:false`.

`start_run` errors added by the Pi engine:

- `model_not_allowed` (retryable false): `model_id` is not in the allowlist. Nothing is recorded.
- The same `reason` codes as `health` when the runtime is not ready.

Events: `assistant` events carry coalesced streamed text (flushed every ~400 characters or 500 ms).
The `result` event carries the full answer and, when the provider reports it,
`usage: {input, output, total_tokens, cost_usd?}`. A `failed` event's text is `"<code>: <detail>"`,
with codes `model_auth_failed`, `model_credits_exhausted`, `model_content_refused`,
`model_rate_limited`, `model_not_found`, `model_timeout`, `model_error`, `model_empty_reply`,
`model_output_limit`, `run_deadline_exceeded` and `model_not_allowed`. The control plane shows its own
wording for each code and never the detail. Provider detail is redacted (key, `sk-or-…`, bearer tokens) and capped at
200 characters. A run in flight when the daemon died ends `failed` with
"interrupted by a runtime restart".

Durability: the receipt is fsynced before `start_run` is acknowledged, and every event is an fsynced
JSONL line. Finished runs replay unchanged. One active run per VM by default.

On restart the daemon repairs a torn final event before recording the interruption. It preserves
a restart failure already written by an older runtime, including one on a cancellation tombstone.
A tombstone always prevents a late start. If a journal read, repair or write fails, the daemon
refuses new work and reports `ready:false` with `journal_unavailable`. After two seconds it exits
with status 1. The installed systemd unit waits two seconds and starts it again. Persistent
corruption requires operator repair.

If the service keeps restarting, stop the unit and make a private copy of the entire state
directory before investigating. Check free space and file permissions first. Keep receipts,
events and cancellation tombstones together. Never clear the journal to force a restart.
Reconcile uncertain runs with the control plane before resuming work. Deleting a receipt
or restoring an older copy can cause the same action to run twice.

## Models

`model_id` is the raw OpenRouter model ID. The runtime accepts two settings for `DEMARLY_AGENT_MODELS`.

- `auto` accepts the per-run text model vetted by the Demarly control plane. The ID must be at most
  200 characters and match `^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._:+-]*$`. Batch endpoints
  are excluded. `health` reports `model_mode: "auto"` and an empty fixed model list.
- A comma-separated list opts into a fixed allowlist of up to 32 IDs from Pi's bundled OpenRouter
  catalogue. An unknown allowlisted ID makes `health` report `config_invalid`. The default is
  `openai/gpt-oss-20b`.

For known models Pi supplies the protocol, limits and prices. A newer model in `auto` mode uses
OpenRouter's chat completions API with the requested ID. In this case usage includes a dollar cost
when OpenRouter reports it. OpenRouter enforces the key's model access and reports API errors at
request time. The simulator accepts any non-empty `model_id`.

## Conversation and limits

- One conversational turn per run, with no tools. The system prompt is fixed in `src/pi-engine.js`.
  Bundled reasoning models run at thinking level `low`. Unbundled models use OpenRouter's defaults.
- Session history lives per `session_id` in `/var/lib/demarly-agent/sessions/<sha256>.json` (0600).
  Only completed turns are stored, as plain text, so a session can switch models. Failed and
  cancelled turns are not remembered. History is bounded by `DEMARLY_AGENT_HISTORY_TURNS`
  (default 20) and `DEMARLY_AGENT_HISTORY_BYTES` (default 256 KiB), dropping the oldest turns first.
  Runs in the same session are serialised.
- `DEMARLY_AGENT_RUN_TIMEOUT_MS` (default 300000) is the run deadline. Each HTTP request also times
  out after at most 120 s. The client does not automatically retry model requests because a lost
  response can still be billable.
- `DEMARLY_AGENT_MAX_OUTPUT_TOKENS` (default 4096) caps each answer. An answer that reaches the cap ends
  as a `result` that opens with an `[Incomplete: ...]` notice and keeps its usage. The session remembers
  the partial text, so a follow-up can continue it. With no text at all the run fails with
  `model_output_limit`.
- `cancel_run` aborts the in-flight HTTP request; nothing is recorded after `cancelled`.
- No attribution headers are sent. The provider `sessionId` is a hash of the Demarly session ID,
  not the ID itself.

## Credential contract

- The only secret is `OPENROUTER_API_KEY`: a scoped, spend-limited key, ideally one per VM.
- The daemon reads it once at start, removes it from `process.env`, keeps it in the engine closure
  and passes it to pi-ai per request. pi-ai's ambient auth sees no other environment variable and
  no credential file.
- The key is never written to the journal, session history, install receipt, health, events or
  logs. The startup log line reports only counts and flags. Tests assert this.
- It lives only in `/etc/demarly-agent/agent.env` (root:root 0600). systemd reads that file as root
  before starting the daemon as `demarly-agent`. Anyone with guest root can read the key; keep owner,
  Boat and connector credentials out of the VM.
- Outbound egress needed at run time: `openrouter.ai:443` only.

## Install on a guest (root)

```sh
# Build machine (this repo):
npm ci                     # dev install, for tests
npm run pack:release       # dist/demarly-agent-0.3.1.tar.gz + .sha256 (vendors prod node_modules
                           # via `npm ci --omit=dev --ignore-scripts`, repo-local .npm-cache)
npm run verify:release     # unpack and run the artifact's own daemon (Pi engine, fixture key)

# On the VM (Demarly's prepare step, through Boat, with the tarball uploaded and unpacked):
sh deploy/install.sh --from <unpacked dir> --version 0.3.1 --sha256 <digest> \
   [--operator-user <user>] [--env-file <staged agent.env>]
```

Example staged `agent.env`, uploaded as a file and never passed on a command line:

```
DEMARLY_AGENT_ID=<agent uuid>
DEMARLY_AGENT_ENGINE=pi
DEMARLY_AGENT_MODELS=auto
OPENROUTER_API_KEY=<scoped key>
```

Allowed keys: `DEMARLY_AGENT_ID`, `DEMARLY_AGENT_ENGINE`, `DEMARLY_AGENT_MODELS`,
`OPENROUTER_API_KEY`, `DEMARLY_AGENT_RUN_TIMEOUT_MS`, `DEMARLY_AGENT_MAX_OUTPUT_TOKENS`,
`DEMARLY_AGENT_HISTORY_TURNS`, `DEMARLY_AGENT_HISTORY_BYTES` and `DEMARLY_AGENT_MAX_ACTIVE`. Values
must match `[A-Za-z0-9._:/,@+=-]*`. Blank lines and `#` comments are dropped. A bad line fails the
install with exit 65, naming the line number but never its content. The installer:

- writes the file atomically as `/etc/demarly-agent/agent.env` (root:root 0600) and deletes the
  staged copy;
- restarts the service when the release or the settings changed. Re-running the same version with a
  new `--env-file` rotates the key.

Without `--env-file`, an existing `agent.env` is kept. A first install with no `--env-file` writes
`DEMARLY_AGENT_ENGINE=simulated`.

The installer is idempotent:

1. It creates the `demarly-agent` system user.
2. It copies the release, including `node_modules` and `package-lock.json`, to a root-owned
   `/opt/demarly-agent/releases/<v>`, and refuses a release with a lockfile but no vendored modules.
3. It switches `/opt/demarly-agent/current` atomically and restarts the hardened
   `demarly-agent.service` (`Restart=always`, `NoNewPrivileges`, `ProtectSystem=strict`).
4. It health-checks through agentctl and prints the health JSON. The daemon answering counts as
   installed; `ready` and `reason` are for the control plane to judge.
5. It rolls back to the previous release if the daemon does not answer.
6. It writes `/opt/demarly-agent/install-receipt.json`, which holds no secrets.

The socket is `/run/demarly-agent/agent.sock`, mode 0660, group `demarly-agent`. `--operator-user`
adds the account that Boat commands run as to that group. The VM needs Node >= 22.19 but no npm and
no registry access.

## Development

```sh
npm ci            # repo-local cache: npm_config_cache=.npm-cache
npm test          # node --test: simulator, protocol, socket end-to-end, Pi engine with a fake stream
npm run check
```

Tests write only to `.test-tmp/` inside this package and remove it afterwards. Pi tests inject a
fake Pi stream (`streamFn`). The real Pi agent loop and OpenRouter catalog run, but no network
request is made.
