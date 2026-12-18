# Demarly VPS connector

See the [pairing and wire contract](../docs/build/VPS-CONNECTOR.md) and
[setup message template](../skills/demarly/VPS-SETUP-MESSAGE.md). Setup stores the bearer
credentials under `$XDG_CONFIG_HOME/demarly-vps` (defaults to `~/.config/demarly-vps`).
The named commands are available from the downloaded executable and the installed copy in that
directory. Confirm the selected Hermes gateway is idle before asking the installer to reload it.
A named profile can be selected with `HERMES_HOME` or `--hermes-home`.

The connector prefers a user systemd unit. Without a user manager, setup starts a detached
supervisor that logs to `daemon.log` and restarts the daemon on failure. An available user crontab
adds reboot persistence and a five-minute supervisor check. Setup uses existing permissions.
If a local setup step fails after redemption, rerun the same setup with empty stdin to resume
from the private pairing checkpoint. A fresh re-pair code rotates both credentials.

For a custom harness, point its documented MCP configuration to the installed binary with
`mcp-stdio --state-dir <absolute-state-directory>`. Pair with `--harness mailbox --wake-url
http://127.0.0.1:<port>/<route>` and, if needed, `--wake-key-file <private-file>`. The receiver
accepts the `demarly.wake.v1` JSON shape and should deduplicate the `Idempotency-Key` header.
On each wake, the agent calls `handoff_inbox` with its registered ID and accepts work through
MCP. Harness-specific configuration and the receiver are supplied by the operator.

`status` checks local daemon state and server-side presence. `uninstall` stops the local service,
removes its user unit or crontab entries, and restores installer-owned Hermes entries. After
uninstall, reload Hermes when it is safe and revoke the server link from Demarly if it should no
longer be trusted.

## Build and verify

Build from this directory on Linux with Go 1.25 and Python 3.

```sh
go test ./...
go vet ./...
python3 release.py
```

On a Windows host with Docker, run the following from the repository root.

```powershell
docker run --rm --mount "type=bind,source=$((Get-Location).Path),target=/repo" -w /repo/vps-connector golang:1.25-bookworm sh -c 'go test ./... && go vet ./... && python3 release.py'
```

The two static binaries and `SHA256SUMS` are written to `dist/`. Signing and hosting are
release steps. For the Linux integration test, keep the local Postgres container running and
leave port 8230 and database name `demarly_vps` free. From `api/` run
`uv run python ../vps-connector/e2e/run.py`. Set `VPS_E2E_DATABASE_PORT` when using a separate
local Postgres listener. The script builds its Ubuntu test image and cleans
up its container, image and database. It exercises the detached service and crontab recovery with
a fake Hermes system gateway and no published container ports.
