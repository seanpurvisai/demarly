# Fake external agents

This standalone Python 3.12 project runs on loopback without vendor accounts or the Demarly API package. Run these commands from `tools/fake_agents/`.

```powershell
uv sync --python 3.12
uv run pytest
```

The gateway and test stub keep all state in memory. The default ports are `8642` for Hermes, `8643` for the mailbox wake listener and `8644` for the MCP stub. The tests pick free ports from `8645` through `8660` and shut down their servers. Stop the CLI servers with Ctrl+C.

## Fake Hermes gateway

```powershell
uv run python -m fake_agents.hermes_server --port 8642 --key devkey
```

In another terminal, check health, submit a run and open its event stream.

```powershell
$base = 'http://127.0.0.1:8642'
$headers = @{ Authorization = 'Bearer devkey' }
Invoke-RestMethod "$base/health" -Headers $headers
$run = Invoke-RestMethod "$base/v1/runs" -Headers $headers -Method Post `
    -ContentType 'application/json' -Body (@{ input = 'Summarize the brief' } | ConvertTo-Json)
curl.exe -N -H 'Authorization: Bearer devkey' "$base/v1/runs/$($run.run_id)/events"
Invoke-RestMethod "$base/v1/runs/$($run.run_id)" -Headers $headers
```

- Default runs emit `tool.started`, `tool.completed`, `message.delta` and `run.completed`. The final status and terminal SSE payload include the result and simulated token usage. A requested model is reflected in the simulated runtime. Get `session_id` from the status response and send it in another submission to see the prior turn count increase.
- `[slow]` takes about 20 seconds. `POST /v1/runs/{run_id}/stop` acknowledges `stopping` and the run settles as `cancelled`.
- `[fail]` ends with `run.failed` and an error message.
- `[ask]` waits on `clarify.request`. Send `POST /v1/runs/{run_id}/clarify` with `{"answer":"Your reply","request_id":"…","execution_generation":1}`.
- `[approve]` waits on `approval.request`. Send `POST /v1/runs/{run_id}/approval` with `{"choice":"once","request_id":"…","execution_generation":1}`. `deny` returns a blocked tool result and the run continues. Copy the `prompt_id` into `request_id` and use the exact `execution_generation` from the event or `pending_controls` in status.

Health is public. The capabilities and Runs routes require a bearer token. Capabilities are under `features`. `Idempotency-Key` is optional. Repeating the key and JSON body returns the original run ID, its current status and `Idempotency-Replayed: true`. Reusing the key with a different body gives HTTP 409 `idempotency_key_conflict`. A restart clears the simulator's in-memory key history and sessions. SSE uses zero-based `id` lines and puts names inside the JSON `event` field. Resume with `Last-Event-ID` or `last_seq`. Idle streams send a keepalive comment about every 10 seconds.

The simulator covers the Runs routes Demarly exercises. Real Hermes also supports durable replay, model and session management, alternate execution modes, and additional controls. See the [Hermes conformance notes](../../docs/build/ADAPTER-runs-http.md#real-hermes-conformance).

## Mailbox worker

Point the worker to Demarly’s link URL, or start the stand-in MCP server in another terminal. The stub seeds one task for `Mailbox demo`.

```powershell
uv run python -m tests.stub_mcp_server --port 8644 --token local-link-token
```

```powershell
$mcpUrl = 'http://127.0.0.1:8644/mcp/l/lnk_stub'
uv run python -m fake_agents.mailbox_agent --mcp-url $mcpUrl --token local-link-token `
    --agent 'Mailbox demo' --verify
uv run python -m fake_agents.mailbox_agent --mcp-url $mcpUrl --token local-link-token `
    --agent 'Mailbox demo' --wake-key local-wake-key --port 8643 --poll 5
```

`--verify` calls `demarly_whoami`, prints the reply and exits. With `--poll N`, the worker checks immediately and then every N seconds while idle. Omit `--poll` to wait for wakes. The local wake URL is `http://127.0.0.1:8643/wake`. Use the link public ID and exact agent name from your registration.

```powershell
$wake = @{
    schema = 'demarly.wake.v1'; kind = 'inbox_updated'; link = 'lnk_stub'
    agent = 'Mailbox demo'; handoff = 'ho_demo'; correlation = 'demo-wake'
}
Invoke-RestMethod 'http://127.0.0.1:8643/wake' -Method Post `
    -Headers @{ Authorization = 'Bearer local-wake-key' } `
    -ContentType 'application/json' -Body ($wake | ConvertTo-Json)
```

A `verify` wake calls `demarly_whoami` before returning HTTP 200. A `revoked` wake stops processing until the simulator restarts. The webhook accepts up to 4 KiB of metadata. Use `.env.example` for the supported environment variable names. `--mode auto|happy|ask|fail|slow` sets behaviour for briefs without a scenario marker. `[slow]` adds about 20 seconds of progress, `[ask]` waits for an answer before resuming, `[fail]` submits an error, and `[kb]` adds citation IDs from a knowledge search on the success path. The tests supply a stub answer by updating its in-memory handoff.

### MCP shapes used by the simulator

Arguments are JSON objects. The link and tenant come from MCP authentication, and `id` is the inbox item’s handoff public ID.

| Tool | Arguments |
| --- | --- |
| `demarly_whoami` | `{}` |
| `handoff_inbox` | `{agent: string, after?: string}` |
| `handoff_read` | `{id: string}` |
| `handoff_accept` | `{id: string}` |
| `handoff_progress` | `{id: string, message: string}` |
| `handoff_ask` | `{id: string, question: string}` |
| `handoff_finish` | `{id: string, result: {summary: string, citations?: string[]}}` |
| `handoff_fail` | `{id: string, error: string}` |
| `kb_search` | `{query: string, limit: number}` |

The worker expects `handoff_inbox` to return `{items, cursor}` and `handoff_read` to return `brief` and, when present, a string `answer`. It uses `state` and `agent` on reads when provided, and falls back to the inbox state and recipient for new work. After starting a question, it checks `handoff_read` for the answer on the next wake or poll and resumes without accepting again. `kb_search` returns `{records: [{citation_id, …}]}`. Replies may use MCP structured content or a JSON object in text content. The simulator records no mailbox usage or cost. The stub provides only the in-memory transitions needed to exercise the simulator, including one active handoff per agent.
