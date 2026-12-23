# Self-host Demarly with Docker Compose

This runs the whole stack in Docker on one machine: Postgres with pgvector, the API, the web app and a small Caddy proxy that serves web and API on one origin (the same routing the Cloudflare Worker uses). You need Docker with Compose v2.23 or newer and, to generate the secrets, `uv` (or any Python 3.12 with the API's dependencies).

Demarly is beta software. Keep backups of the database volume and of `SECRETS_KEY`.

## 1. Create `.env`

From the repo root, run:

```sh
uv run --project api python -m demarly.scripts.init_env
```

It copies `.env.example` to `.env`, asks you to choose an owner password, and generates the other required values. Values you already set are kept. Docker Compose reads the file automatically.

To set the values by hand instead:

```sh
# Owner sign-in. Prompts for the password and prints a hash.
uv run --project api python -m demarly.scripts.hash_password
# Key that encrypts stored credentials. Back it up with the database.
uv run --project api python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Database password.
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

```dotenv
OWNER_PASSWORD_HASH='$scrypt$...'     # the full hash, in single quotes
SECRETS_KEY=...
POSTGRES_PASSWORD=...
```

`POSTGRES_PASSWORD` applies when the database volume is first created. Without it the stack uses the local-only default `demarly`.

## 2. Start it

```sh
docker compose --profile full up -d --build --wait
```

The first build takes several minutes. The API creates the database and applies migrations on start. Open <http://localhost:8080> and sign in with the owner password. Health: <http://localhost:8080/api/health>.

Ports bind to `127.0.0.1` only. Change them with `DEMARLY_PORT` (proxy, default 8080) and `DB_PORT` (Postgres, default 5433). The API and web containers publish no ports; the proxy is the only entry point.

## 3. Make it reachable (optional)

To let cloud agents (Claude, ChatGPT, Grok, Hermes on a VPS) reach your MCP endpoint, Demarly needs a public HTTPS origin:

1. Put an HTTPS reverse proxy or tunnel (for example Caddy, nginx, or a Cloudflare Tunnel) in front of `127.0.0.1:8080`. Forward the original `Host` header, and keep streaming responses and WebSocket upgrades enabled.
2. Set `DEMARLY_PUBLIC_URL=https://demarly.example.com` in `.env` (no path, no trailing slash). The API rejects non-loopback URLs that are not HTTPS.
3. Set `MCP_ORIGINS` to the browser MCP client origins you use, for example `https://claude.ai,https://chatgpt.com`.
4. Run `docker compose --profile full up -d` again.

The bundled proxy sets `X-Demarly-Client-IP` to the address of whatever connects to it, and the API uses that for the login rate limit. Behind another proxy, every request then appears to come from that proxy; keep the outer proxy's own rate limits on.

Do not expose Postgres. Leave `DB_BIND` at `127.0.0.1`.

## Security checklist

The full stack always runs in password mode. Before you open it to the internet, confirm that:

- `OWNER_PASSWORD_HASH` is set, from a password of at least 12 characters. A plaintext `OWNER_PASSWORD` is refused once the public URL is not localhost.
- `SECRETS_KEY` is set and backed up. Without it, stored connector keys and agent secrets cannot be decrypted.
- The public URL uses HTTPS. The API refuses to start with a non-loopback `http://` URL.
- `ALLOW_LOCAL_AGENT_URLS` stays unset or `false`, so agent URLs cannot reach services on the host.
- `EXPOSE_API_DOCS` stays unset, so `/docs` and `/openapi.json` are not served.

Sign-in is limited to 5 failed attempts per minute per client address and 30 failures per minute in total. Browser requests to the API are accepted only from the public URL and any extra `WEB_ORIGINS`.

Never run `AUTH_MODE=local` behind a reverse proxy or tunnel. Local mode treats every direct loopback connection as the owner, and a proxy on the same machine is a loopback connection. The API refuses local mode on a public bind address or URL, and `demarly.scripts.dev --tunnel` requires `AUTH_MODE=password`.

To report a vulnerability, see [SECURITY.md](../../SECURITY.md).

## Operate

| Task | Command |
|---|---|
| Logs | `docker compose --profile full logs -f api` |
| Update | `git pull`, then `docker compose --profile full up -d --build --wait` (migrations run on start) |
| Stop | `docker compose --profile full down` (data volumes stay) |
| Back up the database | `docker exec demarly-v2-db pg_dump -U demarly -Fc demarly > demarly.dump` |
| Back up uploaded files | the `demarly_v2_data` volume (`/app/data` in the API container) |
| Delete everything | `docker compose --profile full down -v` (destroys the database and files) |

Optional integrations (Composio, a router model, embeddings) are passed through from `.env`; see the comments in `.env.example`. Anything else the API supports can be added under `api.environment` in `docker-compose.yml`.

## Development and self-host side by side

The `db` service is shared by both modes. To run a second, isolated stack (for example to test an upgrade), use another project name, container name and ports:

```sh
DB_CONTAINER_NAME=demarly-test-db DB_PORT=5440 DEMARLY_PORT=3340 DEMARLY_PUBLIC_URL=http://localhost:3340 \
  docker compose -p demarly-test --profile full up -d --build --wait
docker compose -p demarly-test --profile full down -v
```
