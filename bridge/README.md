# Demarly Bridge

The bridge connects out to Demarly and runs the Claude Code or Codex CLI already installed and
signed in on this machine. Use Node.js 24 and start your local Demarly API before enrolling.

From this directory, run these commands in PowerShell or Git Bash. Use `npm.cmd` in PowerShell
if your execution policy blocks `npm.ps1`.

```powershell
npm.cmd install
npm.cmd start -- enroll --api http://localhost:8100 --code YOUR_ONE_TIME_CODE
npm.cmd start -- start
```

Create the code by enrolling a bridge link in Demarly. Until the enrollment screen is available, use
the owner-authenticated `POST /api/bridge/links` endpoint with `{"label":"My workstation"}`.
The full enrollment and socket contract is in [BRIDGE.md](../docs/build/BRIDGE.md).
After installing dependencies from this directory, `npx . enroll --api ... --code ...` and
`npx . start` are equivalent.

On Windows the default config directory is `%LOCALAPPDATA%\Demarly\Bridge`. The bridge stores its
Demarly credential there. Each job gets its own subdirectory under `jobs`, which is kept so local
artifacts remain available. Pass `--work-dir <directory>` to set a different job root,
`--config-dir <directory>` for a separate enrollment, or `--concurrency 2` to raise the default
of one local run (maximum eight). Use an HTTPS API origin for any non-loopback connection.

Run `start --fake` to advertise two echo harnesses without contacting either model provider.
`Ctrl+C` closes the socket and stops running harnesses. A bridge restart keeps its enrollment,
but jobs owned by the previous process expire. A question asked during a run resumes that run's
CLI session after you answer in Desk.

The bridge passes Claude a temporary [MCP config](https://code.claude.com/docs/en/mcp) and Codex
a per-run [MCP configuration override](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).
Both use a separate short-lived Demarly MCP token and use the usual local CLI login. The bridge
does not require provider API keys.

## Local checks

```powershell
npm.cmd run typecheck
npm.cmd test
npm.cmd run e2e
```

The smoke command starts and stops its own API on port 8130 and uses the `demarly_bridge` database.
Start Postgres with `docker compose up -d db` from the repo root before running it.
