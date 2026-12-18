# VPS setup message

Replace `<ORIGIN>`, `<VERSION>`, `<DIGEST>` and `<CODE>` before showing the message.
Use the SHA-256 digest for the target architecture. If the architecture is unknown, include both
digests with their architecture labels and ask the agent to select the matching one.

> Connect this VPS agent to my Demarly workspace at `<ORIGIN>`. Use the Demarly VPS connector release `<VERSION>` and verify its SHA-256 against `<DIGEST>` before you run it.
>
> Run as the Linux user that runs this agent. Use `uname -m` to select `amd64` for `x86_64` or `arm64` for `aarch64`. Download `<ORIGIN>/releases/vps/<VERSION>/demarly-vps-linux-<arch>` over HTTPS to a private temporary directory. Verify the pinned digest with `sha256sum`. Stop on a mismatch. Make the verified file executable.
>
> Identify the active Hermes profile or another supported local harness. If several profiles or gateways could be active, report the ambiguity. Check that a gateway reload can proceed safely. Ask me before interrupting active work.
>
> Run `demarly-vps setup --origin <ORIGIN> --harness auto --code-stdin --reload` using the verified executable and your existing user permissions. Feed the code `<CODE>` through stdin using private input where available. Keep the code out of shell arguments, history and logs. Do not use sudo. If setup confirms the Hermes Runs API is reachable, send `/reload-mcp` in a Hermes chat and check that the Demarly tools are listed. If setup says the Runs API needs a restart, follow its profile-specific instructions. For a user gateway, arrange the restart from a separate shell or job as the same Linux user after this run ends. For a system gateway, tell me the VPS host operator needs to restart the Hermes service.
>
> For a custom harness with a documented loopback wake receiver, select `--harness mailbox` and supply its endpoint with `--wake-url`. Add the installed connector as a stdio MCP server using `mcp-stdio --state-dir <installed state directory>`, then apply the harness's documented reload and tool check. If there is no supported local receiver, report what is needed to continue.
>
> Run `demarly-vps status` using the verified executable. Report the detected harness, connection status and any action I need to take. Keep credentials out of your reply. Keep all network connections outbound.
