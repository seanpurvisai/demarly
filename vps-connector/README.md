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
release steps.

## Test the installer on Ubuntu

Build the binaries first. With Docker and the local Postgres container running, run
`uv run python ../vps-connector/e2e/run.py` from `api/`. The test needs an unused database name
(`demarly_vps` by default) and an available API port (8230). It refuses to reuse an existing
database. Override these with `VPS_E2E_DATABASE_NAME` and `VPS_E2E_API_PORT`. Use
`VPS_E2E_DATABASE_PORT` for a different local Postgres listener or `VPS_E2E_RELEASE_DIR` for
a directory containing both binaries and their checksum file.

The test starts a temporary HTTPS API with per-run credentials. On native Linux the API
listens on the Docker bridge gateway. On Docker Desktop it uses host loopback. No container
ports are published. An unprivileged Ubuntu user installs the real connector against a fake
Hermes gateway. The test covers service and crontab recovery, API restart, re-pairing,
cancellation, revocation and uninstall. It removes its container, image, database and temporary
files on exit.
