# Connect Hermes on an Ubuntu VPS

For a new connection, open **Agents → Connect an agent** and choose the delivery you need.

- **Hermes CLI** under **Terminal agents** signs in through your browser. In an interactive session,
  run the command Demarly shows, approve access and send the setup message. It checks when you ask.
- **Hermes** under **Agents on your server** uses the outbound VPS connector. Send the one-time setup
  message in a private session on that server. Keep the Hermes API bound to loopback. You do not
  need a public subdomain for Hermes or a separate link token for this flow.

## Maintaining a direct Runs API connection

The steps below cover the older manual setup where Demarly connects directly to the Hermes API.
Skip these steps when using the terminal or the outbound connector.

Run the VPS commands as the Linux user who runs Hermes. This guide assumes Hermes already has a working model provider, the Demarly cockpit is running, and you have a subdomain you can route to the VPS. Use two credentials. Demarly presents the **Hermes API key** when it sends work, and Hermes presents the **Demarly link token** (starts with `dml_`) when it calls your workspace tools.

## 1. Enable the Hermes API on the VPS

Check the installed version with `hermes --version`. The API contract in this guide was checked against Hermes v0.23.6 and current upstream source. If the capability check below lacks Runs support, update with `hermes update`.

For the default profile, create the private environment file and generate a key if you do not have one already. For a named profile, use its directory under `~/.hermes/profiles/` and run Hermes commands with `hermes -p <profile>`.

```bash
umask 077
mkdir -p ~/.hermes
touch ~/.hermes/.env
chmod 600 ~/.hermes/.env
if ! grep -q '^API_SERVER_KEY=' ~/.hermes/.env; then
  printf 'API_SERVER_KEY=%s\n' "$(openssl rand -hex 32)" >> ~/.hermes/.env
fi
nano ~/.hermes/.env
```

In the editor, leave exactly one `API_SERVER_KEY` entry with a strong value. Add or update these three lines for compatibility across Hermes versions.

```dotenv
API_SERVER_ENABLED=true
API_SERVER_HOST=127.0.0.1
API_SERVER_PORT=8642
```

If your profile already has `gateway.api_server.enabled: false` in `~/.hermes/config.yaml`, change it to `true`. Keep port 8642 bound to loopback.

If the gateway is already installed as a service, run `hermes gateway restart`. To install it as a user service on a typical Ubuntu VPS, run the following. If you run Hermes in a foreground terminal, restart that process with `hermes gateway run` instead.

```bash
sudo loginctl enable-linger "$(id -un)"
hermes gateway install
hermes gateway start
hermes gateway status
```

Check health from the VPS. Then paste the key at the hidden prompt and verify the authenticated Runs capabilities. Use Bash for the rest of the VPS commands.

```bash
curl -fsS http://127.0.0.1:8642/health
read -rsp 'Hermes API key: ' hermes_key; printf '\n'
printf 'Authorization: Bearer %s\n' "$hermes_key" |
  curl -fsS -H @- http://127.0.0.1:8642/v1/capabilities
unset hermes_key
```

Look for `features.run_submission`, `run_status`, `run_events_sse` and `run_stop` set to `true`. Health only checks the listener. [Hermes API Server](https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server) · [Hermes gateway service](https://hermes-agent.nousresearch.com/docs/user-guide/messaging)

## 2. Give Demarly an HTTPS address for Hermes

Use one of the two options below. Replace `hermes.example.com` with your own subdomain.

### Caddy reverse proxy

Point the subdomain's DNS A record to your VPS. Publish an AAAA record only if IPv6 reaches this VPS. Allow inbound TCP 80 and 443 at your VPS provider and firewall so Caddy can obtain and serve certificates.

```bash
sudo apt update
sudo apt install -y caddy
sudoedit /etc/caddy/Caddyfile
```

Add the host block below alongside any existing sites. On a fresh install, you can replace the default sample site. Caddy streams `text/event-stream` responses as they arrive.

```caddyfile
hermes.example.com {
    @runs path /health /v1/capabilities /v1/runs /v1/runs/*
    handle @runs {
        reverse_proxy 127.0.0.1:8642
    }
    handle {
        respond 404
    }
}
```

```bash
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl enable --now caddy
sudo systemctl reload caddy
curl -fsS https://hermes.example.com/health
```

[Caddy installation](https://caddyserver.com/docs/install) · [Caddy streaming behavior](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#streaming)

### Named Cloudflare Tunnel

Use this option if the domain is already on Cloudflare. Use a named tunnel because Cloudflare Quick Tunnels do not support SSE. Run the login command on the VPS and open the authorization URL in a browser.

```bash
sudo mkdir -p --mode=0755 /usr/share/keyrings
curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg |
  sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
printf '%s\n' 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' |
  sudo tee /etc/apt/sources.list.d/cloudflared.list >/dev/null
sudo apt-get update
sudo apt-get install -y cloudflared
cloudflared tunnel login
cloudflared tunnel create hermes-api
cloudflared tunnel route dns hermes-api hermes.example.com
nano ~/.cloudflared/hermes.yml
```

Paste this and replace `<TUNNEL_UUID>` with the ID printed by `tunnel create`. Use the exact credentials file path printed by the command.

```yaml
tunnel: <TUNNEL_UUID>
credentials-file: /home/<LINUX_USER>/.cloudflared/<TUNNEL_UUID>.json
ingress:
  - hostname: hermes.example.com
    path: '^/(health|v1/capabilities|v1/runs(/.*)?)$'
    service: http://127.0.0.1:8642
  - service: http_status:404
```

```bash
cloudflared --config ~/.cloudflared/hermes.yml tunnel ingress validate
sudo cloudflared --config "$HOME/.cloudflared/hermes.yml" service install
sudo systemctl enable --now cloudflared
curl -fsS https://hermes.example.com/health
```

If this VPS already runs a Cloudflare Tunnel service, add the route to its existing ingress configuration before its catch-all and restart that service. The public hostname must pass through the Hermes bearer header and return SSE responses to API clients. A browser-only Cloudflare Access login will block Demarly's calls. [Named tunnel setup](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/create-local-tunnel/) · [Cloudflare Linux service](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/as-a-service/linux/) · [Quick Tunnel limits](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/#limitations)

## 3. Create the Hermes link in Demarly

1. Open **Agents → Connect an agent** and choose **Hermes**. Create a link and select **Read knowledge**, **Look things up in your apps**, and **Take handoffs** for the tools you plan to use. In **Connectors → Access**, set the **Knowledge** and app grants for this link. Connector writes require write scope, a grant for the app and approval in Demarly.
2. Copy the **MCP URL** and select **Make a token**. Copy the `dml_` token while it is shown. Keep this tab open for the verification step.
3. Check that the copied URL is `https://<your-Demarly-tunnel-host>/mcp/l/<link_public_id>`. If it shows localhost, set `PUBLIC_API_URL=https://<your-Demarly-tunnel-host>` on the Demarly machine and restart the local API. Set the tunnel to pass the public Host header and route the link endpoints as described in the [Demarly MCP tunnel setup](../build/MCP.md#behind-a-tunnel). Keep the cockpit and owner API on localhost.

## 4. Give Hermes its Demarly tools and finish setup

On the VPS, open `~/.hermes/.env` and add `DEMARLY_MCP_TOKEN=` followed by the private `dml_` value. Open `~/.hermes/config.yaml` and merge this entry under the existing top-level `mcp_servers` key, or add the key if needed.

```yaml
mcp_servers:
  demarly:
    url: "https://<your-Demarly-tunnel-host>/mcp/l/<link_public_id>"
    headers:
      Authorization: "Bearer ${DEMARLY_MCP_TOKEN}"
```

```bash
hermes gateway restart
hermes mcp test demarly
```

In Demarly select **Verify connection**, then ask Hermes in an interactive chat to call `mcp_demarly_demarly_whoami` and show the link label and scopes only. The check looks for an authenticated call on this link since you started verification. Before you have named the agent, its agent list can be empty. [Hermes HTTP MCP configuration](https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp#http-servers)

Select **Continue** and create the agent. Use these values in the agent form.

| Demarly field | What to enter |
| --- | --- |
| Name | `Hermes`, or the name you want to mention in the Desk |
| How handoffs reach it | Runs API (`runs_http`) |
| Base URL | `https://hermes.example.com`, with no `/v1` suffix |
| API key | The VPS's `API_SERVER_KEY` |
| Session | Per thread |
| Timeout (seconds) | Keep 1800 unless you need a different limit |
| Instructions | Optional. Paste the [Hermes Runs instructions](../../skills/demarly/HERMES-INSTRUCTIONS.md) to give it the Demarly tool conventions. |

Finish creating the agent, open its card, and select **Test connection**. A passing check verifies the VPS API separately from the inbound MCP link and makes an offline agent **Ready**.

## 5. Send a first handoff from the Desk

In the Desk, send `@Hermes Use the Demarly knowledge search to find our refund policy. Summarize it and include the citation IDs. If you find nothing, say so.` Substitute your agent name and a topic you know is in an allowed page.

Expect a handoff card, tool and assistant progress, then the final result in the Desk. Open the handoff to see usage when Hermes reports it. Dollar cost may appear as unknown. If Hermes asks a question or requests a native tool approval, answer in the Desk. For approval, **Yes** allows the tool once and **No** denies it. A connector change can separately wait for Demarly approval. Use **Stop** on the handoff to request interruption and allow Hermes time to settle.

If the outbound test fails, recheck the public capabilities URL and the Hermes API key. If the Desk run cannot see Demarly tools, run `hermes mcp test demarly` in the gateway's profile, check the link's scopes and grants, and retry with a fresh Desk thread after restarting Hermes.
